"""Business logic for a list's fields.

A field is the schema of a list, so most of what is here defends the answers
already given to it, as in bwin's master CRUD. Moving a field to another list
or changing its type after items have answered it would leave stored values
describing a question nobody asked, and deleting it would leave them
describing nothing - so all three are refused while answers exist, and the
refusal says how many are in the way. Webify adds one more: an option of a
choice field cannot be taken away while an answer picked it.

A field's name lives in the `translations` table under
`labels.list_field.<id hex>.name`; its key, which the website reads answers
by, is not translated.
"""

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import BadRequestException, ConflictException
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.labels import category_label, category_name
from app.modules.categories.models.category import Category
from app.modules.lists.constants import (
    LIST_FIELD_SEARCH_FIELDS,
    MAX_LIST_FIELDS,
    ListStatus,
    list_field_label_key,
)
from app.modules.lists.labels import list_field_label, list_field_name
from app.modules.lists.models.list_field import ListField
from app.modules.lists.repositories.list_field import ListFieldRepository
from app.modules.lists.schemas.list_field import ListFieldCreate, ListFieldUpdate
from app.modules.lists.services.taxonomy import ListTaxonomy
from app.modules.translations.services.labels import LabelWriter
from app.shared.custom_fields import (
    CHOICE_TYPES,
    FieldType,
    clean_options,
    to_field_key,
)
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def field_key(raw: str) -> str:
    """The key for `raw` - a key sent, or the name - or a refusal."""
    key = to_field_key(raw)
    if not key:
        raise BadRequestException(Message("custom_fields.key_unusable", value=raw))
    return key


