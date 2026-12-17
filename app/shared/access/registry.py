"""Every scoped model, the resource that scopes it, and its rule - in one list.

Read this as the answer to "what does `own` / `assigned` mean for X". A model
listed here is filtered automatically whenever the caller passed a permission
check on its resource at a narrower scope than `all`; see `enforcement`.

A resource missing from this list has no notion of ownership - translations,
roles, permissions - and its grants can only be made at `all`.

`permission_scopes(code)` is the answer per permission: its resource's
scopes, unless `PERMISSION_SCOPES` narrows them for that code.
"""

from app.modules.activity_logs.models.activity_log import ActivityLog
from app.modules.media.models.media_file import MediaFile
from app.modules.media.scopes import MEDIA_SCOPE
from app.modules.permissions.constants import (
    DATA_SCOPE_RANK,
    PERMISSION_SCOPES,
    DataScope,
    split_code,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.scopes import TICKET_SCOPE
from app.modules.users.models.user import User
from app.modules.users.models.user_details import UserDetails
from app.modules.users.models.user_identity import UserIdentity
from app.shared.access.enforcement import register
from app.shared.access.rules import OwnerScope
from app.shared.access.scopes import ScopeRule

#: (model, resource, rule). Order does not matter.
SCOPED_MODELS: list[tuple[type, str, ScopeRule]] = [
    # -- Accounts ------------------------------------------------------
    # A user's `own` account is themselves; their details and linked
    # sign-in identities follow the account.
    (User, "user", OwnerScope(User.id)),
    (UserDetails, "user", OwnerScope(UserDetails.user_id)),
    (UserIdentity, "user", OwnerScope(UserIdentity.user_id)),
    # -- Platform ------------------------------------------------------
    (ActivityLog, "activity_log", OwnerScope(ActivityLog.user_id)),
    # -- Content -------------------------------------------------------
    # A library file is its uploader's own.
    (MediaFile, "media", MEDIA_SCOPE),
    # -- Support -------------------------------------------------------
    # A ticket is its requester's own, and assigned to whoever works it.
    (SupportTicket, "ticket", TICKET_SCOPE),
]

#: Every scope, narrowest first.
EVERY_SCOPE = (DataScope.OWN, DataScope.ASSIGNED, DataScope.ALL)

#: Resources with no table of their own yet whose grants already carry a
#: scope, and the scopes that mean something for each. None so far: add one
#: here when a permission is scoped before its model exists.
DECLARED_SCOPES: dict[str, tuple[DataScope, ...]] = {}


def install_registry() -> None:
    """Register every scoped model. Idempotent."""
    for model, resource, rule in SCOPED_MODELS:
        register(model, resource, rule)


def resource_scopes(resource: str) -> tuple[DataScope, ...]:
    """The scopes a grant on `resource` can usefully carry, narrowest first.

    `assigned` is left out where every rule for the resource treats it as
    `own` (`OwnerScope`): offering it would promise a reach it does not have.
    A resource with no rule at all belongs to nobody and is `all` only.
    """
    if resource in DECLARED_SCOPES:
        return DECLARED_SCOPES[resource]

    rules = [rule for _, owner, rule in SCOPED_MODELS if owner == resource]
    if not rules:
        return (DataScope.ALL,)
    if any(getattr(rule, "reaches_assigned", True) for rule in rules):
        return EVERY_SCOPE
    return (DataScope.OWN, DataScope.ALL)


def permission_scopes(code: str) -> tuple[DataScope, ...]:
    """The scopes `code` can be granted at, narrowest first."""
    return PERMISSION_SCOPES.get(code) or resource_scopes(split_code(code)[0])


def default_scope(code: str) -> DataScope:
    """The scope a grant of `code` gets when none is asked for: its widest."""
    return permission_scopes(code)[-1]


def fit_scope(code: str, requested: DataScope) -> DataScope | None:
    """The widest scope `code` allows that reaches no further than `requested`.

    `None` when even its narrowest allowed scope reaches further - fitting
    must never grant more than was asked for.
    """
    fitting = [
        scope
        for scope in permission_scopes(code)
        if DATA_SCOPE_RANK[scope] <= DATA_SCOPE_RANK[requested]
    ]
    return fitting[-1] if fitting else None


def scopable_resources() -> set[str]:
    """Resources whose grants can carry a scope other than `all`."""
    resources = {resource for _, resource, _ in SCOPED_MODELS} | set(DECLARED_SCOPES)
    return {r for r in resources if resource_scopes(r) != (DataScope.ALL,)}
