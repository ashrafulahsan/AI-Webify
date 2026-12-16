"""Storage backend contract.

Every backend is handed the same thing to write - an open file, a key such
as `library/2026/12/<uuid>.png` and a content type - and hands back a URL.
Nothing above this layer knows whether the bytes went to a local disk or to
an object store, so adding one is a new backend, not a change to the modules
that upload.

The file is the upload as the server received it (FastAPI spools a large one
to disk), so a backend copies from it rather than holding a video in memory.

The media library stores both the key and the URL. The local backend
returns a path relative to this API's own origin (`/media/...`), not a full
`http://host/...` URL: the host the API happens to be reached at has no
business being baked into a database row.
"""

from abc import ABC, abstractmethod
from typing import BinaryIO


class StorageBackend(ABC):
    """Where uploaded bytes end up, and how they are removed again."""

    @abstractmethod
    async def save(self, source: BinaryIO, *, key: str, content_type: str) -> str:
        """Copy `source`, from its start, under `key`; return its URL."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Remove whatever is stored at `key`. Missing is not an error."""
