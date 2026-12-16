"""Checking an upload and storing it, with the local disk backend.

Nothing here touches the database: `FileUploadService` only inspects bytes
and hands them to a `StorageBackend`, written under a temporary folder.
"""

import io
import re
from pathlib import Path

import pytest
from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import BadRequestException, ValidationException
from app.modules.media.constants import (
    MEDIA_FILE_NAME_MAX_LENGTH,
    MEDIA_MOUNT_PATH,
    MediaType,
)
from app.modules.media.services import upload as upload_module
from app.modules.media.services.upload import (
    FileUploadService,
    library_subdirectory,
    size_limit_mb,
)
from app.modules.media.storage.local import LocalStorageBackend
from tests.unit.helpers import raises_message
from tests.unit.media_samples import png

IMAGES = [MediaType.IMAGE]
EVERYTHING = list(MediaType)


def upload_of(name: str | None, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


@pytest.fixture
def backend(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(base_dir=tmp_path)


@pytest.fixture
def uploader(backend: LocalStorageBackend) -> FileUploadService:
    return FileUploadService(backend)


# -- The file name ----------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("photo.png", "photo.png"),
        ("  photo.png  ", "photo.png"),
        ("C:\\Users\\me\\Pictures\\photo.png", "photo.png"),
        ("../../etc/photo.png", "photo.png"),
    ],
)
def test_only_the_files_own_name_is_kept(sent: str, kept: str) -> None:
    assert FileUploadService.clean_file_name(sent) == kept


@pytest.mark.parametrize("sent", [None, "", "   ", "/"])
def test_a_file_needs_a_name(sent: str | None) -> None:
    with raises_message(ValidationException, "media.no_file_name"):
        FileUploadService.clean_file_name(sent)


def test_a_long_name_is_cut_to_fit_keeping_its_extension() -> None:
    name = FileUploadService.clean_file_name("a" * 400 + ".jpeg")

    assert len(name) == MEDIA_FILE_NAME_MAX_LENGTH
    assert name.endswith("a.jpeg")


# -- The type ---------------------------------------------------------------


def test_the_extension_is_matched_whatever_its_case() -> None:
    assert FileUploadService.format_of("PHOTO.PNG", IMAGES).mime_type == "image/png"


@pytest.mark.parametrize("name", ["drawing.svg", "page.html", "setup.exe", "README"])
def test_an_unknown_type_is_refused(name: str) -> None:
    with raises_message(ValidationException, "media.type_not_accepted"):
        FileUploadService.format_of(name, EVERYTHING)


def test_a_type_the_caller_does_not_take_is_refused() -> None:
    with raises_message(ValidationException, "media.type_not_accepted"):
        FileUploadService.format_of("notes.pdf", IMAGES)


# -- Inspecting -------------------------------------------------------------


async def test_a_good_image_is_measured_and_sized(uploader) -> None:
    data = png(320, 200) + b"\x00" * 100

    inspected = await uploader.inspect(upload_of("logo.png", data), accept=IMAGES)

    assert inspected.file_name == "logo.png"
    assert inspected.format.media_type is MediaType.IMAGE
    assert inspected.size_bytes == len(data)
    assert (inspected.width, inspected.height) == (320, 200)


async def test_a_document_has_no_size_in_pixels(uploader) -> None:
    inspected = await uploader.inspect(
        upload_of("notes.pdf", b"%PDF-1.7\n..."), accept=EVERYTHING
    )

    assert inspected.format.media_type is MediaType.DOCUMENT
    assert (inspected.width, inspected.height) == (None, None)


async def test_an_empty_file_is_refused(uploader) -> None:
    with raises_message(ValidationException, "media.empty"):
        await uploader.inspect(upload_of("logo.png", b""), accept=IMAGES)


async def test_contents_that_do_not_match_the_extension_are_refused(uploader) -> None:
    page = upload_of("logo.png", b"<html><script>alert(1)</script></html>")

    with raises_message(ValidationException, "media.contents_mismatch"):
        await uploader.inspect(page, accept=IMAGES)


async def test_each_kind_of_file_has_its_own_size_limit(uploader, monkeypatch) -> None:
    # Megabytes of 64 bytes, so a small sample can go over the limit.
    monkeypatch.setattr(upload_module, "BYTES_PER_MB", 64)
    monkeypatch.setattr(settings, "max_image_size_mb", 1)
    monkeypatch.setattr(settings, "max_document_size_mb", 2)
    data = b"%PDF-1.7\n" + b"x" * 91  # 100 bytes

    with raises_message(ValidationException, "media.file_too_large"):
        await uploader.inspect(upload_of("big.png", png(1, 1) + data), accept=IMAGES)
    inspected = await uploader.inspect(upload_of("big.pdf", data), accept=EVERYTHING)

    assert inspected.size_bytes == 100


def test_the_limits_come_from_settings(monkeypatch) -> None:
    monkeypatch.setattr(settings, "max_video_size_mb", 321)

    assert size_limit_mb(MediaType.VIDEO) == 321
    assert size_limit_mb(MediaType.IMAGE) == settings.max_image_size_mb


# -- Storing ----------------------------------------------------------------


async def test_a_stored_file_gets_a_fresh_name_under_its_folder(
    uploader, tmp_path: Path
) -> None:
    data = png(8, 8) + b"pixels"
    inspected = await uploader.inspect(
        upload_of("../../My Logo.PNG", data), accept=IMAGES
    )

    stored = await uploader.store(inspected, subdirectory="library/2026/12")

    assert re.fullmatch(r"library/2026/12/[0-9a-f]{32}\.png", stored.storage_key)
    assert stored.url == f"{MEDIA_MOUNT_PATH}/{stored.storage_key}"
    assert stored.file_name == "My Logo.PNG"
    assert stored.mime_type == "image/png"
    assert (tmp_path / stored.storage_key).read_bytes() == data

    await uploader.delete(stored.storage_key)

    assert not (tmp_path / stored.storage_key).exists()


def test_the_library_folder_is_this_months() -> None:
    assert re.fullmatch(r"library/\d{4}/\d{2}", library_subdirectory())


@pytest.mark.parametrize("key", ["../outside.png", "library/../../outside.png", ""])
async def test_a_key_outside_the_upload_folder_is_refused(backend, key: str) -> None:
    with raises_message(BadRequestException, "media.key_not_permitted"):
        await backend.save(io.BytesIO(b"x"), key=key, content_type="image/png")


async def test_deleting_a_missing_file_is_not_an_error(backend) -> None:
    await backend.delete("library/2026/12/gone.png")


async def test_a_failed_copy_leaves_no_half_file(backend, tmp_path: Path) -> None:
    class Broken(io.BytesIO):
        def read(self, *args) -> bytes:
            raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        await backend.save(Broken(b"x"), key="library/a.png", content_type="image/png")

    assert not (tmp_path / "library" / "a.png").exists()
