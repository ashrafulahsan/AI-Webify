"""Media library model: one stored file and what is known about it."""

import uuid

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.media.constants import (
    MEDIA_ALT_TEXT_MAX_LENGTH,
    MEDIA_EXTENSION_MAX_LENGTH,
    MEDIA_FILE_NAME_MAX_LENGTH,
    MEDIA_KEY_MAX_LENGTH,
    MEDIA_MIME_TYPE_MAX_LENGTH,
    MEDIA_TITLE_MAX_LENGTH,
    MEDIA_TYPE_MAX_LENGTH,
    MEDIA_URL_MAX_LENGTH,
    MediaType,
)


class MediaFile(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A file in the media library.

    Deleting one moves it to the trash: the row and the file stay, so it can
    be restored. Only a permanent delete, of a file already in the trash,
    removes both - and with them every deleted record's reference to it.
    """

    title: Mapped[str] = mapped_column(
        String(MEDIA_TITLE_MAX_LENGTH),
        nullable=False,
        doc="Default-language title; other languages are in `translations`.",
    )
    alt_text: Mapped[str | None] = mapped_column(
        String(MEDIA_ALT_TEXT_MAX_LENGTH),
        default=None,
        doc="What an image shows, for screen readers and when it cannot load.",
    )
    caption: Mapped[str | None] = mapped_column(Text, default=None)

    file_name: Mapped[str] = mapped_column(
        String(MEDIA_FILE_NAME_MAX_LENGTH),
        nullable=False,
        doc="The name the file was uploaded with, for display only.",
    )
    storage_key: Mapped[str] = mapped_column(
        String(MEDIA_KEY_MAX_LENGTH),
        unique=True,
        nullable=False,
        doc="Where the storage backend keeps it: `library/2026/12/<uuid>.png`.",
    )
    url: Mapped[str] = mapped_column(
        String(MEDIA_URL_MAX_LENGTH),
        nullable=False,
        doc="What the backend returned: `/media/...` on local storage.",
    )
    media_type: Mapped[str] = mapped_column(
        String(MEDIA_TYPE_MAX_LENGTH), nullable=False, index=True
    )
    mime_type: Mapped[str] = mapped_column(
        String(MEDIA_MIME_TYPE_MAX_LENGTH),
        nullable=False,
        doc="Decided by the extension, never taken from the client.",
    )
    extension: Mapped[str] = mapped_column(
        String(MEDIA_EXTENSION_MAX_LENGTH), nullable=False
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[int | None] = mapped_column(
        Integer, default=None, doc="Images only, when the header says."
    )
    height: Mapped[int | None] = mapped_column(Integer, default=None)

    # -- Audit ----------------------------------------------------------
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The uploader: what an `own` grant on `media` reaches.",
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )

    @property
    def is_image(self) -> bool:
        return self.media_type == MediaType.IMAGE

    def __repr__(self) -> str:
        return f"<MediaFile {self.storage_key}>"
