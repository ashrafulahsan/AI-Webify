"""How the library recognises a file: by its first bytes, not its name.

An upload is taken only when its contents look like the type its extension
names, and an image's size is read from its header without decoding it.
"""

import pytest

from app.modules.media.constants import MediaType
from app.modules.media.formats import FORMATS, extensions_for, image_size
from tests.unit.media_samples import (
    gif,
    jpeg,
    png,
    webp,
    webp_extended,
    webp_lossless,
    webp_lossy,
)

# -- Recognising a file ------------------------------------------------------

SAMPLES = {
    ".jpg": jpeg(4, 3),
    ".jpeg": jpeg(4, 3),
    ".png": png(4, 3),
    ".gif": gif(4, 3),
    ".webp": webp_lossy(4, 3),
    ".pdf": b"%PDF-1.7\n",
    ".doc": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8,
    ".xls": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8,
    ".ppt": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8,
    ".docx": b"PK\x03\x04" + b"\x00" * 8,
    ".xlsx": b"PK\x03\x04" + b"\x00" * 8,
    ".pptx": b"PK\x03\x04" + b"\x00" * 8,
    ".txt": "Hello, বিশ্ব\n".encode(),
    ".csv": b"name,size\nlogo,12\n",
    ".mp4": b"\x00\x00\x00\x20ftypisom",
    ".mov": b"\x00\x00\x00\x14ftypqt  ",
    ".webm": b"\x1a\x45\xdf\xa3\x9f",
}


def test_every_format_has_a_sample() -> None:
    assert set(SAMPLES) == set(FORMATS)


@pytest.mark.parametrize("extension", sorted(FORMATS))
def test_a_file_is_taken_at_the_type_its_contents_show(extension: str) -> None:
    assert FORMATS[extension].matches(SAMPLES[extension])


@pytest.mark.parametrize("extension", sorted(set(FORMATS) - {".txt", ".csv"}))
def test_a_web_page_renamed_to_another_type_is_refused(extension: str) -> None:
    assert not FORMATS[extension].matches(b"<html><script>alert(1)</script>")


@pytest.mark.parametrize(
    "head",
    [
        b"MZ\x90\x00\x03\x00",  # a Windows program
        b"caf\xe9 au lait",  # Latin-1, not UTF-8
        b"\xff\xfeh\x00i\x00",  # UTF-16
    ],
)
def test_a_binary_file_is_not_text(head: bytes) -> None:
    assert not FORMATS[".txt"].matches(head)


def test_text_cut_part_way_through_a_character_is_still_text() -> None:
    head = "বিশ্ব".encode()[:-1]

    assert FORMATS[".txt"].matches(head)


def test_a_webp_needs_its_riff_form_type() -> None:
    assert not FORMATS[".webp"].matches(b"RIFF\x00\x00\x00\x00WAVEfmt ")


def test_svg_and_html_are_not_accepted() -> None:
    assert ".svg" not in FORMATS
    assert ".html" not in FORMATS


def test_the_accepted_extensions_of_a_kind_are_sorted() -> None:
    assert extensions_for([MediaType.IMAGE]) == [
        ".gif",
        ".jpeg",
        ".jpg",
        ".png",
        ".webp",
    ]
    assert ".mp4" in extensions_for([MediaType.VIDEO, MediaType.DOCUMENT])
    assert ".png" not in extensions_for([MediaType.VIDEO, MediaType.DOCUMENT])


# -- An image's size -------------------------------------------------------


@pytest.mark.parametrize(
    ("extension", "head"),
    [
        (".png", png(640, 480)),
        (".gif", gif(640, 480)),
        (".webp", webp_lossy(640, 480)),
        (".webp", webp_lossless(640, 480)),
        (".webp", webp_extended(640, 480)),
        (".jpg", jpeg(640, 480)),
        (".jpeg", jpeg(640, 480)),
    ],
)
def test_an_images_size_is_read_from_its_header(extension: str, head: bytes) -> None:
    assert image_size(extension, head) == (640, 480)


def test_a_jpeg_size_skips_fill_bytes_and_standalone_markers() -> None:
    plain = jpeg(32, 16)
    head = plain[:2] + b"\xff\xff\xd0" + plain[2:]  # a fill byte, then RST0

    assert image_size(".jpg", head) == (32, 16)


@pytest.mark.parametrize(
    ("extension", "head"),
    [
        (".png", png(640, 480)[:20]),  # cut inside the header
        (".png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 24),  # no IHDR
        (".gif", gif(0, 480)),  # no width
        (".webp", webp(b"ALPH", b"\x00" * 20)),  # no picture chunk first
        (".jpg", jpeg(640, 480, padding=2000)[:1000]),  # size past the head
        (".jpg", b"\xff\xd8\x00\x00\x00\x00"),  # not a marker
        (".pdf", b"%PDF-1.7"),  # not an image
    ],
)
def test_a_size_that_cannot_be_read_is_none(extension: str, head: bytes) -> None:
    assert image_size(extension, head) is None
