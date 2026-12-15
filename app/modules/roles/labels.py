"""A role's name as the reader sees it.

The `translations` table holds each role's name and description per language
(`labels.role.<slug>.name`); the row's own columns are the fallback. Messages
that mention a role use these, so "You cannot assign 'Support'" names the
role in the reader's language too.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.roles.constants import role_label_key

if TYPE_CHECKING:
    from app.modules.roles.models.role import Role


def role_name(role: "Role") -> str:
    """The role's name in the request language."""
    return lookup_or(role_label_key(role.slug), role.name) or role.name


def role_names(roles: "list[Role]") -> list[str]:
    return [role_name(role) for role in roles]


def role_label(role: "Role") -> Message:
    """The role's name for a message that is stored and read again later.

    An activity entry is rendered anew for each reader, so it keeps the key
    - `labels.role.<slug>.name` - not this request's text. The role's own
    name stands in if the key is ever gone: a renamed slug moves the labels
    to a new key, and an old entry still names the old one.
    """
    return Message.label(role_label_key(role.slug), role.name)
