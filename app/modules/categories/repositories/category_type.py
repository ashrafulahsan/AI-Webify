"""Data access for category types."""

import uuid

from sqlalchemy import func, select

from app.modules.categories.constants import CategoryStatus
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository


class CategoryTypeRepository(BaseRepository[CategoryType]):
    model = CategoryType
    default_sort_by = "name"

    async def get_by_slug(self, slug: str) -> CategoryType | None:
        return await self.get_by_field("slug", slug)

    async def get_by_name(
        self, name: str, *, include_deleted: bool = False
    ) -> CategoryType | None:
        """Case-insensitive lookup, so `Blog` collides with `blog`."""
        conditions = [func.lower(CategoryType.name) == name.lower()]
        if not include_deleted:
            conditions.append(CategoryType.deleted_at.is_(None))

        result = await self.session.execute(select(CategoryType).where(*conditions))
        return result.scalar_one_or_none()

    @unscoped_lookup
    async def slug_exists(self, slug: str) -> bool:
        """Callback for the slug helpers.

        Counts soft-deleted rows: the column is unique at the database level,
        so a deleted type still holds its slug.
        """
        result = await self.session.execute(
            select(select(CategoryType.id).where(CategoryType.slug == slug).exists())
        )
        return bool(result.scalar_one())

    async def active_ids(self) -> list[uuid.UUID]:
        """Every live, active type: the taxonomies the website may show."""
        result = await self.session.execute(
            select(CategoryType.id).where(
                CategoryType.deleted_at.is_(None),
                CategoryType.status == CategoryStatus.ACTIVE.value,
            )
        )
        return list(result.scalars().all())

    async def count_categories(self, type_id: uuid.UUID) -> int:
        """How many live categories a taxonomy holds.

        Asked before a delete, so the refusal can say what is in the way
        rather than surfacing a foreign key violation.
        """
        result = await self.session.execute(
            select(func.count())
            .select_from(Category)
            .where(
                Category.category_type_id == type_id,
                Category.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())