class ListFieldService:
    """Coordinates the fields of lists. Every write commits before returning."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = ListFieldRepository(session)
        self.taxonomy = ListTaxonomy(session)
        self.activity = ActivityLogService(session, ActivityModule.LISTS)
        self.labels = LabelWriter(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, field_id: uuid.UUID) -> ListField:
        return await self.repository.get_or_raise(field_id)

    async def list_fields(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        list_category_id: uuid.UUID | None = None,
        field_type: FieldType | None = None,
        status: ListStatus | None = None,
        required_only: bool = False,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[ListField], int]:
        if sort_by is None:
            # A form reads in the order it was arranged, and `sort_order`
            # counts upwards: the shared default of descending would hand it
            # back to front. Naming a column puts the caller in charge of the
            # direction as well.
            sort_order = SortOrder.ASC

        filters = []
        if list_category_id is not None:
            filters.append(Filter.eq("list_category_id", list_category_id))
        if field_type is not None:
            filters.append(Filter.eq("field_type", field_type.value))
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if required_only:
            filters.append(Filter.eq("field_requiredness", True))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=LIST_FIELD_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: ListFieldCreate, *, actor: "User | None" = None
    ) -> ListField:
        category = await self.taxonomy.resolve(payload.list_category_id)
        await self._guard_room(category)

        key = field_key(payload.field_key or payload.field_name)
        await self._guard_key(key, category)
        options = clean_options(payload.field_type, payload.field_name, payload.options)

        sort_order = payload.sort_order
        if sort_order is None:
            sort_order = await self.repository.next_sort_order(category.id)

        created = await self.repository.create(
            list_category_id=category.id,
            field_name=payload.field_name,
            field_key=key,
            field_type=payload.field_type.value,
            field_requiredness=payload.field_requiredness,
            options=options,
            status=payload.status.value,
            sort_order=sort_order,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        # Keyed by id, which the flush in `create` has just assigned.
        await self.labels.write(
            get_current_language(),
            {list_field_label_key(created.id): payload.field_name},
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.lists.field_created",
                field=list_field_label(created),
                list=category_label(category),
            ),
            new_values=snapshot(created),
        )
        await self.session.commit()
        self.labels.publish()

        # Loads `list_category` inside an await rather than at rendering time.
        await self.session.refresh(created)
        logger.info("Created list field %s on %s", created.field_key, category.slug)
        return created

    async def update(
        self,
        field_id: uuid.UUID,
        payload: ListFieldUpdate,
        *,
        actor: "User | None" = None,
    ) -> ListField:
        field = await self.repository.get_or_raise(field_id)
        changes = payload.model_dump(exclude_unset=True)

        # None of these can be emptied; an explicit null leaves them alone.
        for name in (
            "list_category_id",
            "field_name",
            "field_key",
            "field_type",
            "field_requiredness",
            "options",
            "status",
            "sort_order",
        ):
            if name in changes and changes[name] is None:
                changes.pop(name)
        if not changes:
            return field

        language = get_current_language()
        label = changes.get("field_name")

        category = field.list_category
        if changes.get("list_category_id", field.list_category_id) != (
            field.list_category_id
        ):
            category = await self.taxonomy.resolve(changes["list_category_id"])
            if answers := await self.repository.count_answers(field.id):
                raise ConflictException(
                    Message(
                        "lists.field_answered_move",
                        field=list_field_name(field),
                        count=answers,
                    )
                )
            await self._guard_room(category)
            if "sort_order" not in changes:
                changes["sort_order"] = await self.repository.next_sort_order(
                    category.id
                )
        else:
            changes.pop("list_category_id", None)
        moving = "list_category_id" in changes

        field_type = FieldType(changes.get("field_type", field.field_type))
        retyped = field_type.value != field.field_type
        if retyped and (answers := await self.repository.count_answers(field.id)):
            raise ConflictException(
                Message(
                    "lists.field_answered_type",
                    field=list_field_name(field),
                    count=answers,
                )
            )
        if "field_type" in changes:
            changes["field_type"] = field_type.value

        if "field_key" in changes or moving:
            key = field_key(changes.get("field_key", field.field_key))
            if key != field.field_key or moving:
                await self._guard_key(key, category, exclude=field)
            changes["field_key"] = key

        if "options" in changes or "field_type" in changes:
            name = changes.get("field_name", field.field_name)
            options = clean_options(
                field_type, name, changes.get("options", field.options or [])
            )
            if field.is_choice and field_type in CHOICE_TYPES:
                await self._guard_options(field, options or [])
            changes["options"] = options

        if "status" in changes:
            changes["status"] = changes["status"].value

        # The column holds the default language; another language's name goes
        # to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            changes.pop("field_name", None)

        before = snapshot(field, fields=changes.keys())
        if label is not None:
            before["field_name"] = self._current_name(field)

        updated = await self.repository.update(
            field, **changes, updated_by=_actor_id(actor)
        )
        if label is not None:
            await self.labels.write(language, {list_field_label_key(updated.id): label})

        after = snapshot(updated, fields=changes.keys())
        if label is not None:
            after["field_name"] = label
        old_values, new_values = diff(before, after)

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.lists.field_updated",
                    field=list_field_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def reorder(
        self,
        field_id: uuid.UUID,
        ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> list[ListField]:
        """Put a list's fields, this one included, in the order of `ids`.

        Returns the fields in their new order.
        """
        field = await self.repository.get_or_raise(field_id)
        siblings = await self.repository.siblings_of(field)
        by_id = {sibling.id: sibling for sibling in siblings}

        if len(ids) != len(by_id) or set(ids) != set(by_id):
            raise BadRequestException(Message("lists.field_reorder_mismatch"))

        previous = [sibling.id for sibling in siblings]
        ordered = [by_id[sibling_id] for sibling_id in ids]
        changed = [
            sibling
            for position, sibling in enumerate(ordered)
            if sibling.sort_order != position
        ]
        if not changed:
            return ordered

        for position, sibling in enumerate(ordered):
            if sibling.sort_order != position:
                sibling.sort_order = position
                sibling.updated_by = _actor_id(actor)
        await self.session.flush()

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=field,
            description=Message(
                "activity.lists.fields_reordered", field=list_field_label(field)
            ),
            old_values={"field_order": [str(item) for item in previous]},
            new_values={"field_order": [str(item) for item in ids]},
        )
        await self.session.commit()

        # The flush expired each changed row's `updated_at`.
        for sibling in changed:
            await self.session.refresh(sibling)
        return ordered

    async def delete(self, field_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete a field, refusing while any item has answered it.

        An answer points at its field with a `RESTRICT` foreign key, so the
        database would refuse a purge anyway; refusing here tells the caller
        how many answers are in the way. Setting the field inactive is how to
        stop asking it. Its name's labels stay, for a restore.

        Moving a field to another list and changing its type are refused the
        same way, in `update`: the stored answers could survive neither.
        """
        field = await self.repository.get_or_raise(field_id)
        if answers := await self.repository.count_answers(field.id):
            raise ConflictException(
                Message(
                    "lists.field_answered_delete",
                    field=list_field_name(field),
                    count=answers,
                )
            )

        before = snapshot(field)
        field.updated_by = _actor_id(actor)
        await self.repository.soft_delete(field)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=field,
            description=Message(
                "activity.lists.field_deleted", field=list_field_label(field)
            ),
            old_values=before,
        )
        await self.session.commit()
        logger.info("Deleted list field %s", field.id)

    async def restore(
        self, field_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ListField:
        """Undo a delete, once its list is back and its key still free."""
        field = await self.repository.get_or_raise(field_id, include_deleted=True)
        category = await self.taxonomy.ensure_restorable(field.list_category_id)
        await self._guard_key(field.field_key, category, exclude=field)
        await self._guard_room(category)

        field.updated_by = _actor_id(actor)
        restored = await self.repository.restore(field)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.lists.field_restored", field=list_field_label(restored)
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    # -- Invariants -----------------------------------------------------

    async def _guard_room(self, category: Category) -> None:
        if await self.repository.count_in_category(category.id) >= MAX_LIST_FIELDS:
            raise BadRequestException(
                Message(
                    "lists.too_many_fields",
                    list=category_name(category),
                    max=MAX_LIST_FIELDS,
                )
            )

    async def _guard_key(
        self, key: str, category: Category, *, exclude: ListField | None = None
    ) -> None:
        if await self.repository.key_taken(
            key, category.id, exclude_id=exclude.id if exclude is not None else None
        ):
            raise ConflictException(
                Message("lists.field_key_taken", key=key, list=category_name(category))
            )

    async def _guard_options(self, field: ListField, options: list[str]) -> None:
        """Refuse to take away an option an answer picked."""
        for option in field.options or []:
            if option in options:
                continue
            picked = await self.repository.count_answers_with(field, option)
            if picked:
                raise ConflictException(
                    Message(
                        "lists.option_in_use",
                        field=list_field_name(field),
                        option=option,
                        count=picked,
                    )
                )

    @staticmethod
    def _current_name(field: ListField) -> Any:
        """What the field's name reads as now, in the request language."""
        return lookup_or(list_field_label_key(field.id), field.field_name)
