"""Business logic for list items.

An item answers the fields of its own list, checked on every write by
`resolve_values` - the rule bwin's master CRUD is built around. Sending
`values` replaces the whole set of answers, which is what a form submission
means; the answers to fields that have since been set inactive are kept,
since the form no longer shows them and saving it should not wipe them.

An item's title and description live in the `translations` table under
`labels.list_item.<slug>.*`. Its picture is a file of the media library,
chosen there or uploaded into it from here; the library decides when a file
goes.
"""

import logging
import uuid
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import BadRequestException, NotFoundException
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.labels import category_label, category_name
from app.modules.lists.constants import (
    ITEM_LABEL_FIELDS,
    LIST_ITEM_SEARCH_FIELDS,
    LIST_ITEM_SLUG_MAX_LENGTH,
    ListStatus,
    list_item_label_key,
    list_item_label_prefix,
)
from app.modules.lists.labels import list_item_label
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.models.list_item_value import ListItemValue
from app.modules.lists.repositories.list_field import ListFieldRepository
from app.modules.lists.repositories.list_item import (
    ListItemRepository,
    ResolvedValue,
)
from app.modules.lists.schemas.list_item import ListItemCreate, ListItemUpdate
from app.modules.lists.services.taxonomy import ListTaxonomy
from app.modules.lists.services.values import describe_answers, resolve_values
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.slug import generate_unique_slug, requested_slug, slugify

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: What an item's picture may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def _stored_answers(item: ListItem) -> dict[str, str | None]:
    return {value.field.field_key: value.value for value in item.values}


