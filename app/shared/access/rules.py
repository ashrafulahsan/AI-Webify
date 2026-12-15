"""Reusable shapes of `ScopeRule`, for resources whose ownership is simple.

Most content is something one person wrote: a page, a menu, a template.
For those "own" is a column - `created_by` - and nothing is ever assigned to
anyone, so one rule covers them all. Resources with a real notion of
assignment (customers handed to a support agent, say) write their own rule
in their module's `scopes.py`.
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, false, or_


class OwnerScope:
    """`own` is a match on one or more owner columns; nothing is assigned.

    With several columns any one of them counts - a page is its author's
    as well as its creator's.
    """

    #: `assigned` reaches no more than `own` here, so the role screen does
    #: not offer it - see `app.shared.access.registry.resource_scopes`.
    reaches_assigned = False

    def __init__(self, *columns: Any) -> None:
        if not columns:
            raise ValueError("OwnerScope needs at least one owner column.")
        self.columns = columns

    def own(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        if len(self.columns) == 1:
            return self.columns[0] == user_id
        return or_(*(column == user_id for column in self.columns))

    def assigned(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        # `assigned` always includes `own` as well, so this reaches exactly
        # the caller's own rows.
        return false()


class SubsetScope:
    """A child resource, in scope exactly when its parent is.

    `column` holds the parent's id; `parent_ids` returns the ids of the
    parents a user reaches at a scope - a page is reachable when its site
    is, a site's domain when the site is.
    """

    def __init__(self, column: Any, own_ids: Any, assigned_ids: Any) -> None:
        self.column = column
        self.own_ids = own_ids
        self.assigned_ids = assigned_ids

    def own(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        return self.column.in_(self.own_ids(user_id))

    def assigned(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        return self.column.in_(self.assigned_ids(user_id))
