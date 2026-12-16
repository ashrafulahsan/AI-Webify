"""Local-disk storage backend: writes under `settings.upload_dir`.

Files are served back through the `/media` static mount in `app/main.py`,
so the path returned here can be fetched without going through the API's
routes. The URL is relative (`/media/categories/<uuid>.png`); whoever renders
it already knows which origin it is talking to.
"""

from pathlib import Path

from app.core.exceptions import BadRequestException
from app.core.i18n import Message
from app.modules.media.constants import MEDIA_MOUNT_PATH
from app.modules.media.storage.base import StorageBackend


class LocalStorageBackend(StorageBackend):
    def __init__(self, *, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()

    async def save(self, data: bytes, *, key: str, content_type: str | None) -> str:
        destination = self._resolve(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return f"{MEDIA_MOUNT_PATH}/{key}"

    async def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)

    def key_from_url(self, url: str) -> str | None:
        prefix = f"{MEDIA_MOUNT_PATH}/"
        if not url.startswith(prefix):
            return None
        return url.removeprefix(prefix) or None

    def _resolve(self, key: str) -> Path:
        """The file for `key`, refusing anything outside `base_dir`.

        Resolved first and compared second, which catches `../` and symlinks
        alike: comparing the unresolved path would let
        `categories/../../.env` through.
        """
        resolved = (self.base_dir / key).resolve()
        if resolved == self.base_dir or self.base_dir not in resolved.parents:
            raise BadRequestException(Message("media.key_not_permitted"))
        return resolved
