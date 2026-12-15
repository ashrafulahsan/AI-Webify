"""Who may hand out which roles and permissions, and manage which accounts.

`role.assign`, `permission.assign` and `user.update` say *whether* someone
manages roles, grants and accounts. These rules say *which*, so holding them
never lets anyone climb past where they stand. A caller's level is the highest
of their roles' (`Role.level`, higher outranks lower):

- **Hand out a role** only at or below your own level, and only one whose
  permissions you hold yourself - otherwise a role someone above you set up
  would give you what you were never given.
- **Manage an account** - its details, password, sign-in methods, roles or
  existence - only if it does not outrank yours, or it is your own.
- **Edit a role** - its permissions, level or existence - only if you outrank
  it; create or move one only to a level below your own. Super Admin's role is
  beyond everyone: it always holds every permission.
- **Grant a permission** only if you hold it, at a scope no wider than yours.

Self-service permissions (`OWN_ONLY_PERMISSIONS`) are exempt from "hold it
yourself": they only ever reach the holder's own records, so any role manager
may give them - an administrator gives customers a self-service code
without holding it.

Every check takes the signed-in caller. Code acting on its own behalf -
seeding, registration, scripts - passes no caller and is not limited.
"""

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from app.core.exceptions import ForbiddenException
from app.core.i18n import Message
from app.modules.permissions.constants import (
    DATA_SCOPE_RANK,
    OWN_ONLY_PERMISSIONS,
    DataScope,
)
from app.modules.roles.labels import role_name

if TYPE_CHECKING:
    from app.modules.roles.models.role import Role
    from app.modules.users.models.user import User

_EXEMPT = frozenset(OWN_ONLY_PERMISSIONS)


def beyond_holder(
    actor: "User", grants: Mapping[str, DataScope]
) -> list[str | Message]:
    """The grants in `grants` that `actor` does not hold at least as widely."""
    held = actor.permission_scopes
    beyond: list[str | Message] = []

    for code, scope in sorted(grants.items()):
        if code in _EXEMPT:
            continue
        mine = held.get(code)
        if mine is None:
            beyond.append(code)
        elif DATA_SCOPE_RANK[DataScope(scope)] > DATA_SCOPE_RANK[mine]:
            beyond.append(
                Message(
                    "roles.policy.wider_scope",
                    code=code,
                    scope=Message(f"labels.data_scope.{DataScope(scope).value}"),
                    yours=Message(f"labels.data_scope.{mine.value}"),
                )
            )

    return beyond


def ensure_can_grant(actor: "User", grants: Mapping[str, DataScope]) -> None:
    """Refuse grants wider than what `actor` holds."""
    beyond = beyond_holder(actor, grants)
    if beyond:
        raise ForbiddenException(
            Message("roles.policy.grant_beyond_own", permissions=beyond)
        )


def ensure_can_hand_out(actor: "User", roles: Iterable["Role"]) -> None:
    """Refuse roles above `actor`'s level, or granting more than they hold."""
    for role in roles:
        if role.level > actor.highest_level:
            raise ForbiddenException(
                Message("roles.policy.assign_outranks", role=role_name(role))
            )
        beyond = beyond_holder(actor, role.permission_scopes)
        if beyond:
            raise ForbiddenException(
                Message(
                    "roles.policy.assign_grants_beyond",
                    role=role_name(role),
                    permissions=beyond,
                )
            )


#: Deciding which roles an account holds.
ROLE_ASSIGN = "role.assign"


def ensure_can_choose_roles(actor: "User", roles: Iterable["Role"]) -> None:
    """Refuse choosing a new account's roles without `role.assign`.

    Creating an account is `user.create`; picking its roles is assigning
    them, whichever endpoint it happens through.
    """
    if not actor.has_permission(ROLE_ASSIGN):
        raise ForbiddenException(
            Message("roles.policy.choose_roles_requires", permission=ROLE_ASSIGN)
        )
    ensure_can_hand_out(actor, roles)


def ensure_can_manage(actor: "User", target: "User") -> None:
    """Refuse changing an account that outranks `actor`'s own."""
    if actor.id == target.id:
        return
    if target.highest_level > actor.highest_level:
        raise ForbiddenException(Message("roles.policy.account_outranks"))


def ensure_outranks(actor: "User", role: "Role") -> None:
    """Refuse changing a role `actor` does not outrank."""
    if actor.highest_level <= role.level:
        raise ForbiddenException(
            Message("roles.policy.must_outrank", role=role_name(role))
        )


def ensure_level_below(actor: "User", level: int) -> None:
    """Refuse placing a role at or above `actor`'s own level."""
    if level >= actor.highest_level:
        raise ForbiddenException(
            Message("roles.policy.level_below_own", level=actor.highest_level)
        )
