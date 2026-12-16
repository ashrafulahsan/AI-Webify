"""Business logic for category types.

A type's display name and description live in the `translations` table under
`labels.category_type.<slug>.*`, one row per language. Creating or editing a
type writes the request language's row; the row's own `name` and
`description` columns hold the default-language text and change only when
the edit is made in the default language, or when the type is created.
"""

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import ConflictException, NotFoundException
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.constants import (
    CATEGORY_SEARCH_FIELDS,
    CATEGORY_SLUG_MAX_LENGTH,
    LABEL_FIELDS,
    CategoryStatus,
    category_type_label_key,
    category_type_label_prefix,
)
from app.modules.categories.labels import category_type_label, category_type_name
from app.modules.categories.models.category_type import CategoryType
from app.modules.categories.repositories.category_type import CategoryTypeRepository
from app.modules.categories.schemas.category_type import (
    CategoryTypeCreate,
    CategoryTypeUpdate,
)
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


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


class CategoryTypeService:
    """Coordinates taxonomy reads and writes.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = CategoryTypeRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.CATEGORIES)
        self.labels = LabelWriter(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, type_id: uuid.UUID) -> CategoryType:
        return await self.repository.get_or_raise(type_id)

    async def get_by_slug(self, slug: str) -> CategoryType:
        found = await self.repository.get_by_slug(slug)
        if found is None:
            raise NotFoundException("category_type")
        return found

    async def get_public_by_slug(self, slug: str) -> CategoryType:
        """An active type, for the website; an inactive one reads as missing."""
        found = await self.repository.get_by_slug(slug)
        if found is None or not found.is_active:
            raise NotFoundException("category_type")
        return found

    async def list_types(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        status: CategoryStatus | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[CategoryType], int]:
        filters = []
        if status is not None:
            filters.append(Filter.eq("status", status.value))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=CATEGORY_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: CategoryTypeCreate, *, actor: "User | None" = None
    ) -> CategoryType:
        await self._ensure_name_free(payload.name)

        slug = (
            await requested_slug(
                payload.slug,
                self.repository.slug_exists,
                resource="category_type",
                max_length=CATEGORY_SLUG_MAX_LENGTH,
            )
            if payload.slug
            else await generate_unique_slug(
                payload.name,
                self.repository.slug_exists,
                max_length=CATEGORY_SLUG_MAX_LENGTH,
            )
        )

        created = await self.repository.create(
            name=payload.name,
            slug=slug,
            description=payload.description,
            status=payload.status.value,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        await self.labels.write(
            get_current_language(),
            {
                category_type_label_key(slug, "name"): payload.name,
                category_type_label_key(slug, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.category_types.created", type=category_type_label(created)
            ),
            new_values=snapshot(created),
        )
        await self.session.commit()
        self.labels.publish()

        logger.info("Created category type %s", created.slug)
        return created

    async def update(
        self,
        type_id: uuid.UUID,
        payload: CategoryTypeUpdate,
        *,
        actor: "User | None" = None,
    ) -> CategoryType:
        category_type = await self.repository.get_or_raise(type_id)
        changes = payload.model_dump(exclude_unset=True)

        for field in ("name", "status", "slug"):
            if field in changes and changes[field] is None:
                changes.pop(field)  # none of them can be emptied
        if not changes:
            return category_type

        language = get_current_language()
        labels = {field: changes[field] for field in LABEL_FIELDS if field in changes}

        # Uniqueness is kept on the stored, default-language names; a name in
        # another language is a translation and is not checked against them.
        if (
            language is DEFAULT_LANGUAGE
            and "name" in labels
            and labels["name"] != category_type.name
        ):
            await self._ensure_name_free(labels["name"], exclude_id=category_type.id)

        if "status" in changes:
            changes["status"] = changes["status"].value

        old_slug = category_type.slug
        if "slug" in changes:
            if slugify(changes["slug"]) == old_slug:
                changes.pop("slug")  # its own slug sent back unchanged
            else:
                changes["slug"] = await requested_slug(
                    changes["slug"],
                    self.repository.slug_exists,
                    current=old_slug,
                    resource="category_type",
                    max_length=CATEGORY_SLUG_MAX_LENGTH,
                )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in LABEL_FIELDS:
                changes.pop(field, None)

        before = snapshot(category_type, fields=changes.keys())
        before.update(
            {field: self._current_label(category_type, field) for field in labels}
        )

        updated = await self.repository.update(
            category_type, **changes, updated_by=_actor_id(actor)
        )

        if "slug" in changes:
            await self.labels.move_prefix(
                category_type_label_prefix(old_slug),
                category_type_label_prefix(updated.slug),
            )
        if labels:
            await self.labels.write(
                language,
                {
                    category_type_label_key(updated.slug, field): value
                    for field, value in labels.items()
                },
            )

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.category_types.updated",
                    type=category_type_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def delete(self, type_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete a taxonomy, refusing while it still holds categories.

        Deleting it regardless would orphan a whole tree. Its labels stay, so
        a restored type reads as it did.
        """
        category_type = await self.repository.get_or_raise(type_id)

        in_use = await self.repository.count_categories(category_type.id)
        if in_use:
            raise ConflictException(
                Message(
                    "category_types.still_in_use",
                    type=category_type_name(category_type),
                    count=in_use,
                )
            )

        before = snapshot(category_type)
        category_type.updated_by = _actor_id(actor)
        await self.repository.soft_delete(category_type)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=category_type,
            description=Message(
                "activity.category_types.deleted",
                type=category_type_label(category_type),
            ),
            old_values=before,
        )
        await self.session.commit()

        logger.info("Deleted category type %s", category_type.slug)

    async def restore(
        self, type_id: uuid.UUID, *, actor: "User | None" = None
    ) -> CategoryType:
        category_type = await self.repository.get_or_raise(
            type_id, include_deleted=True
        )
        category_type.updated_by = _actor_id(actor)
        restored = await self.repository.restore(category_type)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.category_types.restored", type=category_type_label(restored)
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    # -- Helpers --------------------------------------------------------

    async def _ensure_name_free(
        self, name: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """Refuse a name another type already uses, deleted types included.

        A soft-deleted type still holds its name at the database level, but
        no listing shows it - so that case says so, rather than reporting a
        conflict with something invisible.
        """
        existing = await self.repository.get_by_name(name, include_deleted=True)
        if existing is None or existing.id == exclude_id:
            return
        if existing.deleted_at is not None:
            raise ConflictException(
                Message("category_types.deleted_name_taken", name=name)
            )
        raise ConflictException(Message("category_types.name_taken", name=name))

    @staticmethod
    def _current_label(category_type: CategoryType, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(
            category_type_label_key(category_type.slug, field),
            getattr(category_type, field),
        )
