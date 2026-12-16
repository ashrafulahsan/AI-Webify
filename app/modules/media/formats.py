"""The file types the library accepts, and how each is recognised.

An upload is taken at the type its extension names only when its first
bytes look like that type: a page renamed `photo.png` is refused rather than
served from this origin. The MIME type stored and served is this table's,
never the one the client sent.

SVG and HTML are left out on purpose: both are documents that can carry
script, and uploads are served from the API's own origin.
"""

import struct
from collections.abc import Callable, Collection
from dataclasses import dataclass

from app.modules.media.constants import MediaType

Check = Callable[[bytes], bool]


def _starts(*signatures: bytes) -> Check:
    return lambda head: head.startswith(signatures)


def _webp(head: bytes) -> bool:
    # RIFF, four bytes of length, then WEBP.
    return head.startswith(b"RIFF") and head[8:12] == b"WEBP"


#: The box types an ISO media file (MP4, QuickTime) may open with.
_ISO_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")


def _iso_media(head: bytes) -> bool:
    return head[4:8] in _ISO_BOXES


def _plain_text(head: bytes) -> bool:
    """UTF-8 text with no NUL byte: a renamed binary is neither."""
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as error:
        # The head may end part-way through a character.
        return error.start >= len(head) - 3 and error.reason == "unexpected end of data"
    return True


_OLE = _starts(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")  # Word, Excel, PowerPoint 97
_ZIP = _starts(b"PK\x03\x04")  # the Office Open XML formats
_JPEG = _starts(b"\xff\xd8\xff")


@dataclass(frozen=True, slots=True)
class FileFormat:
    extension: str
    media_type: MediaType
    mime_type: str
    matches: Check


FORMATS: dict[str, FileFormat] = {
    fmt.extension: fmt
    for fmt in (
        # -- Images ------------------------------------------------------
        FileFormat(".jpg", MediaType.IMAGE, "image/jpeg", _JPEG),
        FileFormat(".jpeg", MediaType.IMAGE, "image/jpeg", _JPEG),
        FileFormat(".png", MediaType.IMAGE, "image/png", _starts(b"\x89PNG\r\n\x1a\n")),
        FileFormat(".gif", MediaType.IMAGE, "image/gif", _starts(b"GIF87a", b"GIF89a")),
        FileFormat(".webp", MediaType.IMAGE, "image/webp", _webp),
        # -- Documents ---------------------------------------------------
        FileFormat(".pdf", MediaType.DOCUMENT, "application/pdf", _starts(b"%PDF-")),
        FileFormat(".doc", MediaType.DOCUMENT, "application/msword", _OLE),
        FileFormat(".xls", MediaType.DOCUMENT, "application/vnd.ms-excel", _OLE),
        FileFormat(".ppt", MediaType.DOCUMENT, "application/vnd.ms-powerpoint", _OLE),
        FileFormat(
            ".docx",
            MediaType.DOCUMENT,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            _ZIP,
        ),
        FileFormat(
            ".xlsx",
            MediaType.DOCUMENT,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            _ZIP,
        ),
        FileFormat(
            ".pptx",
            MediaType.DOCUMENT,
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            _ZIP,
        ),
        FileFormat(".txt", MediaType.DOCUMENT, "text/plain", _plain_text),
        FileFormat(".csv", MediaType.DOCUMENT, "text/csv", _plain_text),
        # -- Videos ------------------------------------------------------
        FileFormat(".mp4", MediaType.VIDEO, "video/mp4", _iso_media),
        FileFormat(".mov", MediaType.VIDEO, "video/quicktime", _iso_media),
        FileFormat(
            ".webm", MediaType.VIDEO, "video/webm", _starts(b"\x1a\x45\xdf\xa3")
        ),
    )
}


def extensions_for(media_types: Collection[MediaType]) -> list[str]:
    """The accepted extensions of these kinds of file, sorted."""
    return sorted(
        extension for extension, fmt in FORMATS.items() if fmt.media_type in media_types
    )


# -- Image size -------------------------------------------------------------


def image_size(extension: str, head: bytes) -> tuple[int, int] | None:
    """An image's width and height in pixels, read from its first bytes.

    `None` when the head does not say: a malformed header, or a JPEG whose
    size sits further in than `HEAD_BYTES`. Never raises - the size is
    information about an accepted file, not a reason to refuse it.
    """
    reader = _SIZE_READERS.get(extension)
    if reader is None:
        return None
    try:
        size = reader(head)
    except (struct.error, IndexError):
        return None
    if size is None or size[0] <= 0 or size[1] <= 0:
        return None
    return size


def _png_size(head: bytes) -> tuple[int, int] | None:
    if head[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", head[16:24])
    return width, height


def _gif_size(head: bytes) -> tuple[int, int] | None:
    width, height = struct.unpack("<HH", head[6:10])
    return width, height


def _webp_size(head: bytes) -> tuple[int, int] | None:
    chunk = head[12:16]
    if chunk == b"VP8 " and head[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack("<HH", head[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L" and head[20] == 0x2F:
        (bits,) = struct.unpack("<I", head[21:25])
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        width = int.from_bytes(head[24:27], "little") + 1
        height = int.from_bytes(head[27:30], "little") + 1
        return width, height
    return None


#: JPEG start-of-frame markers, which carry the size: every SOFn but the
#: three numbers reused for other segments (C4 DHT, C8 JPG, CC DAC).
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
#: Markers with no length after them.
_JPEG_STANDALONE = frozenset({0x01, *range(0xD0, 0xD9)})


def _jpeg_size(head: bytes) -> tuple[int, int] | None:
    position = 2
    while position + 4 <= len(head):
        if head[position] != 0xFF:
            return None
        marker = head[position + 1]
        if marker == 0xFF:  # fill byte before a marker
            position += 1
            continue
        if marker in _JPEG_STANDALONE:
            position += 2
            continue
        if marker in _JPEG_FRAMES:
            height, width = struct.unpack(">HH", head[position + 5 : position + 9])
            return width, height
        (length,) = struct.unpack(">H", head[position + 2 : position + 4])
        position += 2 + length
    return None


_SIZE_READERS: dict[str, Callable[[bytes], tuple[int, int] | None]] = {
    ".png": _png_size,
    ".gif": _gif_size,
    ".webp": _webp_size,
    ".jpg": _jpeg_size,
    ".jpeg": _jpeg_size,
}
