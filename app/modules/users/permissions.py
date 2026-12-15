"""Authorization for the users module.

Guarded by the `user.*` permissions, scoped like every other resource: held at
`all` (Super Admin, Admin) they reach every account; held at `assigned` - a
support agent's `user.view` - only the customers assigned to that agent, via
`customer_assignments`. Changing which roles an account holds is `role.assign`,
the same code that governs a role's own grants.
"""

import uuid
from enum import StrEnum

from fastapi import Depends

from app.core.dependencies import DbSession
from app.modules.auth.dependencies import CurrentUser, require_permission
from app.modules.roles.policy import ensure_can_manage
from app.modules.users.models.user import User
from app.modules.users.repositories.user import UserRepository
from app.shared.access.markers import RoutePolicy


class UserPermission(StrEnum):
    VIEW = "user.view"
    CREATE = "user.create"
    UPDATE = "user.update"
    DELETE = "user.delete"


#: Deciding which roles an account holds.
ROLE_ASSIGN = "role.assign"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(UserPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(UserPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(UserPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(UserPermission.DELETE))


def can_assign_roles() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ROLE_ASSIGN))


def self_or_can_update() -> Depends:  # type: ignore[valid-type]
    """The account holder themself, or anyone holding `user.update`.

    For the avatar endpoints: every signed-in user manages their own profile
    picture (mirroring `PATCH /auth/me`, which is their own account), while
    `user.update` - at whatever scope it is held - manages other people's.
    """
    has_update = require_permission(UserPermission.UPDATE)

    async def guard(user: CurrentUser, user_id: uuid.UUID) -> User:
        if user.id == user_id:
            return user

        return await has_update(user)

    guard.route_policy = RoutePolicy.PERMISSION  # type: ignore[attr-defined]
    guard.permission_codes = (UserPermission.UPDATE,)  # type: ignore[attr-defined]
    return Depends(guard)


async def _not_outranked(db: DbSession, actor: CurrentUser, user_id: uuid.UUID) -> None:
    # Deleted accounts too, so restoring one is held to the same rule. One
    # that is missing, or out of the caller's scope, is left for the handler
    # to report as not found.
    target = await UserRepository(db).get(user_id, include_deleted=True)
    if target is not None:
        ensure_can_manage(actor, target)


def can_manage_target() -> Depends:  # type: ignore[valid-type]
    """Refuse changing an account that outranks the caller's own.

    Goes after the route's permission guard, so the target is looked up within
    the caller's scope. Holding `user.update` must not let an administrator
    reset a Super Admin's sign-in, suspend them or take their role away - see
    `app.modules.roles.policy`.
    """
    return Depends(_not_outranked)
