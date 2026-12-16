"""Data access for categories."""

import uuid

from sqlalchemy import func, select

from app.modules.categories.constants import CategoryStatus
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_custom_field import CategoryCustomField
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository


class CategoryRepository(BaseRepository[Category]):
    model = Category
    default_sort_by = "sort_order"

    async def get_by_slug(self, slug: str) -> Category | None:
        return await self.get_by_field("slug", slug)

    @unscoped_lookup
    async def slug_exists(self, slug: str) -> bool:
        """Counts soft-deleted rows, matching the database's unique index."""
        result = await self.session.execute(
            select(select(Category.id).where(Category.slug == slug).exists())
        )
        return bool(result.scalar_one())

    async def image_in_use(self, url: str) -> bool:
        """Whether any category, deleted ones included, still shows `url`.

        Asked before an uploaded file is removed: a deleted category may be
        restored, and an image field may have been given another category's
        URL.
        """
        in_categories = select(Category.id).where(Category.image == url).exists()
        in_fields = (
            select(CategoryCustomField.id)
            .where(CategoryCustomField.value == url)
            .exists()
        )
        result = await self.session.execute(select(in_categories | in_fields))
        return bool(result.scalar_one())

    # -- Tree -----------------------------------------------------------

    async def list_for_type(
        self, type_id: uuid.UUID, *, active_only: bool = False
    ) -> list[Category]:
        """Every live category of a taxonomy, in the order a tree shows them."""
        conditions = [
            Category.category_type_id == type_id,
            Category.deleted_at.is_(None),
        ]
        if active_only:
            conditions.append(Category.status == CategoryStatus.ACTIVE.value)

        result = await self.session.execute(
            select(Category)
            .where(*conditions)
            .order_by(Category.sort_order, Category.name, Category.id)
        )
        return list(result.scalars().all())

    async def children_of(
        self, category_id: uuid.UUID, *, active_only: bool = False
    ) -> list[Category]:
        conditions = [
            Category.parent_category_id == category_id,
            Category.deleted_at.is_(None),
        ]
        if active_only:
            conditions.append(Category.status == CategoryStatus.ACTIVE.value)

        result = await self.session.execute(
            select(Category)
            .where(*conditions)
            .order_by(Category.sort_order, Category.name, Category.id)
        )
        return list(result.scalars().all())

    async def siblings_of(self, category: Category) -> list[Category]:
        """The category and its live siblings, locked for a reorder."""
        conditions = [
            Category.category_type_id == category.category_type_id,
            Category.deleted_at.is_(None),
        ]
        if category.parent_category_id is None:
            conditions.append(Category.parent_category_id.is_(None))
        else:
            conditions.append(
                Category.parent_category_id == category.parent_category_id
            )

        result = await self.session.execute(
            select(Category)
            .where(*conditions)
            .order_by(Category.sort_order, Category.name, Category.id)
            .with_for_update()
        )
        return list(result.scalars().all())

    async def count_children(self, category_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(Category)
            .where(
                Category.parent_category_id == category_id,
                Category.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())

    async def next_sort_order(
        self, type_id: uuid.UUID, parent_id: uuid.UUID | None
    ) -> int:
        """One past the last sibling's position: where a new category goes."""
        parent_condition = (
            Category.parent_category_id.is_(None)
            if parent_id is None
            else Category.parent_category_id == parent_id
        )
        result = await self.session.execute(
            select(func.max(Category.sort_order)).where(
                Category.category_type_id == type_id,
                Category.deleted_at.is_(None),
                parent_condition,
            )
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def ancestors_of(self, category: Category) -> list[Category]:
        """Every category above this one, nearest parent first.

        Walks the parent pointers a query at a time; `MAX_CATEGORY_DEPTH`
        bounds that. The loop stops on a repeat, so a cycle that somehow
        reached the database cannot hang the request.
        """
        seen: set[uuid.UUID] = {category.id}
        chain: list[Category] = []
        parent_id = category.parent_category_id

        while parent_id is not None and parent_id not in seen:
            parent = await self.get(parent_id)
            if parent is None:
                break

            chain.append(parent)
            seen.add(parent.id)
            parent_id = parent.parent_category_id

        return chain

    async def descendant_levels(self, category_id: uuid.UUID) -> list[set[uuid.UUID]]:
        """The ids beneath a category, one set per level, nearest first.

        Their union stops a category being moved under itself; their count is
        how many levels a moved branch adds below its new place.
        """
        levels: list[set[uuid.UUID]] = []
        found: set[uuid.UUID] = {category_id}
        frontier = [category_id]

        while frontier:
            result = await self.session.execute(
                select(Category.id).where(
                    Category.parent_category_id.in_(frontier),
                    Category.deleted_at.is_(None),
                )
            )
            level = {row for row in result.scalars().all() if row not in found}
            if not level:
                break

            levels.append(level)
            found.update(level)
            frontier = list(level)

        return levels
