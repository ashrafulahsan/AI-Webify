"""Data access for permissions and role grants."""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.modules.permissions.constants import DataScope
from app.modules.permissions.models.permission import Permission
from app.modules.permissions.models.role_permission import role_permissions
from app.modules.roles.models.role import Role
from app.shared.repositories.base import BaseRepository


class PermissionRepository(BaseRepository[Permission]):
    model = Permission
    default_sort_by = "code"

    async def get_by_code(self, code: str) -> Permission | None:
        return await self.get_by_field("code", code)

    async def get_by_codes(self, codes: Sequence[str]) -> list[Permission]:
        """Fetch several permissions at once, for bulk grants."""
        if not codes:
            return []

        result = await self.session.execute(
            select(Permission)
            .where(Permission.code.in_(codes))
            .order_by(Permission.code)
        )
        return list(result.scalars().all())

    async def code_exists(self, code: str) -> bool:
        result = await self.session.execute(
            select(select(Permission.id).where(Permission.code == code).exists())
        )
        return bool(result.scalar_one())

    async def resources(self) -> list[str]:
        """Distinct resources, for grouping the admin grid."""
        result = await self.session.execute(
            select(Permission.resource).distinct().order_by(Permission.resource)
        )
        return list(result.scalars().all())

    # -- Role grants ----------------------------------------------------

    async def permissions_for_role(self, role_id: uuid.UUID) -> list[Permission]:
        statement = (
            select(Permission)
            .join(role_permissions, role_permissions.c.permission_id == Permission.id)
            .where(role_permissions.c.role_id == role_id)
            .order_by(Permission.code)
        )
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def codes_for_role(self, role_id: uuid.UUID) -> set[str]:
        statement = (
            select(Permission.code)
            .join(role_permissions, role_permissions.c.permission_id == Permission.id)
            .where(role_permissions.c.role_id == role_id)
        )
        result = await self.session.execute(statement)
        return set(result.scalars().all())

    async def role_has_permission(self, role_id: uuid.UUID, code: str) -> bool:
        statement = select(
            select(role_permissions.c.role_id)
            .join(Permission, Permission.id == role_permissions.c.permission_id)
            .where(role_permissions.c.role_id == role_id, Permission.code == code)
            .exists()
        )
        result = await self.session.execute(statement)
        return bool(result.scalar_one())

    async def scopes_for_role(self, role_id: uuid.UUID) -> dict[str, DataScope]:
        """Each permission the role holds, and the scope it holds it at."""
        statement = (
            select(Permission.code, role_permissions.c.scope)
            .join(role_permissions, role_permissions.c.permission_id == Permission.id)
            .where(role_permissions.c.role_id == role_id)
        )
        result = await self.session.execute(statement)
        return {code: DataScope(scope) for code, scope in result.all()}

    async def all_grants(
        self,
    ) -> list[tuple[uuid.UUID, uuid.UUID, str, DataScope]]:
        """Every grant of every role: `(role_id, permission_id, code, scope)`."""
        statement = select(
            role_permissions.c.role_id,
            role_permissions.c.permission_id,
            Permission.code,
            role_permissions.c.scope,
        ).join(Permission, Permission.id == role_permissions.c.permission_id)
        result = await self.session.execute(statement)
        return [
            (role_id, permission_id, code, DataScope(scope))
            for role_id, permission_id, code, scope in result.all()
        ]

    async def scope_for_role(self, role_id: uuid.UUID, code: str) -> DataScope | None:
        statement = (
            select(role_permissions.c.scope)
            .join(Permission, Permission.id == role_permissions.c.permission_id)
            .where(role_permissions.c.role_id == role_id, Permission.code == code)
        )
        scope = (await self.session.execute(statement)).scalar_one_or_none()
        return DataScope(scope) if scope is not None else None

    async def grant(
        self,
        role_id: uuid.UUID,
        permission_ids: Sequence[uuid.UUID],
        scopes: Mapping[uuid.UUID, DataScope] | None = None,
    ) -> int:
        """Grant permissions, ignoring any the role already holds.

        `scopes` sets the scope of the permissions it names, on a new grant
        and an existing one alike. A permission it does not name is granted
        at the column default, `all`, when new, and left untouched when held
        - re-granting without a scope must never widen a narrowed grant.
        """
        if not permission_ids:
            return 0

        scopes = scopes or {}
        unscoped = [pid for pid in permission_ids if pid not in scopes]
        scoped = [pid for pid in permission_ids if pid in scopes]
        affected = 0

        if unscoped:
            statement = pg_insert(role_permissions).values(
                [
                    {"role_id": role_id, "permission_id": permission_id}
                    for permission_id in unscoped
                ]
            )
            # Re-granting is a no-op. The conflict target is the unique
            # constraint on the pair, not the surrogate primary key.
            statement = statement.on_conflict_do_nothing(
                constraint="uq_role_permissions_role_permission"
            )
            affected += await self._count_written(statement, role_permissions.c.id)

        if scoped:
            statement = pg_insert(role_permissions).values(
                [
                    {
                        "role_id": role_id,
                        "permission_id": permission_id,
                        "scope": scopes[permission_id].value,
                    }
                    for permission_id in scoped
                ]
            )
            statement = statement.on_conflict_do_update(
                constraint="uq_role_permissions_role_permission",
                set_={"scope": statement.excluded.scope},
                # Same scope again is still a no-op, and not counted.
                where=role_permissions.c.scope != statement.excluded.scope,
            )
            affected += await self._count_written(statement, role_permissions.c.id)

        await self.session.flush()
        return affected

    async def revoke(
        self, role_id: uuid.UUID, permission_ids: Sequence[uuid.UUID]
    ) -> int:
        if not permission_ids:
            return 0

        result = await self.session.execute(
            delete(role_permissions).where(
                role_permissions.c.role_id == role_id,
                role_permissions.c.permission_id.in_(permission_ids),
            )
        )
        await self.session.flush()
        return result.rowcount

    async def revoke_all(self, role_id: uuid.UUID) -> int:
        result = await self.session.execute(
            delete(role_permissions).where(role_permissions.c.role_id == role_id)
        )
        await self.session.flush()
        return result.rowcount

    async def holders(self, permission_id: uuid.UUID) -> dict[str, DataScope]:
        """The roles that hold this permission, by slug, with each scope."""
        result = await self.session.execute(
            select(Role.slug, role_permissions.c.scope)
            .join(Role, Role.id == role_permissions.c.role_id)
            .where(role_permissions.c.permission_id == permission_id)
            .order_by(Role.slug)
        )
        return {slug: DataScope(scope) for slug, scope in result.all()}

    async def count_roles_holding(
        self, permission_id: uuid.UUID, *, excluding: uuid.UUID | None = None
    ) -> int:
        """How many roles grant this permission, checked before deleting it.

        `excluding` leaves one role out of the count.
        """
        statement = (
            select(func.count())
            .select_from(role_permissions)
            .where(role_permissions.c.permission_id == permission_id)
        )
        if excluding is not None:
            statement = statement.where(role_permissions.c.role_id != excluding)
        result = await self.session.execute(statement)
        return int(result.scalar_one())
