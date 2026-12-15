"""Apply data scopes to every ORM query, without each service asking.

The permission guards record what the caller passed - `order.view` at
`assigned` - on the request context. This module turns those records into row
filters: a `do_orm_execute` hook adds `with_loader_criteria` for every
registered model whose resource the caller is scoped on. That reaches every
ORM read and bulk write in the request, however the service built it - a
repository call, a hand-written `select()`, a relationship load - so a new
endpoint is scoped the moment it is guarded, with no code of its own.

Two things stay deliberately outside it:

- **Requests without a guard.** Public pages, sign-in and the self-service
  `/my-*` routes record nothing, so nothing is narrowed; the self-service
  routes filter by the token's user themselves.
- **Lookups that must see every row** - the next invoice number, "is this
  slug taken". Wrap those in `unscoped()`, or pass the execution option
  `skip_data_scope=True`. Missing one shows up as a duplicate key, never as a
  leak: the filter can only ever hide rows.

When one request passed checks on the same resource at different scopes
(`user.view` at `all`, `user.update` at `own`), the narrowest applies -
the update must not reach further than its own grant just because viewing
does.
"""

import functools
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, ParamSpec, TypeVar

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from app.core.context import get_request_context
from app.modules.permissions.constants import DATA_SCOPE_RANK
from app.shared.access.scopes import Access, ScopeRule

#: The execution option that exempts one statement.
SKIP_DATA_SCOPE = "skip_data_scope"

P = ParamSpec("P")
R = TypeVar("R")


@dataclass(frozen=True, slots=True)
class ScopedModel:
    """One model, the permission resource that scopes it, and how."""

    model: type[Any]
    resource: str
    rule: ScopeRule


_registry: list[ScopedModel] = []

#: Set by `unscoped()`. A plain `ContextVar` is enough here, unlike the
#: request context: it is entered and left inside one service call, in the
#: task that runs the queries.
_suspended: ContextVar[bool] = ContextVar("data_scope_suspended", default=False)


def register(model: type[Any], resource: str, rule: ScopeRule) -> None:
    """Scope `model` by `rule` whenever the caller is scoped on `resource`."""
    entry = ScopedModel(model=model, resource=resource, rule=rule)
    if entry not in _registry:
        _registry.append(entry)


def registered() -> list[ScopedModel]:
    return list(_registry)


@contextmanager
def unscoped() -> Iterator[None]:
    """Run the enclosed queries without data scopes.

    For internal lookups whose answer must take every row into account. Not
    for serving a response: anything read here bypasses the caller's scope.
    """
    token = _suspended.set(True)
    try:
        yield
    finally:
        _suspended.reset(token)


def unscoped_lookup(
    method: Callable[P, Awaitable[R]],
) -> Callable[P, Awaitable[R]]:
    """Mark a repository method whose answer must cover every row.

    For the lookups that guard uniqueness - `slug_exists`, the next invoice
    number - where a scoped caller seeing only their own rows would pick a
    value someone else already holds:

        @unscoped_lookup
        async def slug_exists(self, slug: str) -> bool: ...
    """

    @functools.wraps(method)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with unscoped():
            return await method(*args, **kwargs)

    return wrapper


def narrowest(accesses: tuple[Access, ...], resource: str) -> Access | None:
    """The tightest of the caller's checks on `resource`, if any."""
    matching = [access for access in accesses if access.resource == resource]
    if not matching:
        return None
    return min(matching, key=lambda access: DATA_SCOPE_RANK[access.scope])


def _criteria(accesses: tuple[Access, ...]) -> list[Any]:
    options = []

    for entry in _registry:
        access = narrowest(accesses, entry.resource)
        if access is None:
            continue

        condition = access.condition(entry.rule)
        if condition is None:
            continue

        options.append(
            with_loader_criteria(entry.model, condition, include_aliases=True)
        )

    return options


def _apply_data_scopes(state: ORMExecuteState) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    # Refreshing an object already in hand is not a new read of the table.
    if state.is_column_load:
        return
    if state.execution_options.get(SKIP_DATA_SCOPE) or _suspended.get():
        return

    accesses = get_request_context().accesses
    if not accesses:
        return

    options = _criteria(accesses)
    if options:
        state.statement = state.statement.options(*options)


def install() -> None:
    """Attach the filter to every session. Idempotent."""
    if not event.contains(Session, "do_orm_execute", _apply_data_scopes):
        event.listen(Session, "do_orm_execute", _apply_data_scopes)
