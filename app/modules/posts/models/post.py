"""Post model: one piece of writing, filed under a category."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.models.category import Category
from app.modules.media.models.media_file import MediaFile
from app.modules.posts.constants import (
    POST_EXCERPT_MAX_LENGTH,
    POST_SLUG_MAX_LENGTH,
    POST_STATUS_MAX_LENGTH,
    POST_TITLE_MAX_LENGTH,
    POST_VIDEO_URL_MAX_LENGTH,
    PostStatus,
)
from app.modules.posts.models.post_custom_field import PostCustomField
from app.modules.users.models.user import User
from app.shared.seo.model import SEOFieldsMixin
from app.shared.utils.dates import utc_now


class Post(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, SEOFieldsMixin):
    """One post: bwin's blog post, without the blog/article split.

    Its category is a row in `categories` of the Post Category taxonomy; the
    column cannot express that restriction, so the service checks it on every
    write. The text columns hold the default language.
    """

    title: Mapped[str] = mapped_column(
        String(POST_TITLE_MAX_LENGTH),
        nullable=False,
        doc="Default-language title; other languages are in `translations`.",
    )
    slug: Mapped[str] = mapped_column(
        String(POST_SLUG_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="The post's address. Changing it breaks links to the old one.",
    )
    excerpt: Mapped[str | None] = mapped_column(
        String(POST_EXCERPT_MAX_LENGTH),
        default=None,
        doc="Short summary for listings, and the fallback meta description.",
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)

    image_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file is deleted for good only once no live post shows it, so this
        # clears the picture of deleted posts alone.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The featured image: an image from the media library.",
    )
    featured_video_url: Mapped[str | None] = mapped_column(
        String(POST_VIDEO_URL_MAX_LENGTH),
        default=None,
        doc="A YouTube video, stored as its canonical watch address.",
    )
    featured_video_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="Or a video from the media library; never both.",
    )

    post_category_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`, as in the categories module: retiring a category must
        # not take the posts filed under it.
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending position within its category, from 0.",
    )

    status: Mapped[str] = mapped_column(
        String(POST_STATUS_MAX_LENGTH),
        default=PostStatus.DRAFT.value,
        server_default=PostStatus.DRAFT.value,
        nullable=False,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="When the post went live, or is due to. Null until first published.",
    )
    is_featured: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    allow_comments: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
        doc="Whether readers may comment. Existing comments stay either way.",
    )
    reading_minutes: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
        doc="Estimated from the default-language content whenever it changes.",
    )

    # -- People ---------------------------------------------------------
    # `SET NULL` throughout: removing an account must not remove the posts it
    # wrote, and a byline that outlives the account is the normal case.
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="Whose byline this carries - not necessarily who typed it in.",
    )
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

    # -- Relationships --------------------------------------------------
    # `foreign_keys` is spelled out: `posts` points at `users` three times and
    # at `media_files` three times, so SQLAlchemy cannot infer which column
    # each relationship travels along.
    post_category: Mapped[Category] = relationship(
        lazy="selectin", foreign_keys=lambda: [Post.post_category_id]
    )
    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Post.image_media_id]
    )
    featured_video_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Post.featured_video_media_id]
    )
    author: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Post.author_id]
    )
    custom_fields: Mapped[list[PostCustomField]] = relationship(
        back_populates="post",
        lazy="selectin",
        order_by=PostCustomField.sort_order,
        # The fields are part of the post: saving replaces the set, and a
        # field dropped from it is deleted rather than left behind.
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # The listing every reader sees: live posts, newest first.
        Index("ix_posts_status_published_at", "status", "published_at"),
        # A category's posts in order, and "where does a new post go".
        Index("ix_posts_post_category_id_sort_order", "post_category_id", "sort_order"),
    )

    # -- Derived state --------------------------------------------------

    @property
    def is_published(self) -> bool:
        return self.status == PostStatus.PUBLISHED

    @property
    def is_live(self) -> bool:
        """Whether a reader is served this post right now: published, and
        dated in the past."""
        return (
            self.status == PostStatus.PUBLISHED
            and self.published_at is not None
            and self.published_at <= utc_now()
        )

    @property
    def is_scheduled(self) -> bool:
        return self.is_published and not self.is_live

    @property
    def image(self) -> str | None:
        """The featured image's URL."""
        return self.image_media.url if self.image_media is not None else None

    def __repr__(self) -> str:
        return f"<Post {self.slug}>"
