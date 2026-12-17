"""Request and response schemas for comments on posts."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.posts.constants import (
    COMMENT_BODY_MAX_LENGTH,
    CommentStatus,
    comment_status_label,
)
from app.modules.posts.labels import post_title
from app.modules.posts.schemas.post import PostAuthor


def clean_body(value: str) -> str:
    """Trim a comment; refuse one with nothing in it.

    Kept as plain text: the website escapes it, so markup shows as typed.
    """
    body = value.strip()
    if not body:
        # Translated through `validation.comment_blank`.
        raise PydanticCustomError("comment_blank", "The comment cannot be blank.")
    return body


class CommentCreate(BaseModel):
    """A comment on a live post, or a reply to one of its comments."""

    post_id: uuid.UUID = Field(description="The post commented on.")
    body: str = Field(min_length=1, max_length=COMMENT_BODY_MAX_LENGTH)
    parent_id: uuid.UUID | None = Field(
        default=None,
        description="The comment replied to: a shown top-level comment of the "
        "same post. Replies go one level deep.",
    )

    @field_validator("body")
    @classmethod
    def _check_body(cls, value: str) -> str:
        return clean_body(value)


class CommentEdit(BaseModel):
    """New wording for your own comment."""

    body: str = Field(min_length=1, max_length=COMMENT_BODY_MAX_LENGTH)

    @field_validator("body")
    @classmethod
    def _check_body(cls, value: str) -> str:
        return clean_body(value)


class CommentModeration(BaseModel):
    """A moderator's decision on a comment."""

    status: CommentStatus = Field(
        description="`approved` shows it on the website; `rejected` or "
        "`pending` hides it."
    )


# -- Responses ------------------------------------------------------------


class CommentPost(BaseModel):
    """The post a comment is on, by name."""

    id: uuid.UUID
    title: str
    slug: str

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if isinstance(data, dict) or not hasattr(data, "content"):
            return data
        return {"id": data.id, "title": post_title(data), "slug": data.slug}


class _CommentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _localize(self) -> "_CommentView":
        if "status_label" in type(self).model_fields:
            self.status_label = comment_status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class CommentRead(_CommentView):
    """A comment as a moderator sees it."""

    id: uuid.UUID
    post_id: uuid.UUID
    post: CommentPost
    parent_id: uuid.UUID | None
    body: str
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    user_id: uuid.UUID | None
    user: PostAuthor | None = Field(
        description="Who wrote it; null once their account is gone."
    )
    edited_at: datetime | None
    moderated_by: uuid.UUID | None
    moderated_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MyCommentRead(_CommentView):
    """One of your own comments, with whether it is shown yet."""

    id: uuid.UUID
    post_id: uuid.UUID
    post: CommentPost
    parent_id: uuid.UUID | None
    body: str
    status: str
    status_label: str = ""
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CommentPublic(BaseModel):
    """A shown comment, as the website renders it, with its shown replies."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    parent_id: uuid.UUID | None
    body: str
    user: PostAuthor | None = Field(
        description="Who wrote it; null once their account is gone."
    )
    edited_at: datetime | None
    created_at: datetime
    replies: list["CommentPublic"] = Field(
        default_factory=list, description="Oldest first; one level deep."
    )

    @field_validator("replies", mode="before")
    @classmethod
    def _filled_by_the_service(cls, value: Any) -> Any:
        # A row has no `replies`; the service builds the thread.
        return value if isinstance(value, list) else []


CommentPublic.model_rebuild()
