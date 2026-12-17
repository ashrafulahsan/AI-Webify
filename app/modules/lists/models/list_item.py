"""List item model: one entry of a list, answering the list's fields."""

import uuid

from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.models.category import Category
from app.modules.lists.constants import (
    LIST_ITEM_LINK_MAX_LENGTH,
    LIST_ITEM_SLUG_MAX_LENGTH,
    LIST_ITEM_TITLE_MAX_LENGTH,
    LIST_ITEM_VIDEO_LINK_MAX_LENGTH,
    LIST_STATUS_MAX_LENGTH,
    ListStatus,
)
from app.modules.lists.models.list_item_value import ListItemValue
from app.modules.media.models.media_file import MediaFile


class ListItem(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """One entry of a list: an FAQ, a team member, a testimonial.

    The fixed columns are the ones every item has whatever its list - a
    title, an address, a picture, a place in the order, as bwin's master CRUD
    record has. Everything particular to a kind of list is in `values`, one
    answer per field of the list.
    """

    title: Mapped[str] = mapped_column(
        String(LIST_ITEM_TITLE_MAX_LENGTH),
        nullable=False,
        doc="Default-language title; other languages are in `translations`.",
    )
    slug: Mapped[str] = mapped_column(
        String(LIST_ITEM_SLUG_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="Derived from the title, and unchanged by a rename: it is in links.",
    )
    description: Mapped[str | None] = mapped_column(Text, default=None)
    link: Mapped[str | None] = mapped_column(
        String(LIST_ITEM_LINK_MAX_LENGTH),
        default=None,
        doc="Where the item leads: a full URL, a path on the site, an anchor, "
        "`mailto:` or `tel:`.",
    )
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file is deleted for good only once no live item shows it, so this
        # clears the picture of deleted items alone.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The item's picture: an image from the media library.",
    )
    video_link: Mapped[str | None] = mapped_column(
        String(LIST_ITEM_VIDEO_LINK_MAX_LENGTH),
        default=None,
        doc="A page on a video site (YouTube, Vimeo): a link, not an upload.",
    )
    list_category_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`, so a list cannot vanish from under its items.
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending position in the list, from 0.",
    )
    status: Mapped[str] = mapped_column(
        String(LIST_STATUS_MAX_LENGTH),
        default=ListStatus.ACTIVE.value,
        server_default=ListStatus.ACTIVE.value,
        nullable=False,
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

    list_category: Mapped[Category] = relationship(
        lazy="selectin", foreign_keys=lambda: [ListItem.list_category_id]
    )
    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [ListItem.image_media_id]
    )
    values: Mapped[list[ListItemValue]] = relationship(
        back_populates="item",
        lazy="selectin",
        # The answers are part of the item: saving replaces the set, and an
        # answer dropped from it is deleted rather than left behind.
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # A list's items in order: every listing, and "where does a new
        # item go".
        Index(
            "ix_list_items_list_category_id_sort_order",
            "list_category_id",
            "sort_order",
        ),
    )

    @property
    def is_active(self) -> bool:
        return self.status == ListStatus.ACTIVE

    @property
    def image(self) -> str | None:
        """The picture's URL, for a page to put in an `<img>`."""
        return self.image_media.url if self.image_media is not None else None

    def __repr__(self) -> str:
        return f"<ListItem {self.slug}>"
