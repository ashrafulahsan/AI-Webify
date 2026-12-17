"""Data access for posts."""

import uuid
from collections.abc import Collection

from sqlalchemy import ColumnElement, and_, func, select

from app.modules.posts.constants import POST_SEARCH_FIELDS, PostOrder, PostStatus
from app.modules.posts.models.post import Post
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository
from app.shared.repositories.filters import build_search_condition
from app.shared.schemas.pagination import SupportsPagination
from app.shared.utils.dates import utc_now
from app.shared.utils.pagination import calculate_offset

#: The order editors set within a category. Newest first, then the id, only
#: break ties.
MANUAL_ORDER = (Post.sort_order, Post.published_at.desc(), Post.id)
#: Newest published first: what a reader expects of a feed.
LATEST_ORDER = (Post.published_at.desc(), Post.id)


def live() -> ColumnElement[bool]:
    """Posts a reader is served now: live, published, dated in the past."""
    return and_(
        Post.deleted_at.is_(None),
        Post.status == PostStatus.PUBLISHED.value,
        Post.published_at.is_not(None),
        Post.published_at <= utc_now(),
    )


class PostRepository(BaseRepository[Post]):
    model = Post

    async def get_by_slug(self, slug: str) -> Post | None:
        return await self.get_by_field("slug", slug)

    @unscoped_lookup
    async def slug_exists(self, slug: str) -> bool:
        """Counts soft-deleted rows, matching the database's unique index."""
        result = await self.session.execute(
            select(select(Post.id).where(Post.slug == slug).exists())
        )
        return bool(result.scalar_one())

    async def siblings_of(self, post: Post) -> list[Post]:
        """The post and the other live posts of its category, locked for a
        reorder."""
        result = await self.session.execute(
            select(Post)
            .where(
                Post.post_category_id == post.post_category_id,
                Post.deleted_at.is_(None),
            )
            .order_by(Post.sort_order, Post.created_at, Post.id)
            .with_for_update()
        )
        return list(result.scalars().all())

    async def next_sort_order(self, category_id: uuid.UUID) -> int:
        """One past the last post's position: where a new post goes."""
        result = await self.session.execute(
            select(func.max(Post.sort_order)).where(
                Post.post_category_id == category_id, Post.deleted_at.is_(None)
            )
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def count_in_category(self, category_id: uuid.UUID) -> int:
        """Live posts filed under a category: what keeps it in use."""
        result = await self.session.execute(
            select(func.count())
            .select_from(Post)
            .where(Post.post_category_id == category_id, Post.deleted_at.is_(None))
        )
        return int(result.scalar_one())

    async def list_public(
        self,
        pagination: SupportsPagination,
        *,
        category_ids: Collection[uuid.UUID] | None = None,
        search: str | None = None,
        author_id: uuid.UUID | None = None,
        featured_only: bool = False,
        order: PostOrder = PostOrder.LATEST,
    ) -> tuple[list[Post], int]:
        """One page of live posts, and how many there are.

        `category_ids` keeps the posts filed under any of them; an empty
        collection matches nothing.
        """
        conditions = [live()]
        if category_ids is not None:
            conditions.append(Post.post_category_id.in_(category_ids))
        if search:
            conditions.append(build_search_condition(Post, search, POST_SEARCH_FIELDS))
        if author_id is not None:
            conditions.append(Post.author_id == author_id)
        if featured_only:
            conditions.append(Post.is_featured.is_(True))

        total = (
            await self.session.execute(
                select(func.count()).select_from(Post).where(*conditions)
            )
        ).scalar_one()
        ordering = MANUAL_ORDER if order is PostOrder.MANUAL else LATEST_ORDER
        rows = await self.session.execute(
            select(Post)
            .where(*conditions)
            .order_by(*ordering)
            .offset(calculate_offset(pagination.page, pagination.page_size))
            .limit(pagination.page_size)
        )
        return list(rows.scalars().all()), int(total)

    async def get_live_by_slug(self, slug: str) -> Post | None:
        result = await self.session.execute(
            select(Post).where(Post.slug == slug, live())
        )
        return result.scalar_one_or_none()

    async def get_live(self, post_id: uuid.UUID) -> Post | None:
        result = await self.session.execute(
            select(Post).where(Post.id == post_id, live())
        )
        return result.scalar_one_or_none()

    async def reload(self, post: Post) -> Post:
        """Load `post` again with everything it renders.

        Needed after a flush that deleted a custom field: `refresh()`
        cascades its expiry to the remaining fields without loading them
        again, so rendering one would be lazy IO. A query with
        `populate_existing` runs the whole eager chain.
        """
        statement = (
            select(Post)
            .where(Post.id == post.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()
