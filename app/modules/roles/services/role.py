"""Business logic for roles.

A role's display name and description live in the `translations` table under
`labels.role.<slug>.*`, one row per language. Creating or editing a role
writes the request language's row; the role's own `name` and `description`
columns hold the default-language text and change only when the edit is made
in the default language (or when the role is created).
"""

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.catalog import catalog
from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.i18n import Message, get_current_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.roles.constants import (
    SYSTEM_ROLES,
    SystemRole,
    role_label_key,
    role_label_prefix,
)
from app.modules.roles.labels import role_label, role_name
from app.modules.roles.models.role import Role
from app.modules.roles.policy import ensure_level_below, ensure_outranks
from app.modules.roles.repositories.role import RoleRepository
from app.modules.roles.schemas.role import RoleCreate, RoleUpdate
from app.modules.translations.models.translation import Translation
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

#: Fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("name", "description")


class RoleService:
    """Coordinates role reads and writes.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = RoleRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.ROLES)
        self.labels = LabelWriter(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, role_id: uuid.UUID) -> Role:
        return await self.repository.get_or_raise(role_id)

    async def get_by_slug(self, slug: str) -> Role:
        role = await self.repository.get_by_slug(slug)
        if role is None:
            raise NotFoundException("role")
        return role

    async def list_roles(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        is_system: bool | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Role], int]:
        filters = []
        if is_system is not None:
            filters.append(Filter.eq("is_system", is_system))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=["name", "slug", "description"],
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def list_all(self) -> list[Role]:
        return await self.repository.list_all()

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: RoleCreate, *, actor: "User | None" = None) -> Role:
        """Create a role; a caller (`actor`) may only place it below their level."""
        if actor is not None:
            ensure_level_below(actor, payload.level)

        await self._ensure_name_free(payload.name)

        slug = (
            await requested_slug(
                payload.slug, self.repository.slug_exists, resource="role"
            )
            if payload.slug
            else await generate_unique_slug(payload.name, self.repository.slug_exists)
        )

        role = await self.repository.create(
            name=payload.name,
            slug=slug,
            description=payload.description,
            level=payload.level,
            is_system=False,
        )
        await self.labels.write(
            get_current_language(),
            {
                role_label_key(slug, "name"): payload.name,
                role_label_key(slug, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=role,
            description=Message("activity.roles.created", role=role_label(role)),
            new_values=snapshot(role),
        )
        await self.session.commit()
        self.labels.publish()

        logger.info("Created role %s", role.slug)
        return role

    async def update(
        self, role_id: uuid.UUID, payload: RoleUpdate, *, actor: "User | None" = None
    ) -> Role:
        """Update a role; a caller (`actor`) must outrank it, before and after."""
        role = await self.repository.get_or_raise(role_id)
        changes = payload.model_dump(exclude_unset=True)

        if actor is not None:
            ensure_outranks(actor, role)
            if "level" in changes:
                ensure_level_below(actor, changes["level"])

        if not changes:
            return role

        language = get_current_language()
        labels = {field: changes[field] for field in LABEL_FIELDS if field in changes}
        if changes.get("name") is None:
            changes.pop("name", None)
            labels.pop("name", None)

        # Uniqueness is kept on the stored, default-language names; a name in
        # another language is a translation and is not checked against them.
        if (
            language is DEFAULT_LANGUAGE
            and "name" in labels
            and labels["name"] != role.name
        ):
            await self._ensure_name_free(labels["name"], exclude_id=role.id)

        if role.is_system and "level" in changes and changes["level"] != role.level:
            # Authorization compares levels, so moving a built-in role could
            # silently grant a customer more power than an admin.
            raise ForbiddenException(
                Message("roles.system_level_locked", role=role_name(role))
            )

        old_slug = role.slug
        if changes.get("slug") is None:
            changes.pop("slug", None)
        elif slugify(changes["slug"]) == role.slug:
            changes.pop("slug")  # its own slug sent back unchanged
        else:
            if role.is_system:
                # The code checks roles by these slugs (`customer`,
                # `super-admin`, ...): renaming one would lock its holders
                # out of everything.
                raise ForbiddenException(
                    Message("roles.system_slug_locked", role=role_name(role))
                )
            changes["slug"] = await requested_slug(
                changes["slug"],
                self.repository.slug_exists,
                current=role.slug,
                resource="role",
            )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in LABEL_FIELDS:
                changes.pop(field, None)

        before = snapshot(role, fields=[*changes.keys(), *labels.keys()])
        before.update({field: _current_label(role, field) for field in labels})

        updated = await self.repository.update(role, **changes) if changes else role

        if "slug" in changes:
            await self._move_labels(old_slug, updated.slug)
        if labels:
            await self.labels.write(
                language,
                {
                    role_label_key(updated.slug, field): labels[field]
                    for field in labels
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
                    "activity.roles.updated",
                    fields=sorted(new_values),
                    role=role_label(updated),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        if "slug" in changes:
            catalog.invalidate()
        return updated

    async def delete(self, role_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete a role.

        System roles are refused: deleting Super Admin would lock every
        administrator out of the platform with no way back in. The role's
        labels stay, so a restored role reads as it did.
        """
        role = await self.repository.get_or_raise(role_id)

        if role.is_system:
            raise ForbiddenException(
                Message("roles.system_undeletable", role=role_name(role))
            )
        if actor is not None:
            ensure_outranks(actor, role)

        before = snapshot(role)
        name = role_label(role)
        await self.repository.soft_delete(role)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=role,
            description=Message("activity.roles.deleted", role=name),
            old_values=before,
        )
        await self.session.commit()

        logger.info("Deleted role %s", role.slug)

    async def restore(self, role_id: uuid.UUID, *, actor: "User | None" = None) -> Role:
        role = await self.repository.get_or_raise(role_id, include_deleted=True)
        if actor is not None:
            ensure_outranks(actor, role)
        restored = await self.repository.restore(role)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message("activity.roles.restored", role=role_label(restored)),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    # -- Seeding --------------------------------------------------------

    async def seed_system_roles(self) -> int:
        """Create any missing built-in roles.

        Idempotent, so it is safe to call on every boot. Existing roles are
        left alone rather than reset, since administrators may have renamed
        them. Their translated labels come with the locale files.
        """
        created = 0

        for definition in SYSTEM_ROLES:
            if await self.repository.get_by_slug(definition["slug"]) is not None:
                continue

            await self.repository.create(
                name=definition["name"],
                slug=definition["slug"],
                description=definition["description"],
                level=definition["level"],
                is_system=True,
            )
            created += 1

        if created:
            await self.activity.record(
                ActivityAction.CREATE,
                entity_type="Role",
                description=Message("activity.roles.seeded", count=created),
                new_values={"created": created},
                module=ActivityModule.SYSTEM,
            )
            await self.session.commit()
            logger.info("Seeded %d system roles", created)

        return created

    # -- Helpers --------------------------------------------------------

    async def _ensure_name_free(
        self, name: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """Refuse a name another role already uses, deleted roles included.

        A soft-deleted role still holds its name at the database level, but
        an administrator cannot see it in any listing - so that case says so
        rather than reporting a conflict with something invisible.
        """
        existing = await self.repository.get_by_name(name, include_deleted=True)
        if existing is None or existing.id == exclude_id:
            return
        if existing.deleted_at is not None:
            raise ConflictException(Message("roles.deleted_name_taken", name=name))
        raise ConflictException(Message("roles.name_taken", name=name))

    async def _move_labels(self, old_slug: str, new_slug: str) -> None:
        """Re-key a role's labels after its slug changes."""
        old_prefix, new_prefix = role_label_prefix(old_slug), role_label_prefix(
            new_slug
        )
        await self.session.execute(
            update(Translation)
            .where(Translation.key.startswith(old_prefix, autoescape=True))
            .values(
                key=func.concat(
                    new_prefix, func.substr(Translation.key, len(old_prefix) + 1)
                ),
                updated_at=func.now(),
            )
            .execution_options(synchronize_session=False)
        )


def _current_label(role: Role, field: str) -> Any:
    """What a label field reads as now, in the request language."""
    if field == "name":
        return role_name(role)
    return catalog.lookup(role_label_key(role.slug, field), get_current_language()) or (
        role.description
    )


__all__ = ["RoleService", "SystemRole"]
