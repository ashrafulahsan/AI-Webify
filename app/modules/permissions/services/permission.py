"""Business logic for permissions and role grants."""

import logging
import uuid
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
)
from app.core.i18n import Message, Text, get_current_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.permissions.constants import (
    ALL_PERMISSIONS,
    DATA_SCOPE_RANK,
    DEFAULT_GRANT_SCOPES,
    DEFAULT_ROLE_PERMISSIONS,
    SYSTEM_PERMISSIONS,
    DataScope,
    all_permission_codes,
    build_code,
    build_label,
    permission_label_key,
    split_code,
)
from app.modules.permissions.models.permission import Permission
from app.modules.permissions.repositories.permission import PermissionRepository
from app.modules.permissions.schemas.permission import (
    PermissionCreate,
    PermissionUpdate,
)
from app.modules.roles.constants import SystemRole
from app.modules.roles.labels import role_label
from app.modules.roles.models.role import Role
from app.modules.roles.policy import ensure_can_grant, ensure_outranks
from app.modules.roles.repositories.role import RoleRepository
from app.modules.translations.services.labels import LabelWriter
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


class PermissionService:
    """Coordinates permission definitions and the grants that use them."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = PermissionRepository(session)
        self.roles = RoleRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.PERMISSIONS)
        self.labels = LabelWriter(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, permission_id: uuid.UUID) -> Permission:
        return await self.repository.get_or_raise(permission_id)

    async def list_permissions(
        self,
        pagination: SupportsPagination,
        *,
        resource: str | None = None,
        action: str | None = None,
        search: str | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[Permission], int]:
        filters = []
        if resource:
            filters.append(Filter.eq("resource", resource))
        if action:
            filters.append(Filter.eq("action", action))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=["code", "name", "description"],
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def grouped_by_resource(self) -> dict[str, list[Permission]]:
        """Every permission, grouped for a resource-by-action grid.

        Ascending explicitly: the repository defaults to descending, which
        would render the grid backwards.
        """
        grouped: dict[str, list[Permission]] = {}

        permissions = await self.repository.list(
            sort_by="code", sort_order=SortOrder.ASC
        )
        for permission in permissions:
            grouped.setdefault(permission.resource, []).append(permission)

        return grouped

    async def list_resources(self) -> list[str]:
        return await self.repository.resources()

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: PermissionCreate) -> Permission:
        if await self.repository.code_exists(payload.code):
            raise ConflictException(
                Message("permissions.already_exists", code=payload.code)
            )

        resource, action = split_code(payload.code)

        permission = await self.repository.create(
            code=payload.code,
            resource=resource,
            action=action,
            name=payload.name or build_label(resource, action, DEFAULT_LANGUAGE),
            description=payload.description,
            is_system=False,
        )
        await self.labels.write(
            get_current_language(),
            {
                permission_label_key(payload.code, "name"): payload.name,
                permission_label_key(payload.code, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=permission,
            description=Message("activity.permissions.created", code=permission.code),
            new_values=snapshot(permission),
        )
        # Super Admin holds every permission. Without this a new one would be
        # held by no one until the next start, and no one may grant what they
        # do not hold.
        await self._grant_to_super_admin([permission])
        await self.session.commit()
        self.labels.publish()
        return permission

    async def update(
        self, permission_id: uuid.UUID, payload: PermissionUpdate
    ) -> Permission:
        permission = await self.repository.get_or_raise(permission_id)
        changes = payload.model_dump(exclude_unset=True)

        if not changes:
            return permission

        # Every field is a label: written as the request language's wording,
        # and onto the row itself only when that is the default language.
        language = get_current_language()
        labels = {
            permission_label_key(permission.code, field): value
            for field, value in changes.items()
        }
        before = snapshot(permission, fields=changes.keys())

        updated = (
            await self.repository.update(permission, **changes)
            if language is DEFAULT_LANGUAGE
            else permission
        )
        await self.labels.write(language, labels)

        old_values, new_values = diff(before, changes)
        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message("activity.permissions.updated", code=updated.code),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def delete(self, permission_id: uuid.UUID) -> None:
        """Delete a permission definition.

        System permissions are refused, and so is any permission still granted
        to a role - removing it would silently strip access rather than making
        the administrator revoke it deliberately. Super Admin's grant is not
        counted: it holds every permission automatically, no one can revoke
        from it, and the grant goes with the permission.
        """
        permission = await self.repository.get_or_raise(permission_id)

        if permission.is_system:
            raise ForbiddenException(
                Message("permissions.system_undeletable", code=permission.code)
            )

        super_admin = await self.roles.get_by_slug(SystemRole.SUPER_ADMIN)
        holders = await self.repository.count_roles_holding(
            permission.id, excluding=super_admin.id if super_admin else None
        )
        if holders:
            raise ConflictException(
                Message(
                    "permissions.still_granted", code=permission.code, count=holders
                )
            )

        before = snapshot(permission)
        code = permission.code
        await self.repository.delete(permission)
        await self.labels.remove_prefix(permission_label_key(code, ""))

        await self.activity.record(
            ActivityAction.DELETE,
            entity_type="Permission",
            entity_id=code,
            description=Message("activity.permissions.deleted", code=code),
            old_values=before,
        )
        await self.session.commit()
        self.labels.publish()

    # -- Role grants ----------------------------------------------------

    async def permissions_for_role(self, role_id: uuid.UUID) -> list[Permission]:
        await self.roles.get_or_raise(role_id)
        return await self.repository.permissions_for_role(role_id)

    async def role_has_permission(self, role_id: uuid.UUID, code: str) -> bool:
        await self.roles.get_or_raise(role_id)
        return await self.repository.role_has_permission(role_id, code)

    async def scopes_for_role(self, role_id: uuid.UUID) -> dict[str, DataScope]:
        """Each permission the role holds, and the scope it holds it at."""
        await self.roles.get_or_raise(role_id)
        return await self.repository.scopes_for_role(role_id)

    async def role_scope_for(self, role_id: uuid.UUID, code: str) -> DataScope | None:
        """The scope at which the role holds `code`; `None` if it does not."""
        await self.roles.get_or_raise(role_id)
        return await self.repository.scope_for_role(role_id, code)

    async def grant(
        self,
        role_id: uuid.UUID,
        codes: list[str],
        scopes: Mapping[str, DataScope] | None = None,
        *,
        actor: "User | None" = None,
    ) -> list[Permission]:
        """Add permissions to a role, leaving existing grants in place.

        `scopes` sets the scope of the codes it names - and changes it, for a
        code the role already holds. Any other code is granted at its default
        scope (the widest it allows) when new and keeps its scope when held.

        A caller (`actor`) must outrank the role, and may only add or widen a
        grant they hold at least as widely themselves - see `roles.policy`.
        """
        role = await self.roles.get_or_raise(role_id)
        if actor is not None:
            ensure_outranks(actor, role)
        permissions = await self._resolve(codes)
        requested = self._fit_scopes(scopes or {})

        previous = await self.repository.scopes_for_role(role.id)
        final = self._final_scopes(permissions, previous, requested)
        if actor is not None:
            ensure_can_grant(actor, self._widened(final, previous))

        held = await self._codes_held(role.id)
        await self.repository.grant(
            role.id, [p.id for p in permissions], self._scopes_by_id(permissions, final)
        )

        await self._record_grant_change(
            ActivityAction.PERMISSION_GRANT,
            role,
            held,
            Message(
                "activity.permissions.granted",
                count=len(permissions),
                role=role_label(role),
            ),
        )
        await self.session.commit()

        logger.info("Granted %d permissions to %s", len(permissions), role.slug)
        return await self.repository.permissions_for_role(role.id)

    async def revoke(
        self, role_id: uuid.UUID, codes: list[str], *, actor: "User | None" = None
    ) -> list[Permission]:
        """Remove permissions from a role; a caller (`actor`) must outrank it."""
        role = await self.roles.get_or_raise(role_id)
        if actor is not None:
            ensure_outranks(actor, role)
        permissions = await self._resolve(codes)

        held = await self._codes_held(role.id)
        await self.repository.revoke(role.id, [p.id for p in permissions])

        await self._record_grant_change(
            ActivityAction.PERMISSION_REVOKE,
            role,
            held,
            Message(
                "activity.permissions.revoked",
                count=len(permissions),
                role=role_label(role),
            ),
        )
        await self.session.commit()

        return await self.repository.permissions_for_role(role.id)

    async def replace(
        self,
        role_id: uuid.UUID,
        codes: list[str],
        scopes: Mapping[str, DataScope] | None = None,
        *,
        actor: "User | None" = None,
    ) -> list[Permission]:
        """Set a role's permissions to exactly `codes`.

        This is what an admin screen submits: the full state of the checkbox
        grid, rather than a diff the client had to compute.

        A code `scopes` does not name keeps the scope it had before the
        replace, or its default scope if it is new. Without that, a grid that
        predates scopes would reset every narrowed grant to `all` on each save.

        A caller (`actor`) must outrank the role, and may only add or widen a
        grant they hold at least as widely themselves. Grants the grid leaves
        as they were are not checked again, so saving it unchanged always
        works.
        """
        role = await self.roles.get_or_raise(role_id)
        if actor is not None:
            ensure_outranks(actor, role)
        permissions = await self._resolve(codes)
        requested = self._fit_scopes(scopes or {})

        previous = await self.repository.scopes_for_role(role.id)
        final = self._final_scopes(permissions, previous, requested)
        if actor is not None:
            ensure_can_grant(actor, self._widened(final, previous))

        held = await self._codes_held(role.id)
        await self.repository.revoke_all(role.id)
        await self.repository.grant(
            role.id, [p.id for p in permissions], self._scopes_by_id(permissions, final)
        )

        await self._record_grant_change(
            ActivityAction.PERMISSION_GRANT,
            role,
            held,
            Message(
                "activity.permissions.replaced",
                count=len(permissions),
                role=role_label(role),
            ),
        )
        await self.session.commit()

        logger.info("Replaced permissions for %s with %d", role.slug, len(permissions))
        return await self.repository.permissions_for_role(role.id)

    async def _codes_held(self, role_id: uuid.UUID) -> list[str]:
        """The role's grants, as the activity log writes them down.

        A grant at `all` is its bare code, as it always was; a narrower one
        is `code@scope`, so narrowing or widening a grant is a recorded change
        even though the set of codes stays the same.
        """
        scopes = await self.repository.scopes_for_role(role_id)

        return sorted(
            code if scope is DataScope.ALL else f"{code}@{scope.value}"
            for code, scope in scopes.items()
        )

    @staticmethod
    def _fit_scopes(scopes: Mapping[str, DataScope]) -> dict[str, DataScope]:
        """Each requested scope, fitted to the scopes its permission allows.

        A scope wider than a permission allows is narrowed to the widest one
        it does - `all` on a self-service code is stored as `own`, which is
        all that route ever reached. A scope narrower than every one allowed
        is refused: a translation belongs to nobody, so `own` on
        `translation.update` would be a grant that silently does nothing.
        Better to say so when it is made.
        """
        # Imported here: the registry pulls in every module's models, which
        # import this service's module long before they are all defined.
        from app.shared.access.registry import fit_scope, permission_scopes

        fitted: dict[str, DataScope] = {}
        refused: list[Message] = []
        for code, scope in sorted(scopes.items()):
            scope = DataScope(scope)
            fit = fit_scope(code, scope)
            if fit is None:
                refused.append(
                    Message(
                        "permissions.scope_only",
                        code=code,
                        scopes=[
                            Message(f"labels.data_scope.{allowed.value}")
                            for allowed in permission_scopes(code)
                        ],
                    )
                )
            else:
                fitted[code] = fit

        if refused:
            raise BadRequestException(
                Message("permissions.scope_refused", permissions=refused)
            )
        return fitted

    @staticmethod
    def _final_scopes(
        permissions: list[Permission],
        held: Mapping[str, DataScope],
        requested: Mapping[str, DataScope],
    ) -> dict[str, DataScope]:
        """The scope each of `permissions` ends up at.

        As requested; otherwise as already held; otherwise its default scope.
        """
        from app.shared.access.registry import default_scope

        return {
            p.code: requested.get(p.code) or held.get(p.code) or default_scope(p.code)
            for p in permissions
        }

    @staticmethod
    def _widened(
        final: Mapping[str, DataScope], held: Mapping[str, DataScope]
    ) -> dict[str, DataScope]:
        """The grants in `final` that are new, or wider than they were."""
        return {
            code: scope
            for code, scope in final.items()
            if code not in held or DATA_SCOPE_RANK[scope] > DATA_SCOPE_RANK[held[code]]
        }

    @staticmethod
    def _with_defaults(
        permissions: list[Permission],
        held: Mapping[str, DataScope],
        requested: Mapping[str, DataScope],
    ) -> dict[str, DataScope]:
        """`requested`, plus the default scope of each new grant it skips."""
        from app.shared.access.registry import default_scope

        scopes = dict(requested)
        for permission in permissions:
            if permission.code not in scopes and permission.code not in held:
                scopes[permission.code] = default_scope(permission.code)
        return scopes

    @staticmethod
    def _scopes_by_id(
        permissions: list[Permission], scopes: Mapping[str, DataScope]
    ) -> dict[uuid.UUID, DataScope]:
        """`scopes`, keyed by permission id, for the permissions being granted."""
        return {p.id: scopes[p.code] for p in permissions if p.code in scopes}

    async def _record_grant_change(
        self, action: ActivityAction, role: Role, held: list[str], description: Text
    ) -> None:
        """Record a change in what a role may do, as the whole set either side.

        The delta alone would not answer the question these entries exist for
        - "what could this role do on the day it happened" - and a role's
        permission set is small enough to write down in full.
        """
        now_held = await self._codes_held(role.id)

        if now_held == held:
            return

        await self.activity.record(
            action,
            entity=role,
            description=description,
            entity_type="Role",
            old_values={"permissions": held},
            new_values={"permissions": now_held},
        )

    async def _resolve(self, codes: list[str]) -> list[Permission]:
        """Look up permissions by code, rejecting any that do not exist.

        Silently skipping unknown codes would leave an administrator believing
        they had granted access that was never granted.
        """
        permissions = await self.repository.get_by_codes(codes)

        missing = set(codes) - {permission.code for permission in permissions}
        if missing:
            raise BadRequestException(
                Message("permissions.unknown_codes", codes=sorted(missing))
            )

        return permissions

    # -- Seeding --------------------------------------------------------

    async def seed_system_permissions(self, extra_codes: Iterable[str] = ()) -> int:
        """Create any missing built-in permissions. Idempotent.

        `extra_codes` are created too - the codes the routes are guarded by,
        passed in at startup, so a route guarded by a code nobody listed in
        `SYSTEM_PERMISSIONS` still has its permission in the database.
        """
        created = 0
        wanted = [
            (resource, action)
            for resource, actions in SYSTEM_PERMISSIONS.items()
            for action in actions
        ]
        wanted += [split_code(code) for code in sorted(set(extra_codes))]

        for resource, action in dict.fromkeys(wanted):
            code = build_code(resource, action)
            if await self.repository.code_exists(code):
                continue

            await self.repository.create(
                code=code,
                resource=resource,
                action=action,
                name=build_label(resource, action, DEFAULT_LANGUAGE),
                is_system=True,
            )
            created += 1

        if created:
            await self.activity.record(
                ActivityAction.CREATE,
                entity_type="Permission",
                description=Message("activity.permissions.seeded", count=created),
                new_values={"created": created},
                module=ActivityModule.SYSTEM,
            )
            await self.session.commit()
            logger.info("Seeded %d system permissions", created)

        return created

    async def seed_default_role_permissions(self) -> dict[str, int]:
        """Apply the default grant matrix to the seeded roles.

        Only fills in roles that hold no permissions yet, so an administrator's
        customisation survives the next deploy.
        """
        applied: dict[str, int] = {}

        for slug, codes in DEFAULT_ROLE_PERMISSIONS.items():
            role = await self.roles.get_by_slug(slug)
            if role is None:
                continue

            if await self.repository.codes_for_role(role.id):
                continue

            resolved = (
                await self.repository.list(sort_by="code")
                if codes == ALL_PERMISSIONS
                else await self.repository.get_by_codes(list(codes))
            )
            # A role whose defaults are empty (`customer`) has nothing to
            # fill in - and would otherwise be "granted" again on every run.
            if not resolved:
                continue

            await self.repository.grant(
                role.id,
                [p.id for p in resolved],
                self._scopes_by_id(
                    resolved,
                    self._with_defaults(
                        resolved, {}, DEFAULT_GRANT_SCOPES.get(slug, {})
                    ),
                ),
            )
            applied[slug] = len(resolved)

        if applied:
            await self.activity.record(
                ActivityAction.PERMISSION_GRANT,
                entity_type="Role",
                description=Message(
                    "activity.permissions.defaults_seeded",
                    count=len(applied),
                    roles=sorted(applied),
                ),
                new_values={"granted": applied},
                module=ActivityModule.SYSTEM,
            )
            await self.session.commit()

        return applied

    async def sync_system_permissions(
        self, route_codes: Iterable[str] = ()
    ) -> dict[str, int]:
        """Bring the database up to the code's permissions, on every startup.

        Creates every permission `SYSTEM_PERMISSIONS` defines and every one
        `route_codes` names (the codes the API's routes are guarded by) that
        the database lacks, and grants each to Super Admin - whose promise is
        "every permission", which a code added after seeding would otherwise
        break. Nothing else is granted: which other roles get a new
        permission is an administrator's decision, made on the roles screen.
        Stored grants wider than their permission allows are narrowed to fit
        (see `narrow_grants_to_allowed_scopes`).

        This is what keeps the role-permission database in step with the
        endpoints. Guard a new route with a code, and the next start creates
        it. Remove the last route guarded by a code, and the next start
        deletes it (see `_remove_stale_permissions`). A route code missing from
        `SYSTEM_PERMISSIONS` is still created, with a warning - list it there
        so its default grants are written down. A failure is logged rather
        than raised, so a database that is briefly unreachable does not stop
        the API starting.
        """
        route_codes = set(route_codes)
        unlisted = sorted(route_codes - set(all_permission_codes()))
        if unlisted:
            logger.warning(
                "Routes use permission codes missing from SYSTEM_PERMISSIONS, "
                "created from the routes instead: %s",
                ", ".join(unlisted),
            )

        try:
            return await self._sync_system_permissions(route_codes)
        except Exception:  # noqa: BLE001 - startup must not die on this
            await self.session.rollback()
            logger.exception("Could not sync system permissions")
            return {"created": 0, "removed": 0, "granted": 0, "narrowed": 0}

    async def _sync_system_permissions(self, route_codes: set[str]) -> dict[str, int]:
        created = await self.seed_system_permissions(route_codes)
        # Only with the routes in hand: without them every permission would
        # look unused.
        removed = (
            await self._remove_stale_permissions(
                route_codes | set(all_permission_codes())
            )
            if route_codes
            else 0
        )
        narrowed = await self.narrow_grants_to_allowed_scopes()

        granted = await self._grant_to_super_admin(
            await self.repository.list(sort_by="code"), module=ActivityModule.SYSTEM
        )
        if granted:
            await self.session.commit()
            logger.info("Granted %d new permissions to super-admin", granted)
        return {
            "created": created,
            "removed": removed,
            "granted": granted,
            "narrowed": narrowed,
        }

    async def _remove_stale_permissions(self, wanted: set[str]) -> int:
        """Delete the built-in permissions that no route uses any more.

        Removing an endpoint removes its permission once no other route is
        guarded by the same code: the row, every role's grant of it (by
        cascade) and its labels in the translations table. Each removal is in
        the activity log with the roles that held it and at which scope, so a
        grant can be restored if the code comes back.

        Only built-in permissions (`is_system`), which the code created, are
        removed. One added through `POST /permissions` is an administrator's,
        guards no route by design, and is left alone.
        """
        stale = [
            permission
            for permission in await self.repository.list(sort_by="code")
            if permission.is_system and permission.code not in wanted
        ]
        if not stale:
            return 0

        for permission in stale:
            code = permission.code
            before = snapshot(permission)
            held_by = await self.repository.holders(permission.id)
            await self.repository.delete(permission)
            await self.labels.remove_prefix(permission_label_key(code, ""))
            await self.activity.record(
                ActivityAction.DELETE,
                entity_type="Permission",
                entity_id=code,
                description=Message("activity.permissions.removed", code=code),
                old_values={**before, "held_by": held_by},
                module=ActivityModule.SYSTEM,
            )

        await self.session.commit()
        self.labels.publish()

        codes = sorted(permission.code for permission in stale)
        logger.warning(
            "Removed %d permission(s) that no route uses any more, with their "
            "grants: %s",
            len(codes),
            ", ".join(codes),
        )
        return len(codes)

    async def _grant_to_super_admin(
        self,
        permissions: list[Permission],
        *,
        module: ActivityModule | None = None,
    ) -> int:
        """Grant Super Admin whichever of `permissions` it lacks. No commit.

        Each at the widest scope it allows: everything, except the
        self-service codes, which are the caller's own for Super Admin as for
        anyone.
        """
        super_admin = await self.roles.get_by_slug(SystemRole.SUPER_ADMIN)
        if super_admin is None:
            return 0

        held = await self.repository.codes_for_role(super_admin.id)
        missing = [p for p in permissions if p.code not in held]
        if not missing:
            return 0

        await self.repository.grant(
            super_admin.id,
            [p.id for p in missing],
            self._scopes_by_id(missing, self._with_defaults(missing, {}, {})),
        )
        await self.activity.record(
            ActivityAction.PERMISSION_GRANT,
            entity=super_admin,
            entity_type="Role",
            description=Message(
                "activity.permissions.granted",
                count=len(missing),
                role=role_label(super_admin),
            ),
            new_values={"granted": sorted(p.code for p in missing)},
            module=module,
        )
        return len(missing)

    async def narrow_grants_to_allowed_scopes(self) -> int:
        """Narrow stored grants wider than their permission allows. Idempotent.

        Grants made before each permission had its own scopes can hold one
        that means nothing - a self-service code at `all`, a grant at
        `assigned` on a resource with no assignments. Each is narrowed to the
        widest scope its permission allows, which is exactly what it reached
        anyway. A grant narrower than every allowed scope is left alone
        and logged: fixing it would widen it, and that is an administrator's
        decision.
        """
        from app.shared.access.registry import fit_scope, permission_scopes

        changes: dict[uuid.UUID, dict[uuid.UUID, DataScope]] = {}
        for role_id, permission_id, code, scope in await self.repository.all_grants():
            if scope in permission_scopes(code):
                continue
            fit = fit_scope(code, scope)
            if fit is None:
                logger.warning(
                    "Role %s holds %s at `%s`, which it does not allow; "
                    "change it on the roles screen.",
                    role_id,
                    code,
                    scope.value,
                )
                continue
            changes.setdefault(role_id, {})[permission_id] = fit

        for role_id, scopes in changes.items():
            await self.repository.grant(role_id, list(scopes), scopes)

        narrowed = sum(len(scopes) for scopes in changes.values())
        if narrowed:
            await self.activity.record(
                ActivityAction.PERMISSION_GRANT,
                entity_type="Role",
                description=Message("activity.permissions.narrowed", count=narrowed),
                new_values={"narrowed": narrowed},
                module=ActivityModule.SYSTEM,
            )
            await self.session.commit()
            logger.info("Narrowed %d grants to their allowed scopes", narrowed)

        return narrowed
