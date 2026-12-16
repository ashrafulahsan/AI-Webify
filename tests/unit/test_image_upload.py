"""Image uploads: what is accepted, and where it may be written."""

import io
from pathlib import Path

import pytest
from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import BadRequestException, ValidationException
from app.modules.media.services.image_upload import ImageUploadService
from app.modules.media.storage.local import LocalStorageBackend
from tests.unit.helpers import raises_message

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32


def upload(filename: str, content: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=filename)


@pytest.fixture
def backend(tmp_path: Path) -> LocalStorageBackend:
    return LocalStorageBackend(base_dir=tmp_path)


@pytest.fixture
def service(backend: LocalStorageBackend) -> ImageUploadService:
    return ImageUploadService(backend)


async def test_an_image_is_stored_under_a_fresh_name(
    service: ImageUploadService, backend: LocalStorageBackend
) -> None:
    url = await service.upload(upload("My Photo.PNG", PNG), subdirectory="categories")

    assert url.startswith("/media/categories/")
    assert url.endswith(".png")
    assert "My Photo" not in url
    assert (backend.base_dir / url.removeprefix("/media/")).read_bytes() == PNG


async def test_a_webp_needs_its_marker(service: ImageUploadService) -> None:
    assert await service.upload(upload("a.webp", WEBP), subdirectory="categories")

    with raises_message(ValidationException, "media.not_an_image"):
        await service.upload(
            upload("a.webp", b"RIFF\x24\x00\x00\x00WAVE" + b"\x00" * 8),
            subdirectory="categories",
        )


@pytest.mark.parametrize(
    ("filename", "content", "key"),
    [
        (None, PNG, "media.no_file_name"),
        ("  ", PNG, "media.no_file_name"),
        ("drawing.svg", b"<svg/>", "media.type_not_allowed"),
        ("notes.txt", b"hello", "media.type_not_allowed"),
        ("page.png", b"<html></html>", "media.not_an_image"),
        ("photo.jpg", PNG, "media.not_an_image"),
        ("empty.gif", b"", "media.empty"),
    ],
)
async def test_what_is_not_an_accepted_image_is_refused(
    service: ImageUploadService, filename: str | None, content: bytes, key: str
) -> None:
    with raises_message(ValidationException, key):
        await service.upload(upload(filename, content), subdirectory="categories")


async def test_a_file_over_the_limit_is_refused(
    service: ImageUploadService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "max_upload_size_mb", 0)

    with raises_message(ValidationException, "media.too_large"):
        await service.upload(upload("a.png", PNG), subdirectory="categories")


async def test_only_this_modules_uploads_are_deleted(
    service: ImageUploadService, backend: LocalStorageBackend
) -> None:
    ours = await service.upload(upload("a.png", PNG), subdirectory="categories")
    theirs = await service.upload(upload("b.png", PNG), subdirectory="pages")

    await service.delete(theirs, subdirectory="categories")
    await service.delete("https://elsewhere.example/a.png", subdirectory="categories")
    await service.delete(None, subdirectory="categories")
    await service.delete(ours, subdirectory="categories")

    assert (backend.base_dir / theirs.removeprefix("/media/")).exists()
    assert not (backend.base_dir / ours.removeprefix("/media/")).exists()


@pytest.mark.parametrize("key", ["../outside.png", "categories/../../x", ""])
async def test_a_key_cannot_leave_the_upload_directory(
    backend: LocalStorageBackend, key: str
) -> None:
    with raises_message(BadRequestException, "media.key_not_permitted"):
        await backend.save(b"x", key=key, content_type=None)


def test_only_media_urls_map_back_to_keys(backend: LocalStorageBackend) -> None:
    assert backend.key_from_url("/media/categories/a.png") == "categories/a.png"
    assert backend.key_from_url("https://cdn.example/a.png") is None
    assert backend.key_from_url("/media/") is None
