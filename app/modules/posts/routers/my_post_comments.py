"""Self-service comments: what I wrote under posts.

Holding a valid access token is the whole check, as for `/my-activity-logs`:
these routes act only on the caller's own comments, and the author always
comes from the token. Someone else's comment is not found here.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.posts.constants import CommentStatus
from app.modules.posts.schemas.comment import (
    CommentCreate,
    CommentEdit,
    MyCommentRead,
)
from app.modules.posts.services.comment import CommentService
from app.shared.access.markers import own_account
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/my-post-comments", tags=["Post Comments"], dependencies=[own_account()]
)

CommentId = Annotated[uuid.UUID, Path(description="Your comment's identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[MyCommentRead]],
    summary="List your comments",
    description="Newest first, whether shown yet or not.",
)
async def list_my_comments(
    db: DbSession,
    user: CurrentUser,
    pagination: PaginationDep,
    sort: SortDep,
    post_id: Annotated[uuid.UUID | None, Query(description="Filter by post.")] = None,
    comment_status: Annotated[
        CommentStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
) -> APIResponse[Page[MyCommentRead]]:
    comments, total = await CommentService(db).list_mine(
        pagination,
        user,
        post_id=post_id,
        status=comment_status,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [MyCommentRead.model_validate(comment) for comment in comments],
        total,
        pagination,
        message=Message("posts.comments_fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[MyCommentRead],
    status_code=status.HTTP_201_CREATED,
    summary="Comment on a post",
    description=(
        "On a live post that allows comments, or as a reply to one of its "
        "shown top-level comments (`parent_id`). It waits for a moderator's "
        "approval unless you moderate comments yourself; `status` says "
        "which."
    ),
)
async def create_my_comment(
    db: DbSession, user: CurrentUser, payload: CommentCreate
) -> APIResponse[MyCommentRead]:
    comment = await CommentService(db).create_mine(payload, user)

    return created_response(
        data=MyCommentRead.model_validate(comment),
        message=Message("posts.comment_created"),
    )


@router.patch(
    "/{comment_id}",
    response_model=APIResponse[MyCommentRead],
    summary="Edit your comment",
    description=(
        "Changes the wording, which sends the comment back for approval "
        "unless you moderate comments yourself. The post must still take "
        "comments."
    ),
)
async def edit_my_comment(
    db: DbSession, user: CurrentUser, comment_id: CommentId, payload: CommentEdit
) -> APIResponse[MyCommentRead]:
    comment = await CommentService(db).edit_mine(comment_id, payload, user)

    return success_response(
        data=MyCommentRead.model_validate(comment),
        message=Message("posts.comment_edited"),
    )


@router.delete(
    "/{comment_id}",
    response_model=APIResponse[None],
    summary="Delete your comment",
    description="Its replies drop out of sight with it.",
)
async def delete_my_comment(
    db: DbSession, user: CurrentUser, comment_id: CommentId
) -> APIResponse[None]:
    await CommentService(db).delete_mine(comment_id, user)

    return deleted_response(Message("posts.comment_deleted"))
