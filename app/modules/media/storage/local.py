"""Local-disk storage backend: writes under `settings.upload_dir`.

Files are served back through the `/media` static mount in `app/main.py`,
so the path returned here can be fetched without going through the API's
routes. The URL is relative (`/media/library/2026/12/<uuid>.png`); whoever
renders it already knows which origin it is talking to.
"""

import asyncio
import shutil
from pathlib import Path
from typing import BinaryIO

from app.core.exceptions import BadRequestException
from app.core.i18n import Message
from app.modules.media.constants import MEDIA_MOUNT_PATH
from app.modules.media.storage.base import StorageBackend


class LocalStorageBackend(StorageBackend):
    def __init__(self, *, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()

    async def save(self, source: BinaryIO, *, key: str, content_type: str) -> str:
        destination = self._resolve(key)
        # Copying a video is long blocking IO: off the event loop with it.
        await asyncio.to_thread(self._copy, source, destination)
        return f"{MEDIA_MOUNT_PATH}/{key}"

    async def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)

    def path(self, key: str) -> Path:
        """The file `key` names, checked to lie inside `base_dir`; for a
        module that serves its files itself, as support attachments are."""
        return self._resolve(key)

    @staticmethod
    def _copy(source: BinaryIO, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.seek(0)
        try:
            with destination.open("wb") as target:
                shutil.copyfileobj(source, target)
        except BaseException:
            # Never leave half a file where a URL would serve it.
            destination.unlink(missing_ok=True)
            raise

    def _resolve(self, key: str) -> Path:
        """The file for `key`, refusing anything outside `base_dir`.

        Resolved first and compared second, which catches `../` and symlinks
        alike: comparing the unresolved path would let
        `library/../../.env` through.
        """
        resolved = (self.base_dir / key).resolve()
        if resolved == self.base_dir or self.base_dir not in resolved.parents:
            raise BadRequestException(Message("media.key_not_permitted"))
        return resolved
