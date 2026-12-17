"""Data access for list items and their answers."""

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import func, or_, select

from app.modules.lists.constants import LIST_ITEM_SEARCH_FIELDS, ListStatus
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.models.list_item_value import ListItemValue
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository

#: The order a list shows its items in. The title and id only break ties.
LIST_ORDER = (ListItem.sort_order, ListItem.title, ListItem.id)

#: One answer, ready to store: the field it belongs to and its stored text.
ResolvedValue = tuple[ListField, str]


class ListItemRepository(BaseRepository[ListItem]):
    model = ListItem
    default_sort_by = "sort_order"

    async def get_by_slug(self, slug: str) -> ListItem | None:
        return await self.get_by_field("slug", slug)

    @unscoped_lookup
    async def slug_exists(self, slug: str) -> bool:
        """Counts soft-deleted rows, matching the database's unique index."""
        result = await self.session.execute(
            select(select(ListItem.id).where(ListItem.slug == slug).exists())
        )
        return bool(result.scalar_one())

    async def siblings_of(self, item: ListItem) -> list[ListItem]:
        """The item and the other live items of its list, locked for a
        reorder."""
        result = await self.session.execute(
            select(ListItem)
            .where(
                ListItem.list_category_id == item.list_category_id,
                ListItem.deleted_at.is_(None),
            )
            .order_by(*LIST_ORDER)
            .with_for_update()
        )
        return list(result.scalars().all())

    async def next_sort_order(self, category_id: uuid.UUID) -> int:
        """One past the last item's position: where a new item goes."""
        result = await self.session.execute(
            select(func.max(ListItem.sort_order)).where(
                ListItem.list_category_id == category_id,
                ListItem.deleted_at.is_(None),
            )
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def count_in_category(self, category_id: uuid.UUID) -> int:
        """Live items of a list: what keeps its category in use."""
        result = await self.session.execute(
            select(func.count())
            .select_from(ListItem)
            .where(
                ListItem.list_category_id == category_id,
                ListItem.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())

    async def counts_by_category(
        self, category_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """Live items per list, for the lists overview."""
        result = await self.session.execute(
            select(ListItem.list_category_id, func.count())
            .where(
                ListItem.list_category_id.in_(list(category_ids)),
                ListItem.deleted_at.is_(None),
            )
            .group_by(ListItem.list_category_id)
        )
        return {category_id: int(count) for category_id, count in result.all()}

    async def list_public(
        self, category_ids: Iterable[uuid.UUID], *, search: str | None = None
    ) -> list[ListItem]:
        """The active items of several lists, in order: one query for a whole
        tree. `search` matches the default-language title, slug, description
        and link."""
        conditions = [
            ListItem.list_category_id.in_(list(category_ids)),
            ListItem.deleted_at.is_(None),
            ListItem.status == ListStatus.ACTIVE.value,
        ]
        if search:
            pattern = f"%{search.strip()}%"
            conditions.append(
                or_(
                    *(
                        getattr(ListItem, column).ilike(pattern)
                        for column in LIST_ITEM_SEARCH_FIELDS
                    )
                )
            )

        result = await self.session.execute(
            select(ListItem).where(*conditions).order_by(*LIST_ORDER)
        )
        return list(result.scalars().all())

    # -- Answers --------------------------------------------------------

    async def set_values(
        self,
        item: ListItem,
        values: Sequence[ResolvedValue],
        *,
        keep: Iterable[uuid.UUID] = (),
    ) -> None:
        """Make a loaded item's answers exactly `values`, plus those to the
        fields in `keep`.

        `keep` holds the item's inactive fields: they are not on the form any
        more, so a submission never carries them, and their answers wait for
        the field to come back rather than being wiped by the next save.

        Answers still asked for are updated in place rather than deleted and
        inserted again, so an untouched answer keeps its id and `created_at`.
        The field objects are assigned, not bare ids, so rendering the
        response finds each answer's field loaded.
        """
        stored = {value.list_field_id: value for value in item.values}
        wanted = {field.id for field, _ in values} | set(keep)

        for field, value in values:
            current = stored.get(field.id)
            if current is None:
                item.values.append(ListItemValue(field=field, value=value))
            elif current.value != value:
                current.value = value

        # `delete-orphan` turns a removal from the collection into a DELETE.
        for field_id, current in stored.items():
            if field_id not in wanted:
                item.values.remove(current)

        await self.session.flush()

    async def reload(self, item: ListItem) -> ListItem:
        """Load `item` again, with its answers and their fields.

        Needed after a flush that deleted an answer: `refresh()` cascades its
        expiry to the answers and does not load their fields again, so
        rendering one would be lazy IO, `MissingGreenlet` under asyncio. A
        query with `populate_existing` runs the whole eager chain.
        """
        statement = (
            select(ListItem)
            .where(ListItem.id == item.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()
