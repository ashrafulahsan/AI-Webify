"""Business logic for reactions to posts.

Any signed-in account reacts to a live post, once: reacting again replaces
the reaction, and taking it back removes the row. Reactions are not written
to the activity log - they change nothing anyone administers, and a busy
post would bury every real change under them.
"""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.exceptions import NotFoundException
from app.modules.posts.constants import ReactionType
from app.modules.posts.models.post_reaction import PostReaction
from app.modules.posts.repositories.post_reaction import PostReactionRepository
from app.modules.posts.schemas.post import reaction_totals
from app.modules.posts.services.post import PostService
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination

if TYPE_CHECKING:
    from app.modules.users.models.user import User


class ReactionService:
    """Coordinates reactions. Owns the transaction: writes commit."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = PostReactionRepository(session)
        self.posts = PostService(session)

    async def list_for_post(
        self,
        post_id: uuid.UUID,
        pagination: SupportsPagination,
        *,
        reaction: ReactionType | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[PostReaction], int]:
        """Who reacted to a post and how, newest first."""
        post = await self.posts.repository.get_or_raise(post_id)
        filters = [Filter.eq("post_id", post.id)]
        if reaction is not None:
            filters.append(Filter.eq("reaction", reaction.value))
        return await self.repository.paginate(
            pagination, filters=filters, sort_by=sort_by, sort_order=sort_order
        )

    async def list_mine(
        self,
        pagination: SupportsPagination,
        user: "User",
        *,
        reaction: ReactionType | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[PostReaction], int]:
        filters = [Filter.eq("user_id", user.id)]
        if reaction is not None:
            filters.append(Filter.eq("reaction", reaction.value))
        return await self.repository.paginate(
            pagination, filters=filters, sort_by=sort_by, sort_order=sort_order
        )

    async def react(
        self, post_id: uuid.UUID, reaction: ReactionType, user: "User"
    ) -> dict[str, Any]:
        """Set `user`'s reaction to a live post; returns the post's counts."""
        post = await self.posts.live_post(post_id)
        await self.repository.upsert(post.id, user.id, reaction.value)
        await self.session.commit()
        return await self._summary(post.id, reaction.value)

    async def withdraw(self, post_id: uuid.UUID, user: "User") -> None:
        """Take `user`'s reaction to a post back."""
        existing = await self.repository.get_for(post_id, user.id)
        if existing is None:
            raise NotFoundException("post_reaction")
        await self.repository.delete(existing)
        await self.session.commit()

    async def _summary(
        self, post_id: uuid.UUID, reaction: str | None
    ) -> dict[str, Any]:
        counts = reaction_totals((await self.repository.counts([post_id])).get(post_id))
        return {
            "post_id": post_id,
            "reaction": reaction,
            "reactions": counts,
            "reaction_total": sum(counts.values()),
        }
