"""Which categories a ticket may be filed under.

A ticket points at a row in `categories`, and a foreign key can only say
"some category", never "a category of the Support Ticket taxonomy". The
service asks here on every write rather than trusting the client, as the
menus, lists and posts modules do.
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
from app.modules.support.constants import (
    SUPPORT_CATEGORY_TYPE_ID,
    SUPPORT_CATEGORY_TYPE_SLUG,
)


class SupportTaxonomy:
    """Finds the Support Ticket type and checks that a category is of it."""

    def __init__(self, session: AsyncSession) -> None:
        self.types = CategoryTypeRepository(session)
        self.categories = CategoryRepository(session)

    async def find(self) -> CategoryType | None:
        """The Support Ticket type: by its pinned id, else by its slug."""
        taxonomy = await self.types.get(SUPPORT_CATEGORY_TYPE_ID)
        if taxonomy is None:
            taxonomy = await self.types.get_by_slug(SUPPORT_CATEGORY_TYPE_SLUG)
        return taxonomy

    async def require(self) -> CategoryType:
        taxonomy = await self.find()
        if taxonomy is None:
            # Seeded by migration, so someone deleted it.
            raise ConflictException(
                Message("support.taxonomy_missing", slug=SUPPORT_CATEGORY_TYPE_SLUG)
            )
        return taxonomy

    async def resolve(self, category_id: uuid.UUID) -> Category:
        """A live, active category of the taxonomy, or a refusal saying why.

        Without the taxonomy check any category id would do, and the
        statistics would start counting blog topics.
        """
        taxonomy = await self.require()
        category = await self.categories.get(category_id)
        if category is None:
            raise BadRequestException(
                Message("support.unknown_category", id=str(category_id))
            )
        if category.category_type_id != taxonomy.id:
            raise BadRequestException(
                Message(
                    "support.not_a_support_category",
                    category=category_name(category),
                    type=category_type_name(taxonomy),
                )
            )
        if not category.is_active:
            raise BadRequestException(
                Message("support.category_inactive", category=category_name(category))
            )
        return category

    async def categories_of(self) -> list[Category]:
        """Every live category of the taxonomy, inactive ones too, so tickets
        filed under a retired topic can still be filtered by it. Empty when
        the taxonomy is gone."""
        taxonomy = await self.find()
        if taxonomy is None:
            return []
        return await self.categories.list_for_type(taxonomy.id, active_only=False)
