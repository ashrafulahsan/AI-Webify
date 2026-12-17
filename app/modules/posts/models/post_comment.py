"""Post comment: what a signed-in reader wrote under a post."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.posts.constants import COMMENT_STATUS_MAX_LENGTH, CommentStatus
from app.modules.posts.models.post import Post
from app.modules.users.models.user import User


class PostComment(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """One comment, or a reply to one.

    Replies go one level deep: `parent_id` names a top-level comment of the
    same post. Nothing is shown on the website until `status` is
    `approved`, as for bwin's course reviews. The body is the author's own
    words, so it is not translated.
    """

    post_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # Posts are soft deleted, so this fires only on a purge.
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A comment outlives the account that wrote it, unsigned.
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("post_comments.id", ondelete="CASCADE"),
        default=None,
        index=True,
        doc="The comment this replies to; null for a top-level comment.",
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(COMMENT_STATUS_MAX_LENGTH),
        default=CommentStatus.PENDING.value,
        server_default=CommentStatus.PENDING.value,
        nullable=False,
    )
    edited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="When the author last changed the body; null if never.",
    )
    moderated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    moderated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    post: Mapped[Post] = relationship(
        lazy="selectin", foreign_keys=lambda: [PostComment.post_id]
    )
    user: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [PostComment.user_id]
    )

    __table_args__ = (
        # A post's shown comments, oldest first: the website's thread.
        Index(
            "ix_post_comments_post_status_created", "post_id", "status", "created_at"
        ),
    )

    @property
    def is_approved(self) -> bool:
        return self.status == CommentStatus.APPROVED

    @property
    def is_reply(self) -> bool:
        return self.parent_id is not None

    def __repr__(self) -> str:
        return f"<PostComment {self.id}>"
