"""Checking an upload, then handing it to a `StorageBackend`.

The checks happen here, once, whichever backend writes the bytes:

- the extension must be one the caller accepts (`formats.FORMATS`);
- the file must be neither empty nor over its kind's size limit
  (`MAX_IMAGE_SIZE_MB`, `MAX_DOCUMENT_SIZE_MB`, `MAX_VIDEO_SIZE_MB`);
- its first bytes must look like the type its extension names.

Inspecting writes nothing, so a batch can check every file before it stores
any. FastAPI has already received the upload in full - spooled to disk when
large - so it is measured where it lies rather than read into memory.
"""

import os
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import PurePosixPath

from fastapi import UploadFile

from app.core.config import settings
from app.core.constants import BYTES_PER_MB
from app.core.exceptions import ValidationException
from app.core.i18n import Message
from app.modules.media.constants import (
    HEAD_BYTES,
    LIBRARY_SUBDIRECTORY,
    MEDIA_FILE_NAME_MAX_LENGTH,
    MediaType,
    media_type_label,
)
from app.modules.media.formats import FORMATS, FileFormat, extensions_for, image_size
from app.modules.media.storage.base import StorageBackend
from app.shared.utils.dates import utc_now


@dataclass(frozen=True, slots=True)
class InspectedUpload:
    """An upload that passed every check, not yet stored."""

    upload: UploadFile
    file_name: str
    format: FileFormat
    size_bytes: int
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True, slots=True)
class StoredFile:
    """What an upload turned into, for the library row."""

    file_name: str
    storage_key: str
    url: str
    media_type: MediaType
    mime_type: str
    extension: str
    size_bytes: int
    width: int | None
    height: int | None


def size_limit_mb(media_type: MediaType) -> int:
    """The largest file of this kind, in megabytes, from settings."""
    return {
        MediaType.IMAGE: settings.max_image_size_mb,
        MediaType.DOCUMENT: settings.max_document_size_mb,
        MediaType.VIDEO: settings.max_video_size_mb,
    }[media_type]


def library_subdirectory() -> str:
    """`library/2026/12`: this month's folder of the library."""
    now = utc_now()
    return f"{LIBRARY_SUBDIRECTORY}/{now:%Y}/{now:%m}"


class FileUploadService:
    """Checks uploads and stores them under fresh names."""

    def __init__(self, backend: StorageBackend) -> None:
        self.backend = backend

    async def inspect(
        self, upload: UploadFile, *, accept: Collection[MediaType]
    ) -> InspectedUpload:
        """Check `upload` against the rules above; store nothing."""
        file_name = self.clean_file_name(upload.filename)
        file_format = self.format_of(file_name, accept)

        size = self._measure(upload)
        if size == 0:
            raise ValidationException(Message("media.empty"))
        limit = size_limit_mb(file_format.media_type)
        if size > limit * BYTES_PER_MB:
            raise ValidationException(
                Message(
                    "media.file_too_large",
                    type=media_type_label(file_format.media_type),
                    limit=limit,
                )
            )

        await upload.seek(0)
        head = await upload.read(HEAD_BYTES)
        if not file_format.matches(head):
            raise ValidationException(
                Message("media.contents_mismatch", extension=file_format.extension)
            )

        width = height = None
        if file_format.media_type is MediaType.IMAGE:
            width, height = image_size(file_format.extension, head) or (None, None)

        return InspectedUpload(
            upload=upload,
            file_name=file_name,
            format=file_format,
            size_bytes=size,
            width=width,
            height=height,
        )

    async def store(
        self, inspected: InspectedUpload, *, subdirectory: str
    ) -> StoredFile:
        """Write an inspected upload under a fresh name.

        The stored name is a new UUID, never the client's filename: it cannot
        collide, and nothing a crafted filename carries reaches the key.
        """
        extension = inspected.format.extension
        key = f"{subdirectory}/{uuid.uuid4().hex}{extension}"
        url = await self.backend.save(
            inspected.upload.file, key=key, content_type=inspected.format.mime_type
        )
        return StoredFile(
            file_name=inspected.file_name,
            storage_key=key,
            url=url,
            media_type=inspected.format.media_type,
            mime_type=inspected.format.mime_type,
            extension=extension,
            size_bytes=inspected.size_bytes,
            width=inspected.width,
            height=inspected.height,
        )

    async def delete(self, key: str) -> None:
        await self.backend.delete(key)

    # -- Checks ---------------------------------------------------------

    @staticmethod
    def clean_file_name(filename: str | None) -> str:
        """The file's own name, without any folders a browser sent along.

        Kept for display only, cut to fit its column with the extension kept.
        """
        name = PurePosixPath((filename or "").strip().replace("\\", "/")).name
        if not name:
            raise ValidationException(Message("media.no_file_name"))
        if len(name) > MEDIA_FILE_NAME_MAX_LENGTH:
            suffix = PurePosixPath(name).suffix[:MEDIA_FILE_NAME_MAX_LENGTH]
            name = name[: MEDIA_FILE_NAME_MAX_LENGTH - len(suffix)] + suffix
        return name

    @staticmethod
    def format_of(file_name: str, accept: Collection[MediaType]) -> FileFormat:
        """The accepted format `file_name`'s extension names."""
        extension = PurePosixPath(file_name).suffix.lower()
        file_format = FORMATS.get(extension)
        if file_format is None or file_format.media_type not in accept:
            raise ValidationException(
                Message(
                    "media.type_not_accepted",
                    extension=extension or file_name,
                    allowed=", ".join(extensions_for(accept)),
                )
            )
        return file_format

    @staticmethod
    def _measure(upload: UploadFile) -> int:
        """The bytes that arrived - not what `Content-Length` claimed."""
        upload.file.seek(0, os.SEEK_END)
        size = upload.file.tell()
        upload.file.seek(0)
        return size
