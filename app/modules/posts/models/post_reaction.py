"""Post reaction: how one signed-in reader reacted to one post."""

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.posts.constants import REACTION_MAX_LENGTH
from app.modules.posts.models.post import Post
from app.modules.users.models.user import User


class PostReaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One account's reaction to one post; reacting again replaces it.

    Not soft deleted: taking a reaction back removes the row, and no one
    needs to see what someone once felt about a post.
    """

    post_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # A reaction is the account's, and goes with it.
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reaction: Mapped[str] = mapped_column(
        String(REACTION_MAX_LENGTH),
        nullable=False,
        doc="A `ReactionType` value.",
    )

    post: Mapped[Post] = relationship(
        lazy="selectin", foreign_keys=lambda: [PostReaction.post_id]
    )
    user: Mapped[User] = relationship(
        lazy="selectin", foreign_keys=lambda: [PostReaction.user_id]
    )

    __table_args__ = (
        UniqueConstraint("post_id", "user_id", name="uq_post_reactions_post_user"),
    )

    def __repr__(self) -> str:
        return f"<PostReaction {self.reaction}>"
