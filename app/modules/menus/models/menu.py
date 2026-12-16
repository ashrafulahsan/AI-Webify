"""Menu model: one item of a navigation tree."""

import uuid

from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.models.category import Category
from app.modules.media.models.media_file import MediaFile
from app.modules.menus.constants import (
    MENU_ICON_MAX_LENGTH,
    MENU_LINK_MAX_LENGTH,
    MENU_STATUS_MAX_LENGTH,
    MENU_TITLE_MAX_LENGTH,
    MenuStatus,
)


class Menu(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A menu item, optionally nested under another of the same navigation.

    Which navigation it belongs to is `menu_category_id`, a category of the
    Menu Category taxonomy. The tree is a parent pointer, as for categories;
    the service enforces what the column cannot - an item is never its own
    ancestor, and never hangs under an item of another navigation.
    """

    title: Mapped[str] = mapped_column(
        String(MENU_TITLE_MAX_LENGTH),
        nullable=False,
        doc="Default-language title; other languages are in `translations`.",
    )
    description: Mapped[str | None] = mapped_column(Text, default=None)
    icon: Mapped[str | None] = mapped_column(
        String(MENU_ICON_MAX_LENGTH),
        default=None,
        doc="An icon name the website's theme understands, such as `home`.",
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
    link: Mapped[str | None] = mapped_column(
        String(MENU_LINK_MAX_LENGTH),
        default=None,
        doc="Where the item leads; none for a heading that only opens a submenu.",
    )
    status: Mapped[str] = mapped_column(
        String(MENU_STATUS_MAX_LENGTH),
        default=MenuStatus.ACTIVE.value,
        server_default=MenuStatus.ACTIVE.value,
        nullable=False,
    )
    menu_category_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`, so a navigation cannot vanish from under its items. The
        # category service refuses first and says what is in the way.
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("menus.id", ondelete="RESTRICT"),
        default=None,
        doc="Null for a top-level item.",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending display order among siblings.",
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

    menu_category: Mapped[Category] = relationship(lazy="selectin")
    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Menu.image_media_id]
    )
    children: Mapped[list["Menu"]] = relationship(
        back_populates="parent",
        lazy="raise",
        foreign_keys=lambda: [Menu.parent_id],
    )
    parent: Mapped["Menu | None"] = relationship(
        back_populates="children",
        remote_side=lambda: [Menu.id],
        # Not eager: each parent would load its own parent in turn, the whole
        # way up. `ancestors_of` walks the chain when it is wanted.
        lazy="raise",
        foreign_keys=lambda: [Menu.parent_id],
    )

    __table_args__ = (
        # A navigation's items in order: the tree read and "where does a new
        # top-level item go".
        Index("ix_menus_menu_category_id_sort_order", "menu_category_id", "sort_order"),
        # One item's children in order.
        Index("ix_menus_parent_id_sort_order", "parent_id", "sort_order"),
    )

    @property
    def is_active(self) -> bool:
        return self.status == MenuStatus.ACTIVE

    @property
    def is_root(self) -> bool:
        return self.parent_id is None

    @property
    def image(self) -> str | None:
        """The picture's URL, for a page to put in an `<img>`."""
        return self.image_media.url if self.image_media is not None else None

    def __repr__(self) -> str:
        return f"<Menu {self.id}: {self.title}>"
