"""Request and response schemas for reactions to posts."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.posts.constants import ReactionType, reaction_label
from app.modules.posts.schemas.comment import CommentPost
from app.modules.posts.schemas.post import PostAuthor


class ReactionSet(BaseModel):
    """How you react to a post; it replaces any reaction you gave before."""

    reaction: ReactionType


class _ReactionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _localize(self) -> "_ReactionView":
        self.reaction_label = reaction_label(  # type: ignore[attr-defined]
            self.reaction  # type: ignore[attr-defined]
        ).render()
        return self


class PostReactionRead(_ReactionView):
    """One account's reaction, as the admin panel lists them."""

    user_id: uuid.UUID
    user: PostAuthor
    reaction: str
    reaction_label: str = Field(
        default="", description="The reaction, in the request language."
    )
    created_at: datetime
    updated_at: datetime


class MyReactionRead(_ReactionView):
    """One of your own reactions."""

    post_id: uuid.UUID
    post: CommentPost
    reaction: str
    reaction_label: str = ""
    created_at: datetime
    updated_at: datetime


class ReactionSummary(BaseModel):
    """A post's reactions after yours changed."""

    post_id: uuid.UUID
    reaction: str | None = Field(description="Yours now; null if you have none.")
    reaction_label: str | None = None
    reactions: dict[str, int] = Field(
        description="How many of each reaction the post has, every type listed."
    )
    reaction_total: int

    @model_validator(mode="after")
    def _localize(self) -> "ReactionSummary":
        if self.reaction is not None:
            self.reaction_label = reaction_label(self.reaction).render()
        return self
