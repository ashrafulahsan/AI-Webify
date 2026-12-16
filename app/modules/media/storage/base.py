"""Storage backend contract.

Every backend is handed the same thing to write - raw bytes, a key such as
`categories/<uuid>.png` and a content type - and hands back a URL. Nothing
above this layer knows whether the bytes went to a local disk or to an object
store, so adding one is a new backend, not a change to the modules that
upload.

The URL is stored as-is on the record (`categories.image`). The local backend
therefore returns a path relative to this API's own origin (`/media/...`),
not a full `http://host/...` URL: the host the API happens to be reached at
has no business being baked into a database row.
"""

from abc import ABC, abstractmethod


class StorageBackend(ABC):
    """Where uploaded bytes end up, and how they are found again."""

    @abstractmethod
    async def save(self, data: bytes, *, key: str, content_type: str | None) -> str:
        """Write `data` under `key` and return the URL it can be fetched from."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Remove whatever is stored at `key`. Missing is not an error."""

    @abstractmethod
    def key_from_url(self, url: str) -> str | None:
        """The key a URL this backend returned was stored under.

        `None` for a URL this backend did not produce, such as one pasted by
        hand: the caller's cue to leave it alone rather than guess.
        """
