"""Data access for list fields."""

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import JSONB

from app.modules.lists.constants import ListStatus
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item_value import ListItemValue
from app.shared.custom_fields.constants import FieldType
from app.shared.repositories.base import BaseRepository

#: The order a form shows its fields in. The name and id only break ties, so
#: the same rows always come back the same way.
FORM_ORDER = (ListField.sort_order, ListField.field_name, ListField.id)


class ListFieldRepository(BaseRepository[ListField]):
    model = ListField
    default_sort_by = "sort_order"

    async def list_for_category(
        self, category_id: uuid.UUID, *, active_only: bool = False
    ) -> list[ListField]:
        """Every live field of one list, in form order."""
        return await self.list_for_categories([category_id], active_only=active_only)

    async def list_for_categories(
        self, category_ids: Iterable[uuid.UUID], *, active_only: bool = False
    ) -> list[ListField]:
        """Every live field of several lists, in form order: one query for a
        whole tree of lists."""
        conditions = [
            ListField.list_category_id.in_(list(category_ids)),
            ListField.deleted_at.is_(None),
        ]
        if active_only:
            conditions.append(ListField.status == ListStatus.ACTIVE.value)

        result = await self.session.execute(
            select(ListField).where(*conditions).order_by(*FORM_ORDER)
        )
        return list(result.scalars().all())

    async def siblings_of(self, field: ListField) -> list[ListField]:
        """The field and the other live fields of its list, locked for a
        reorder."""
        result = await self.session.execute(
            select(ListField)
            .where(
                ListField.list_category_id == field.list_category_id,
                ListField.deleted_at.is_(None),
            )
            .order_by(*FORM_ORDER)
            .with_for_update()
        )
        return list(result.scalars().all())

    async def key_taken(
        self,
        field_key: str,
        category_id: uuid.UUID,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> bool:
        """Whether a live field of the list has the key: the unique index's
        rule."""
        conditions = [
            ListField.field_key == field_key,
            ListField.list_category_id == category_id,
            ListField.deleted_at.is_(None),
        ]
        if exclude_id is not None:
            conditions.append(ListField.id != exclude_id)

        result = await self.session.execute(
            select(select(ListField.id).where(*conditions).exists())
        )
        return bool(result.scalar_one())

    async def count_in_category(self, category_id: uuid.UUID) -> int:
        """Live fields of a list: part of what keeps its category in use."""
        result = await self.session.execute(
            select(func.count())
            .select_from(ListField)
            .where(
                ListField.list_category_id == category_id,
                ListField.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())

    async def counts_by_category(
        self, category_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, int]:
        """Live fields per list, for the lists overview."""
        result = await self.session.execute(
            select(ListField.list_category_id, func.count())
            .where(
                ListField.list_category_id.in_(list(category_ids)),
                ListField.deleted_at.is_(None),
            )
            .group_by(ListField.list_category_id)
        )
        return {category_id: int(count) for category_id, count in result.all()}

    async def next_sort_order(self, category_id: uuid.UUID) -> int:
        """One past the last field's position: where a new field goes."""
        result = await self.session.execute(
            select(func.max(ListField.sort_order)).where(
                ListField.list_category_id == category_id,
                ListField.deleted_at.is_(None),
            )
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def count_answers(self, field_id: uuid.UUID) -> int:
        """How many stored answers belong to a field.

        Answers of deleted items count too: they are still rows, the foreign
        key is `RESTRICT`, and an item that is restored must find its field
        still there.
        """
        result = await self.session.execute(
            select(func.count())
            .select_from(ListItemValue)
            .where(ListItemValue.list_field_id == field_id)
        )
        return int(result.scalar_one())

    async def count_answers_with(self, field: ListField, option: str) -> int:
        """How many answers of a choice field picked `option`.

        A checkbox answer is a JSON array of the ticked options; the others
        hold the option itself.
        """
        if field.field_type == FieldType.CHECKBOX.value:
            picked = ListItemValue.value.cast(JSONB).contains([option])
        else:
            picked = ListItemValue.value == option

        result = await self.session.execute(
            select(func.count())
            .select_from(ListItemValue)
            .where(ListItemValue.list_field_id == field.id, picked)
        )
        return int(result.scalar_one())
