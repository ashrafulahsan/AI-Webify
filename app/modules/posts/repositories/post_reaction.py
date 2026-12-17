"""Data access for reactions to posts."""

import uuid
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.modules.posts.models.post_reaction import PostReaction
from app.shared.repositories.base import BaseRepository


class PostReactionRepository(BaseRepository[PostReaction]):
    model = PostReaction

    async def get_for(
        self, post_id: uuid.UUID, user_id: uuid.UUID
    ) -> PostReaction | None:
        """One account's reaction to one post, if it has reacted."""
        result = await self.session.execute(
            select(PostReaction).where(
                PostReaction.post_id == post_id, PostReaction.user_id == user_id
            )
        )
        return result.scalar_one_or_none()

    async def upsert(
        self, post_id: uuid.UUID, user_id: uuid.UUID, reaction: str
    ) -> None:
        """Set one account's reaction to one post, replacing any it gave.

        One statement, so two taps arriving together cannot both insert and
        trip the unique constraint.
        """
        statement = insert(PostReaction).values(
            post_id=post_id, user_id=user_id, reaction=reaction
        )
        statement = statement.on_conflict_do_update(
            constraint="uq_post_reactions_post_user",
            set_={"reaction": statement.excluded.reaction, "updated_at": func.now()},
            where=PostReaction.reaction != statement.excluded.reaction,
        )
        await self.session.execute(statement)

    async def counts(
        self, post_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, dict[str, int]]:
        """How many of each reaction every post has; posts with none are
        left out."""
        if not post_ids:
            return {}
        rows = await self.session.execute(
            select(PostReaction.post_id, PostReaction.reaction, func.count())
            .where(PostReaction.post_id.in_(post_ids))
            .group_by(PostReaction.post_id, PostReaction.reaction)
        )
        counts: dict[uuid.UUID, dict[str, int]] = {}
        for post_id, reaction, count in rows.all():
            counts.setdefault(post_id, {})[reaction] = int(count)
        return counts
