"""Turning a permission's data scope into a row filter.

`require_scoped("order.view")` answers two questions at once: may the caller
view orders at all, and *which* orders. The second answer is a `DataScope`
- `own`, `assigned` or `all` - carried on the `Access` it returns.

What `own` and `assigned` mean is different for every resource: an order is
"own" by its buyer, a page by its author, a user account by the person it
belongs to. Each resource states that once, as a `ScopeRule`, and every listing,
detail read, update and delete applies the same rule through `Access`:

    access: Annotated[Access, Depends(require_scoped("order.view"))]
    statement = access.apply(select(Order), ORDER_SCOPE)

A rule returns SQL conditions rather than ids, so applying a scope never costs
an extra round trip: it becomes part of the query the service was running
anyway. A record outside the caller's scope is simply not found - a 404 rather
than a 403, so the API never confirms that someone else's record exists.
"""

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from sqlalchemy import ColumnElement, Select, or_, select

from app.modules.permissions.constants import DataScope
from app.shared.repositories.filters import Filter, FilterOperator

if TYPE_CHECKING:
    from app.modules.users.models.user import User

SelectT = TypeVar("SelectT", bound=Select)  # type: ignore[type-arg]


class ScopeRule(Protocol):
    """What `own` and `assigned` mean for one resource, as SQL conditions."""

    def own(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        """Rows the user owns."""
        ...

    def assigned(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        """Rows linked to the user by an assignment.

        Need not repeat `own`: the `assigned` scope always includes the
        caller's own rows as well.
        """
        ...


def scope_condition(
    rule: ScopeRule, scope: DataScope, user_id: uuid.UUID
) -> ColumnElement[bool] | None:
    """The `WHERE` clause `scope` imposes, or `None` when it imposes none."""
    match scope:
        case DataScope.ALL:
            return None
        case DataScope.OWN:
            return rule.own(user_id)
        case DataScope.ASSIGNED:
            # An agent's own account, an editor's own drafts: being given
            # other people's records never takes away the caller's own.
            return or_(rule.assigned(user_id), rule.own(user_id))

    raise ValueError(f"Unknown data scope: {scope!r}")


@dataclass(frozen=True, slots=True)
class Access:
    """A permission check that passed, and how far it reaches.

    Returned by `require_scoped`. Services take this rather than a bare
    `User`, so a scoped query cannot be written without the scope in hand.
    """

    user: "User"
    code: str
    scope: DataScope

    @property
    def is_unrestricted(self) -> bool:
        return self.scope is DataScope.ALL

    @property
    def resource(self) -> str:
        """`order` for `order.view` - the part a scope rule is registered by."""
        return self.code.partition(".")[0]

    def condition(self, rule: ScopeRule) -> ColumnElement[bool] | None:
        """The filter this access imposes on `rule`'s resource, if any."""
        return scope_condition(rule, self.scope, self.user.id)

    def apply(self, statement: SelectT, rule: ScopeRule) -> SelectT:
        """`statement`, narrowed to the rows this access may reach.

        Use the same call for a listing and for a lookup by id - one place
        deciding the rule is the point.
        """
        condition = self.condition(rule)

        return statement if condition is None else statement.where(condition)

    def filters(self, rule: ScopeRule, model: type[Any]) -> list[Filter]:
        """The same narrowing, as `Filter`s for `BaseRepository` reads.

            await repository.paginate(pagination, filters=[
                *own_filters, *access.filters(ORDER_SCOPE, Order)
            ])
            await repository.get_by(Filter.eq("id", order_id),
                                    *access.filters(ORDER_SCOPE, Order))

        Expressed as `id IN (SELECT id ... WHERE <rule>)`, since a `Filter`
        names a field; Postgres plans that as a semi-join on the primary key.
        """
        condition = self.condition(rule)
        if condition is None:
            return []

        return [Filter("id", select(model.id).where(condition), FilterOperator.IN)]
