"""Image uploads, for any module that lets an administrator attach a picture.

The checks happen here, once, whichever `StorageBackend` writes the bytes:
the extension must be an accepted image type, the contents must start like
that type, and the file must be neither empty nor over
`settings.max_upload_size_mb`. The file is read into memory while it is
measured: images are small and capped, and holding the bytes is what lets a
backend stay a plain "write these bytes" interface.
"""

import uuid
from pathlib import PurePosixPath

from fastapi import UploadFile

from app.core.config import settings
from app.core.constants import ALLOWED_IMAGE_EXTENSIONS, BYTES_PER_MB
from app.core.exceptions import ValidationException
from app.core.i18n import Message
from app.modules.media.constants import (
    IMAGE_SIGNATURES,
    UPLOAD_CHUNK_SIZE,
    WEBP_MARKER,
    WEBP_MARKER_OFFSET,
)
from app.modules.media.storage.base import StorageBackend


class ImageUploadService:
    """Checks an upload and hands it to a `StorageBackend`."""

    def __init__(self, backend: StorageBackend) -> None:
        self.backend = backend

    async def upload(
        self,
        upload: UploadFile,
        *,
        subdirectory: str,
        allowed: frozenset[str] = ALLOWED_IMAGE_EXTENSIONS,
    ) -> str:
        """Check `upload` and store it under `subdirectory`; return its URL.

        The stored name is a fresh UUID, never the client's filename: it
        cannot collide, and nothing a crafted filename carries reaches the
        storage key.
        """
        extension = self.extension_of(upload.filename, allowed)
        data = await self._read_within_limit(upload, settings.max_upload_size_bytes)
        self.check_signature(data, extension)

        key = f"{subdirectory}/{uuid.uuid4().hex}{extension}"
        return await self.backend.save(data, key=key, content_type=upload.content_type)

    async def delete(self, url: str | None, *, subdirectory: str) -> None:
        """Remove an image this service stored under `subdirectory`.

        Does nothing for `None`, for a URL the backend did not produce, and
        for a file of another module's folder: an image field may hold a
        pasted URL, or the path of a picture that belongs to something else.
        """
        if not url:
            return
        key = self.backend.key_from_url(url)
        if key is None or not key.startswith(f"{subdirectory}/"):
            return
        await self.backend.delete(key)

    @staticmethod
    def extension_of(
        filename: str | None, allowed: frozenset[str] = ALLOWED_IMAGE_EXTENSIONS
    ) -> str:
        """The file's extension, lowercased, if it is an accepted image type."""
        if not filename or not filename.strip():
            raise ValidationException(Message("media.no_file_name"))

        extension = PurePosixPath(filename).suffix.lower()
        if extension not in allowed:
            raise ValidationException(
                Message(
                    "media.type_not_allowed",
                    extension=extension or filename,
                    allowed=", ".join(sorted(allowed)),
                )
            )
        return extension

    @staticmethod
    def check_signature(data: bytes, extension: str) -> None:
        """Refuse contents that do not start like a `extension` image."""
        signatures = IMAGE_SIGNATURES.get(extension)
        if signatures is None:
            return

        matches = data.startswith(signatures)
        if matches and extension == ".webp":
            matches = (
                data[WEBP_MARKER_OFFSET : WEBP_MARKER_OFFSET + len(WEBP_MARKER)]
                == WEBP_MARKER
            )
        if not matches:
            raise ValidationException(
                Message("media.not_an_image", extension=extension)
            )

    @staticmethod
    async def _read_within_limit(upload: UploadFile, ceiling: int) -> bytes:
        """Read in chunks, stopping as soon as the file exceeds `ceiling`.

        `Content-Length` is whatever the client claims; what arrives is what
        is measured.
        """
        chunks: list[bytes] = []
        total = 0

        try:
            while chunk := await upload.read(UPLOAD_CHUNK_SIZE):
                total += len(chunk)
                if total > ceiling:
                    raise ValidationException(
                        Message("media.too_large", limit=ceiling // BYTES_PER_MB)
                    )
                chunks.append(chunk)
        finally:
            await upload.close()

        if total == 0:
            raise ValidationException(Message("media.empty"))

        return b"".join(chunks)
