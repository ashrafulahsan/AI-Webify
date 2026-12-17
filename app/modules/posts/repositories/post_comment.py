"""Data access for comments on posts."""

import uuid
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.modules.posts.constants import CommentStatus
from app.modules.posts.models.post_comment import PostComment
from app.shared.repositories.base import BaseRepository
from app.shared.schemas.pagination import SupportsPagination
from app.shared.utils.pagination import calculate_offset

#: A thread reads oldest first, as a conversation does.
THREAD_ORDER = (PostComment.created_at, PostComment.id)


def _shown():
    """Comments the website shows: approved and live."""
    return (
        PostComment.status == CommentStatus.APPROVED.value,
        PostComment.deleted_at.is_(None),
    )


class PostCommentRepository(BaseRepository[PostComment]):
    model = PostComment

    async def reload(self, comment: PostComment) -> PostComment:
        """Load `comment` again with its author and post, for a response.

        A comment created in this session has neither relationship loaded,
        and reaching for one would be lazy IO.
        """
        statement = (
            select(PostComment)
            .where(PostComment.id == comment.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()

    async def list_thread(
        self, post_id: uuid.UUID, pagination: SupportsPagination
    ) -> tuple[list[PostComment], int]:
        """One page of a post's shown top-level comments, and their number."""
        conditions = (
            PostComment.post_id == post_id,
            PostComment.parent_id.is_(None),
            *_shown(),
        )
        total = (
            await self.session.execute(
                select(func.count()).select_from(PostComment).where(*conditions)
            )
        ).scalar_one()
        rows = await self.session.execute(
            select(PostComment)
            .where(*conditions)
            .order_by(*THREAD_ORDER)
            .offset(calculate_offset(pagination.page, pagination.page_size))
            .limit(pagination.page_size)
        )
        return list(rows.scalars().all()), int(total)

    async def shown_replies(
        self, parent_ids: Collection[uuid.UUID]
    ) -> list[PostComment]:
        """The shown replies to any of `parent_ids`, oldest first."""
        if not parent_ids:
            return []
        rows = await self.session.execute(
            select(PostComment)
            .where(PostComment.parent_id.in_(parent_ids), *_shown())
            .order_by(*THREAD_ORDER)
        )
        return list(rows.scalars().all())

    async def count_shown(
        self, post_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """How many comments the website shows under each post.

        A reply counts only while the comment it answers is shown too: it
        is not visible otherwise.
        """
        if not post_ids:
            return {}
        parent = aliased(PostComment)
        rows = await self.session.execute(
            select(PostComment.post_id, func.count())
            .outerjoin(parent, parent.id == PostComment.parent_id)
            .where(
                PostComment.post_id.in_(post_ids),
                *_shown(),
                (PostComment.parent_id.is_(None))
                | (
                    (parent.status == CommentStatus.APPROVED.value)
                    & parent.deleted_at.is_(None)
                ),
            )
            .group_by(PostComment.post_id)
        )
        return {post_id: int(count) for post_id, count in rows.all()}
