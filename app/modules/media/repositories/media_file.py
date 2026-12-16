"""Data access for the media library."""

from app.modules.media.models.media_file import MediaFile
from app.shared.repositories.base import BaseRepository


class MediaFileRepository(BaseRepository[MediaFile]):
    """Newest first unless the caller sorts otherwise."""

    model = MediaFile
