"""Comment moderation endpoints: every reader's comments, for moderators.

Every route needs `post_comment.view`; deciding and deleting need their own
code as well - see [permissions.py](../permissions.py). Readers write their
comments through `/my-post-comments`, which needs no permission.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.posts.constants import CommentStatus
from app.modules.posts.permissions import (
    can_delete_comments,
    can_moderate_comments,
    can_view_comments,
)
from app.modules.posts.schemas.comment import CommentModeration, CommentRead
from app.modules.posts.services.comment import CommentService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/post-comments", tags=["Post Comments"], dependencies=[can_view_comments()]
)

CommentId = Annotated[uuid.UUID, Path(description="Comment identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[CommentRead]],
    summary="List comments",
    description=(
        "Paginated comments of every status, newest first. "
        "`?status=pending` is the moderation queue. Search looks at the "
        "comment's text."
    ),
)
async def list_comments(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    post_id: Annotated[uuid.UUID | None, Query(description="Filter by post.")] = None,
    comment_status: Annotated[
        CommentStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
    user_id: Annotated[uuid.UUID | None, Query(description="Filter by author.")] = None,
) -> APIResponse[Page[CommentRead]]:
    comments, total = await CommentService(db).list_comments(
        pagination,
        search=search.search,
        post_id=post_id,
        status=comment_status,
        user_id=user_id,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [CommentRead.model_validate(comment) for comment in comments],
        total,
        pagination,
        message=Message("posts.comments_fetched"),
    )


@router.get(
    "/{comment_id}",
    response_model=APIResponse[CommentRead],
    summary="Get a comment",
)
async def get_comment(db: DbSession, comment_id: CommentId) -> APIResponse[CommentRead]:
    comment = await CommentService(db).get(comment_id)

    return success_response(
        data=CommentRead.model_validate(comment),
        message=Message("posts.comment_fetched"),
    )


@router.patch(
    "/{comment_id}",
    response_model=APIResponse[CommentRead],
    summary="Moderate a comment",
    description=(
        "`approved` shows the comment on the website; `rejected` or "
        "`pending` hides it, and its replies with it."
    ),
    dependencies=[can_moderate_comments()],
)
async def moderate_comment(
    db: DbSession, actor: CurrentUser, comment_id: CommentId, payload: CommentModeration
) -> APIResponse[CommentRead]:
    comment = await CommentService(db).moderate(comment_id, payload.status, actor=actor)

    return success_response(
        data=CommentRead.model_validate(comment),
        message=Message("posts.comment_moderated"),
    )


@router.delete(
    "/{comment_id}",
    response_model=APIResponse[None],
    summary="Delete a comment",
    description="Soft delete; its replies drop out of sight with it.",
    dependencies=[can_delete_comments()],
)
async def delete_comment(
    db: DbSession, actor: CurrentUser, comment_id: CommentId
) -> APIResponse[None]:
    await CommentService(db).delete(comment_id, actor=actor)

    return deleted_response(Message("posts.comment_deleted"))


@router.post(
    "/{comment_id}/restore",
    response_model=APIResponse[CommentRead],
    summary="Restore a deleted comment",
    description="It comes back with the status it had.",
    dependencies=[can_delete_comments()],
)
async def restore_comment(
    db: DbSession, actor: CurrentUser, comment_id: CommentId
) -> APIResponse[CommentRead]:
    comment = await CommentService(db).restore(comment_id, actor=actor)

    return success_response(
        data=CommentRead.model_validate(comment),
        message=Message("posts.comment_restored"),
    )
