"""Where ticket attachments are kept: `PRIVATE_UPLOAD_DIR`, which nothing
serves. The media library's local backend writes and resolves the files, so
the same checks guard the paths; only the directory differs."""

from app.core.config import settings
from app.modules.media.storage.local import LocalStorageBackend


def attachment_store() -> LocalStorageBackend:
    return LocalStorageBackend(base_dir=settings.private_upload_dir)
