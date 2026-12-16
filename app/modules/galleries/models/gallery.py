"""Gallery model: a named, ordered selection of media library files."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.galleries.constants import (
    GALLERY_NAME_MAX_LENGTH,
    GALLERY_SLUG_MAX_LENGTH,
    GALLERY_STATUS_MAX_LENGTH,
    GalleryStatus,
)
from app.modules.media.models.media_file import MediaFile

if TYPE_CHECKING:
    from app.modules.galleries.models.gallery_item import GalleryItem


class Gallery(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A gallery. Its files are `items`, in display order."""

    name: Mapped[str] = mapped_column(
        String(GALLERY_NAME_MAX_LENGTH),
        nullable=False,
        doc="Default-language name; other languages are in `translations`.",
    )
    slug: Mapped[str] = mapped_column(
        String(GALLERY_SLUG_MAX_LENGTH), unique=True, index=True, nullable=False
    )
    description: Mapped[str | None] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(
        String(GALLERY_STATUS_MAX_LENGTH),
        default=GalleryStatus.ACTIVE.value,
        server_default=GalleryStatus.ACTIVE.value,
        nullable=False,
        index=True,
    )
    cover_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A permanent delete of the file leaves the gallery without a cover;
        # it is refused while a live gallery uses it.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The image shown for the gallery in a list; its first image if unset.",
    )

    # -- Audit ----------------------------------------------------------
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )

    cover_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Gallery.cover_media_id]
    )
    items: Mapped[list["GalleryItem"]] = relationship(
        back_populates="gallery",
        lazy="selectin",
        order_by="GalleryItem.sort_order",
        # Part of the gallery: saving replaces the set, and an item dropped
        # from it is deleted. The file it pointed at stays in the library.
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def is_active(self) -> bool:
        return self.status == GalleryStatus.ACTIVE

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def live_items(self) -> list["GalleryItem"]:
        """The items whose file is not in the trash: what the website shows."""
        return [item for item in self.items if item.media.deleted_at is None]

    @property
    def live_media(self) -> list[MediaFile]:
        return [item.media for item in self.live_items]

    @property
    def live_item_count(self) -> int:
        return len(self.live_items)

    @property
    def cover(self) -> MediaFile | None:
        """The cover to show: the chosen one, else the first live image."""
        if self.cover_media is not None and self.cover_media.deleted_at is None:
            return self.cover_media
        return next(
            (item.media for item in self.live_items if item.media.is_image), None
        )

    def __repr__(self) -> str:
        return f"<Gallery {self.slug}>"
