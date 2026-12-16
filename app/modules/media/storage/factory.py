"""Selects the storage backend.

Local disk is the only backend so far. An object store (S3 and the like) is
added as another `StorageBackend` and chosen here from settings; nothing
that uploads needs to change.
"""

from functools import lru_cache

from app.core.config import settings
from app.modules.media.storage.base import StorageBackend
from app.modules.media.storage.local import LocalStorageBackend


@lru_cache
def get_storage_backend() -> StorageBackend:
    """One backend for the process's lifetime."""
    return LocalStorageBackend(base_dir=settings.upload_dir)
