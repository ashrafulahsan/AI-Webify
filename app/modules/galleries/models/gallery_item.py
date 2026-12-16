"""One file's place in a gallery."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.media.models.media_file import MediaFile

if TYPE_CHECKING:
    from app.modules.galleries.models.gallery import Gallery


class GalleryItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A media file in a gallery, at a position.

    No soft delete of its own: an item belongs to its gallery and goes with
    it, and removing one from a gallery leaves the file in the library.
    """

    gallery_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("galleries.id", ondelete="CASCADE"),
        nullable=False,
    )
    media_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # A permanent delete of the file takes it out of every gallery. It
        # is refused while a live gallery holds it; deleted ones let go.
        ForeignKey("media_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending display order within the gallery.",
    )

    gallery: Mapped["Gallery"] = relationship(back_populates="items", lazy="raise")
    media: Mapped[MediaFile] = relationship(lazy="selectin")

    __table_args__ = (
        # A file appears once per gallery. Deferred, like a category's
        # field keys, so a set can be saved in one flush whatever its order.
        UniqueConstraint(
            "gallery_id",
            "media_id",
            name="uq_gallery_items_gallery_media",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    def __repr__(self) -> str:
        return f"<GalleryItem {self.gallery_id}:{self.media_id}>"
