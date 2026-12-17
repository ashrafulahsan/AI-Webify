"""The lists themselves: the overview, an item form, and the website's tree.

A list is a category, so it is created, renamed and retired under
`/categories`. What this module adds is the view a list editor and the
website need: which lists there are and what they hold, the form an item
answers, and one list with its sublists, fields and items in one response.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundException
from app.core.i18n import lookup_or
from app.modules.categories.constants import category_label_key
from app.modules.categories.labels import category_name
from app.modules.categories.models.category import Category
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.repositories.list_field import ListFieldRepository
from app.modules.lists.repositories.list_item import ListItemRepository
from app.modules.lists.schemas.list_field import ListFieldPublic
from app.modules.lists.schemas.list_item import ListItemPublic
from app.modules.lists.schemas.lists import ListPublicNode
from app.modules.lists.services.taxonomy import ListTaxonomy
from app.shared.custom_fields import public_custom_fields, typed_value

#: One list in the overview, with its live field and item counts.
ListOverview = tuple[Category, int, int]


class ListService:
    """Reads across lists. Writes nothing."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.taxonomy = ListTaxonomy(session)
        self.categories = CategoryRepository(session)
        self.fields = ListFieldRepository(session)
        self.items = ListItemRepository(session)

    async def lists(self, *, active_only: bool = False) -> list[ListOverview]:
        """Every list, in the categories' tree order, with what it holds.

        Here as well as under `/categories`, because filling lists in needs
        the list and `list.view` should be enough to get it.
        """
        categories = await self.taxonomy.lists(active_only=active_only)
        ids = [category.id for category in categories]
        fields = await self.fields.counts_by_category(ids) if ids else {}
        items = await self.items.counts_by_category(ids) if ids else {}
        return [
            (category, fields.get(category.id, 0), items.get(category.id, 0))
            for category in categories
        ]

    async def form(self, list_category_id: uuid.UUID) -> list[ListField]:
        """The active fields an item of the list answers, in form order.

        Exposed with `list.view` because writing an item needs the form, and
        filling a list in should not require the field-design permission.
        A retired list still has a form, for editing what it holds.
        """
        category = await self.taxonomy.resolve(list_category_id, active=False)
        return await self.fields.list_for_category(category.id, active_only=True)

    async def public_tree(
        self, category_slug: str, *, search: str | None = None
    ) -> ListPublicNode:
        """A list and every active sublist beneath it, for the website.

        Only an active list of an active taxonomy has a tree here; anything
        else reads as missing, and an inactive sublist is left out with its
        branch. Each node carries its active fields and its active items,
        each item's answers keyed by field. Three queries whatever the depth:
        the taxonomy's categories, then the subtree's fields and items by an
        `IN`.
        """
        root = await self.categories.get_by_slug(category_slug)
        if (
            root is None
            or not root.is_active
            or not root.category_type.is_active
            or not await self.taxonomy.is_list(root)
        ):
            raise NotFoundException("list")

        # A category's parent always shares its taxonomy, so every one of the
        # root's descendants is among these.
        taxonomy = await self.categories.list_for_type(
            root.category_type_id, active_only=True
        )
        by_parent: dict[uuid.UUID | None, list[Category]] = {}
        for category in taxonomy:
            by_parent.setdefault(category.parent_category_id, []).append(category)

        subtree: set[uuid.UUID] = set()
        frontier = [root]
        while frontier:
            subtree.update(node.id for node in frontier)
            frontier = [
                child
                for node in frontier
                for child in by_parent.get(node.id, [])
                if child.id not in subtree
            ]

        fields_by_list: dict[uuid.UUID, list[ListField]] = {}
        for field in await self.fields.list_for_categories(subtree, active_only=True):
            fields_by_list.setdefault(field.list_category_id, []).append(field)

        items_by_list: dict[uuid.UUID, list[ListItem]] = {}
        for item in await self.items.list_public(subtree, search=search):
            items_by_list.setdefault(item.list_category_id, []).append(item)

        def build(category: Category, seen: frozenset[uuid.UUID]) -> ListPublicNode:
            fields = fields_by_list.get(category.id, [])
            return ListPublicNode(
                id=category.id,
                name=category_name(category),
                slug=category.slug,
                description=lookup_or(
                    category_label_key(category.slug, "description"),
                    category.description,
                ),
                image=category.image,
                custom_fields=public_custom_fields(category.custom_fields),
                fields=[ListFieldPublic.model_validate(field) for field in fields],
                items=[
                    public_item(item, fields)
                    for item in items_by_list.get(category.id, [])
                ],
                children=[
                    build(child, seen | {child.id})
                    for child in by_parent.get(category.id, [])
                    if child.id not in seen
                ],
            )

        return build(root, frozenset({root.id}))


def public_item(item: ListItem, fields: list[ListField]) -> ListItemPublic:
    """An item as the website reads it: every active field of its list by
    key, typed, null where it gave no answer."""
    answers = {value.list_field_id: value for value in item.values}
    node = ListItemPublic.model_validate(item)
    node.values = {
        field.field_key: (
            typed_value(answers[field.id]) if field.id in answers else None
        )
        for field in fields
    }
    return node
