"""Which categories posts are filed under: the module's central rule.

A post points at a row in `categories`, and a foreign key can only say
"some category", never "a category of the Post Category taxonomy". The
services ask here on every write rather than trusting the client, as the
menus and lists modules do.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestException, ConflictException
from app.core.i18n import Message
from app.modules.categories.labels import category_name, category_type_name
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.categories.repositories.category_type import CategoryTypeRepository
from app.modules.posts.constants import POST_CATEGORY_TYPE_ID, POST_CATEGORY_TYPE_SLUG


class PostTaxonomy:
    """Finds the Post Category type and checks that a category is of it."""

    def __init__(self, session: AsyncSession) -> None:
        self.types = CategoryTypeRepository(session)
        self.categories = CategoryRepository(session)

    async def find(self) -> CategoryType | None:
        """The Post Category type: by its pinned id, else by its slug."""
        taxonomy = await self.types.get(POST_CATEGORY_TYPE_ID)
        if taxonomy is None:
            taxonomy = await self.types.get_by_slug(POST_CATEGORY_TYPE_SLUG)
        return taxonomy

    async def require(self) -> CategoryType:
        taxonomy = await self.find()
        if taxonomy is None:
            # Seeded by migration, so someone deleted it. Say what is missing
            # rather than failing somewhere less clear.
            raise ConflictException(
                Message("posts.taxonomy_missing", slug=POST_CATEGORY_TYPE_SLUG)
            )
        return taxonomy

    async def resolve(self, category_id: uuid.UUID, *, active: bool = True) -> Category:
        """Fetch a category and insist posts may be filed under it.

        `active=False` lets restores reach a retired category; filing a post
        under one is refused.
        """
        taxonomy = await self.require()
        category = await self.categories.get(category_id)
        if category is None:
            raise BadRequestException(
                Message("posts.unknown_category", id=str(category_id))
            )

        if category.category_type_id != taxonomy.id:
            raise BadRequestException(
                Message(
                    "posts.not_a_post_category",
                    category=category_name(category),
                    type=category_type_name(taxonomy),
                )
            )

        if active and not category.is_active:
            raise BadRequestException(
                Message("posts.category_inactive", category=category_name(category))
            )
        return category

    async def ensure_restorable(self, category_id: uuid.UUID) -> Category:
        """The category a deleted post was filed under, if it can come back.

        The category must be live, and still of the taxonomy: nothing kept
        it there while the post was deleted.
        """
        category = await self.categories.get(category_id, include_deleted=True)
        if category is not None and category.deleted_at is not None:
            raise ConflictException(
                Message(
                    "posts.restore_category_first", category=category_name(category)
                )
            )
        return await self.resolve(category_id, active=False)

    async def categories_of(self, *, active_only: bool = False) -> list[Category]:
        """Every category of the taxonomy, in the categories' tree order."""
        taxonomy = await self.require()
        return await self.categories.list_for_type(taxonomy.id, active_only=active_only)

    async def visible_category_ids(self) -> set[uuid.UUID]:
        """The categories whose posts the website shows: the active ones."""
        taxonomy = await self.find()
        if taxonomy is None:
            return set()
        active = await self.categories.list_for_type(taxonomy.id, active_only=True)
        return {category.id for category in active}

    async def public_category(self, slug: str) -> Category | None:
        """An active category of the taxonomy by slug, as the website sees it."""
        taxonomy = await self.find()
        category = await self.categories.get_by_slug(slug)
        if (
            taxonomy is None
            or category is None
            or category.category_type_id != taxonomy.id
            or not category.is_active
        ):
            return None
        return category
