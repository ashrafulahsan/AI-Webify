"""Which categories are lists: the module's central rule.

A field and an item each point at a row in `categories`, and a foreign key
can only say "some category", never "a category of the List Category
taxonomy". Both services ask here on every write rather than trusting the
client, as the menus module does for navigations.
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
from app.modules.lists.constants import LIST_CATEGORY_TYPE_ID, LIST_CATEGORY_TYPE_SLUG


class ListTaxonomy:
    """Finds the List Category type and checks that a category is a list."""

    def __init__(self, session: AsyncSession) -> None:
        self.types = CategoryTypeRepository(session)
        self.categories = CategoryRepository(session)

    async def find(self) -> CategoryType | None:
        """The List Category type: by its pinned id, else by its slug."""
        taxonomy = await self.types.get(LIST_CATEGORY_TYPE_ID)
        if taxonomy is None:
            taxonomy = await self.types.get_by_slug(LIST_CATEGORY_TYPE_SLUG)
        return taxonomy

    async def require(self) -> CategoryType:
        taxonomy = await self.find()
        if taxonomy is None:
            # Seeded by migration, so someone deleted it. Say what is missing
            # rather than failing somewhere less clear.
            raise ConflictException(
                Message("lists.taxonomy_missing", slug=LIST_CATEGORY_TYPE_SLUG)
            )
        return taxonomy

    async def is_list(self, category: Category) -> bool:
        taxonomy = await self.find()
        return taxonomy is not None and category.category_type_id == taxonomy.id

    async def resolve(self, category_id: uuid.UUID, *, active: bool = True) -> Category:
        """Fetch a category and insist it is a list.

        `active=False` lets reads and restores reach a retired list; adding a
        field or an item to one is refused.
        """
        taxonomy = await self.require()
        category = await self.categories.get(category_id)
        if category is None:
            raise BadRequestException(
                Message("lists.unknown_list", id=str(category_id))
            )

        if category.category_type_id != taxonomy.id:
            raise BadRequestException(
                Message(
                    "lists.not_a_list",
                    category=category_name(category),
                    type=category_type_name(taxonomy),
                )
            )

        if active and not category.is_active:
            raise BadRequestException(
                Message("lists.list_inactive", list=category_name(category))
            )
        return category

    async def ensure_restorable(self, category_id: uuid.UUID) -> Category:
        """The list a deleted field or item belongs to, if it can come back.

        Its category must be live, and still a list: nothing kept it in the
        taxonomy while the field or item was deleted.
        """
        category = await self.categories.get(category_id, include_deleted=True)
        if category is not None and category.deleted_at is not None:
            raise ConflictException(
                Message("lists.restore_list_first", list=category_name(category))
            )
        return await self.resolve(category_id, active=False)

    async def lists(self, *, active_only: bool = False) -> list[Category]:
        """Every list, in the categories' tree order."""
        taxonomy = await self.require()
        return await self.categories.list_for_type(taxonomy.id, active_only=active_only)
