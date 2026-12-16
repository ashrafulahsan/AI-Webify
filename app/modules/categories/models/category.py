"""Category model: one node in a taxonomy's tree."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, false
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.constants import (
    CATEGORY_NAME_MAX_LENGTH,
    CATEGORY_SLUG_MAX_LENGTH,
    CATEGORY_STATUS_MAX_LENGTH,
    CategoryStatus,
)
from app.modules.categories.models.category_type import CategoryType
from app.modules.media.models.media_file import MediaFile

if TYPE_CHECKING:
    from app.modules.categories.models.category_custom_field import (
        CategoryCustomField,
    )


class Category(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A category, optionally nested under another of the same type.

    The tree is a self-referencing parent pointer rather than a nested set or
    a path column: taxonomies are small and shallow, moves are rare, and a
    parent pointer cannot get out of step with itself. The service enforces
    what the column cannot - that a category is never its own ancestor, and
    never crosses into another type.
    """

    name: Mapped[str] = mapped_column(
        String(CATEGORY_NAME_MAX_LENGTH),
        nullable=False,
        doc="Default-language name; other languages are in `translations`.",
    )
    slug: Mapped[str] = mapped_column(
        String(CATEGORY_SLUG_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="Unique across every taxonomy, so a URL needs no type to resolve.",
    )
    description: Mapped[str | None] = mapped_column(Text, default=None)
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file is deleted for good only once no live category shows it, so
        # this clears the picture of deleted categories alone.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The category's picture: an image from the media library.",
    )

    category_type_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`, so deleting a taxonomy cannot silently take its tree
        # with it. The service refuses first and says what is in the way.
        ForeignKey("category_types.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    parent_category_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("categories.id", ondelete="RESTRICT"),
        default=None,
        doc="Null for a top-level category.",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending display order among siblings.",
    )
    status: Mapped[str] = mapped_column(
        String(CATEGORY_STATUS_MAX_LENGTH),
        default=CategoryStatus.ACTIVE.value,
        server_default=CategoryStatus.ACTIVE.value,
        nullable=False,
        index=True,
    )
    is_featured: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=false(),
        nullable=False,
        index=True,
        doc="Highlighted on the website, on a home page for example.",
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

    category_type: Mapped[CategoryType] = relationship(
        back_populates="categories", lazy="selectin"
    )
    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Category.image_media_id]
    )
    children: Mapped[list["Category"]] = relationship(
        back_populates="parent",
        lazy="raise",
        foreign_keys=lambda: [Category.parent_category_id],
    )
    parent: Mapped["Category | None"] = relationship(
        back_populates="children",
        remote_side=lambda: [Category.id],
        # Not eager: each parent would load its own parent in turn, the whole
        # way up. `ancestors_of` walks the chain when it is wanted.
        lazy="raise",
        foreign_keys=lambda: [Category.parent_category_id],
    )
    custom_fields: Mapped[list["CategoryCustomField"]] = relationship(
        back_populates="category",
        lazy="selectin",
        order_by="CategoryCustomField.sort_order",
        # Part of the category: saving replaces the set, and a field dropped
        # from it is deleted rather than left orphaned.
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # No uniqueness on `name`: two categories may share one, even side by
        # side. The slug, unique platform-wide, is the identifier.
        # "The children of this category" is every tree read.
        Index("ix_categories_parent_category_id", "parent_category_id"),
    )

    @property
    def is_active(self) -> bool:
        return self.status == CategoryStatus.ACTIVE

    @property
    def is_root(self) -> bool:
        return self.parent_category_id is None

    @property
    def image(self) -> str | None:
        """The picture's URL, for a page to put in an `<img>`."""
        return self.image_media.url if self.image_media is not None else None

    def __repr__(self) -> str:
        return f"<Category {self.slug}>"