class ListItemService:
    """Coordinates list items and their answers.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = ListItemRepository(session)
        self.fields = ListFieldRepository(session)
        self.taxonomy = ListTaxonomy(session)
        self.activity = ActivityLogService(session, ActivityModule.LISTS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, item_id: uuid.UUID) -> ListItem:
        return await self.repository.get_or_raise(item_id)

    async def get_by_slug(self, slug: str) -> ListItem:
        item = await self.repository.get_by_slug(slug)
        if item is None:
            raise NotFoundException("list_item")
        return item

    async def list_items(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        list_category_id: uuid.UUID | None = None,
        status: ListStatus | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[ListItem], int]:
        if sort_by is None:
            # A list reads in the order it was arranged, and `sort_order`
            # counts upwards; naming a column puts the caller in charge of
            # the direction as well.
            sort_order = SortOrder.ASC

        filters = []
        if list_category_id is not None:
            filters.append(Filter.eq("list_category_id", list_category_id))
        if status is not None:
            filters.append(Filter.eq("status", status.value))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=LIST_ITEM_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: ListItemCreate, *, actor: "User | None" = None
    ) -> ListItem:
        category = await self.taxonomy.resolve(payload.list_category_id)
        fields = await self.fields.list_for_category(category.id)
        answers = resolve_values(
            fields, payload.values, list_name=category_name(category)
        )

        if payload.image_media_id is not None:
            await self.picker.pick_one(
                payload.image_media_id, actor=actor, accept=IMAGE_TYPES
            )

        slug = (
            await requested_slug(
                payload.slug,
                self.repository.slug_exists,
                resource="list_item",
                max_length=LIST_ITEM_SLUG_MAX_LENGTH,
            )
            if payload.slug
            else await generate_unique_slug(
                payload.title,
                self.repository.slug_exists,
                max_length=LIST_ITEM_SLUG_MAX_LENGTH,
            )
        )
        sort_order = payload.sort_order
        if sort_order is None:
            sort_order = await self.repository.next_sort_order(category.id)

        created = await self.repository.create(
            title=payload.title,
            slug=slug,
            description=payload.description,
            link=payload.link,
            video_link=payload.video_link,
            image_media_id=payload.image_media_id,
            list_category_id=category.id,
            sort_order=sort_order,
            status=payload.status.value,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
            # Built here rather than added after the insert: a flushed row's
            # collection is unloaded, and reading it would be lazy IO.
            values=[
                ListItemValue(field=field, value=value) for field, value in answers
            ],
        )
        await self.labels.write(
            get_current_language(),
            {
                list_item_label_key(slug, "title"): payload.title,
                list_item_label_key(slug, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.lists.item_created",
                item=list_item_label(created),
                list=category_label(category),
            ),
            new_values=snapshot(created) | {"values": describe_answers(answers)},
        )
        await self.session.commit()
        self.labels.publish()

        logger.info("Created list item %s in %s", created.slug, category.slug)
        return await self.repository.reload(created)

    async def update(
        self,
        item_id: uuid.UUID,
        payload: ListItemUpdate,
        *,
        actor: "User | None" = None,
    ) -> ListItem:
        item = await self.repository.get_or_raise(item_id)
        changes = payload.model_dump(exclude_unset=True, exclude={"values"})
        values_sent = payload.values is not None

        # None of these can be emptied; an explicit null leaves them alone.
        for name in ("title", "slug", "list_category_id", "sort_order", "status"):
            if name in changes and changes[name] is None:
                changes.pop(name)
        if changes.get("list_category_id") == item.list_category_id:
            changes.pop("list_category_id")
        if not changes and not values_sent:
            return item

        language = get_current_language()
        labels = {
            field: changes[field] for field in ITEM_LABEL_FIELDS if field in changes
        }
        answers_before = _stored_answers(item)
        answers = await self._answers_for(item, payload, changes)

        image_id = changes.get("image_media_id")
        if image_id is not None and image_id != item.image_media_id:
            await self.picker.pick_one(image_id, actor=actor, accept=IMAGE_TYPES)

        if "status" in changes:
            changes["status"] = changes["status"].value

        old_slug = item.slug
        if "slug" in changes:
            if slugify(changes["slug"]) == old_slug:
                changes.pop("slug")  # its own slug sent back unchanged
            else:
                changes["slug"] = await requested_slug(
                    changes["slug"],
                    self.repository.slug_exists,
                    current=old_slug,
                    resource="list_item",
                    max_length=LIST_ITEM_SLUG_MAX_LENGTH,
                )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in ITEM_LABEL_FIELDS:
                changes.pop(field, None)

        before = snapshot(item, fields=changes.keys())
        before.update({field: self._current_label(item, field) for field in labels})

        answers_after = answers_before
        if answers is not None:
            resolved, keep = answers
            await self.repository.set_values(item, resolved, keep=keep)
            # Read before `update` refreshes the item and expires its answers.
            answers_after = _stored_answers(item)
        updated = await self.repository.update(
            item, **changes, updated_by=_actor_id(actor)
        )

        if "slug" in changes:
            await self.labels.move_prefix(
                list_item_label_prefix(old_slug), list_item_label_prefix(updated.slug)
            )
        if labels:
            await self.labels.write(
                language,
                {
                    list_item_label_key(updated.slug, field): value
                    for field, value in labels.items()
                },
            )

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)
        if answers_after != answers_before:
            old_values["values"] = answers_before
            new_values["values"] = answers_after

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.lists.item_updated",
                    item=list_item_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return await self.repository.reload(updated)

    async def reorder(
        self,
        item_id: uuid.UUID,
        ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> list[ListItem]:
        """Put a list's items, this one included, in the order of `ids`.

        Returns the items in their new order.
        """
        item = await self.repository.get_or_raise(item_id)
        siblings = await self.repository.siblings_of(item)
        by_id = {sibling.id: sibling for sibling in siblings}

        if len(ids) != len(by_id) or set(ids) != set(by_id):
            raise BadRequestException(Message("lists.reorder_mismatch"))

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
            entity=item,
            description=Message(
                "activity.lists.items_reordered", item=list_item_label(item)
            ),
            old_values={"item_order": [str(entry) for entry in previous]},
            new_values={"item_order": [str(entry) for entry in ids]},
        )
        await self.session.commit()

        # The flush expired each changed row's `updated_at`.
        for sibling in changed:
            await self.session.refresh(sibling)
        return ordered

    async def set_image(
        self,
        item_id: uuid.UUID,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> ListItem:
        """Upload a picture into the media library and make it the item's.

        The file and the item are saved together: if either fails, neither
        changes, and the stored file is removed again. The picture it
        replaces stays in the library.
        """
        item = await self.repository.get_or_raise(item_id)
        previous = item.image_media_id
        media = MediaService(self.session, storage)

        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            updated = await self.repository.update(
                item, image_media_id=image.id, updated_by=_actor_id(actor)
            )
            await self._record_image(updated, previous)
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return updated

    async def choose_image(
        self,
        item_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> ListItem:
        """Make an image already in the library the item's picture.

        Choosing the one it already has changes nothing.
        """
        item = await self.repository.get_or_raise(item_id)
        if item.image_media_id == media_id:
            return item

        image = await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
        previous = item.image_media_id
        updated = await self.repository.update(
            item, image_media_id=image.id, updated_by=_actor_id(actor)
        )

        await self._record_image(updated, previous)
        await self.session.commit()
        return updated

    async def clear_image(
        self, item_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ListItem:
        """Take an item's picture away; the file stays in the library."""
        item = await self.repository.get_or_raise(item_id)
        if item.image_media_id is None:
            return item

        previous = item.image_media_id
        updated = await self.repository.update(
            item, image_media_id=None, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.lists.item_image_removed", item=list_item_label(updated)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": None},
        )
        await self.session.commit()
        return updated

    async def delete(self, item_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete an item, keeping its answers, labels and picture.

        The answers are what a restore brings back, and they are why a field
        an item answered cannot be deleted even after the item is gone.
        """
        item = await self.repository.get_or_raise(item_id)

        before = snapshot(item)
        item.updated_by = _actor_id(actor)
        await self.repository.soft_delete(item)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=item,
            description=Message(
                "activity.lists.item_deleted", item=list_item_label(item)
            ),
            old_values=before,
        )
        await self.session.commit()
        logger.info("Deleted list item %s", item.slug)

    async def restore(
        self, item_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ListItem:
        """Undo a delete, once the list it belongs to is back."""
        item = await self.repository.get_or_raise(item_id, include_deleted=True)
        await self.taxonomy.ensure_restorable(item.list_category_id)

        # While the item was deleted nothing kept its picture in use, so the
        # file may have gone to the trash; a live item must not show it.
        image = item.image_media
        if image is not None and image.deleted_at is not None:
            item.image_media_id = None

        item.updated_by = _actor_id(actor)
        restored = await self.repository.restore(item)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.lists.item_restored", item=list_item_label(restored)
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return await self.repository.reload(restored)

    # -- Invariants -----------------------------------------------------

    async def _answers_for(
        self, item: ListItem, payload: ListItemUpdate, changes: dict[str, Any]
    ) -> tuple[list[ResolvedValue], list[uuid.UUID]] | None:
        """What an update does to the item's answers, or `None` for nothing.

        Returns the checked answers and the fields whose answers are kept
        untouched. Moving to another list replaces every
        answer, so it needs the new list's answers whenever the item holds
        any: nothing can guess their counterparts. Staying put, a submission
        replaces the answers to active fields and keeps the rest.
        """
        if "list_category_id" in changes:
            category = await self.taxonomy.resolve(changes["list_category_id"])
            if payload.values is None and item.values:
                raise BadRequestException(
                    Message("lists.move_needs_values", list=category_name(category))
                )
            fields = await self.fields.list_for_category(category.id)
            resolved = resolve_values(
                fields, payload.values or [], list_name=category_name(category)
            )
            if "sort_order" not in changes:
                changes["sort_order"] = await self.repository.next_sort_order(
                    category.id
                )
            return resolved, []

        if payload.values is None:
            return None

        fields = await self.fields.list_for_category(item.list_category_id)
        resolved = resolve_values(
            fields, payload.values, list_name=category_name(item.list_category)
        )
        keep = [field.id for field in fields if not field.is_active]
        return resolved, keep

    async def _record_image(self, item: ListItem, previous: uuid.UUID | None) -> None:
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=item,
            description=Message(
                "activity.lists.item_image_set", item=list_item_label(item)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": _str(item.image_media_id)},
        )

    @staticmethod
    def _current_label(item: ListItem, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(list_item_label_key(item.slug, field), getattr(item, field))
