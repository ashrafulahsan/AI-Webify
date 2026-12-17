"""Self-service reactions: how I reacted to posts.

Holding a valid access token is the whole check: these routes act only on
the caller's own reactions, one per post.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.posts.constants import ReactionType
from app.modules.posts.schemas.reaction import (
    MyReactionRead,
    ReactionSet,
    ReactionSummary,
)
from app.modules.posts.services.reaction import ReactionService
from app.shared.access.markers import own_account
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/my-post-reactions", tags=["Post Reactions"], dependencies=[own_account()]
)

PostId = Annotated[uuid.UUID, Path(description="The post reacted to.")]


@router.get(
    "",
    response_model=APIResponse[Page[MyReactionRead]],
    summary="List your reactions",
    description="Newest first; `reaction` keeps one kind.",
)
async def list_my_reactions(
    db: DbSession,
    user: CurrentUser,
    pagination: PaginationDep,
    sort: SortDep,
    reaction: Annotated[
        ReactionType | None, Query(description="Only this reaction.")
    ] = None,
) -> APIResponse[Page[MyReactionRead]]:
    reactions, total = await ReactionService(db).list_mine(
        pagination,
        user,
        reaction=reaction,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [MyReactionRead.model_validate(entry) for entry in reactions],
        total,
        pagination,
        message=Message("posts.reactions_fetched"),
    )


@router.put(
    "/{post_id}",
    response_model=APIResponse[ReactionSummary],
    summary="React to a post",
    description=(
        "Sets your reaction to a live post, replacing any you gave before. "
        "Returns the post's counts with yours in them."
    ),
)
async def set_my_reaction(
    db: DbSession, user: CurrentUser, post_id: PostId, payload: ReactionSet
) -> APIResponse[ReactionSummary]:
    summary = await ReactionService(db).react(post_id, payload.reaction, user)

    return success_response(
        data=ReactionSummary.model_validate(summary),
        message=Message("posts.reaction_saved"),
    )


@router.delete(
    "/{post_id}",
    response_model=APIResponse[None],
    summary="Take your reaction back",
    description="`404` when you have not reacted to the post.",
)
async def delete_my_reaction(
    db: DbSession, user: CurrentUser, post_id: PostId
) -> APIResponse[None]:
    await ReactionService(db).withdraw(post_id, user)

    return deleted_response(Message("posts.reaction_removed"))
