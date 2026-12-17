"""An item's title and a field's name as the reader sees them.

Exceptions render at once and use `list_field_name`; activity entries are
stored and rendered again for each reader, so they keep the key, through the
`*_label` helpers.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.lists.constants import list_field_label_key, list_item_label_key

if TYPE_CHECKING:
    from app.modules.lists.models.list_field import ListField
    from app.modules.lists.models.list_item import ListItem


def list_item_label(item: "ListItem") -> Message:
    """The item's title for a message that is stored and read again later."""
    return Message.label(list_item_label_key(item.slug), item.title)


def list_field_name(field: "ListField") -> str:
    """The field's name in the request language."""
    return lookup_or(list_field_label_key(field.id), field.field_name) or (
        field.field_name
    )


def list_field_label(field: "ListField") -> Message:
    """The field's name for a stored message."""
    return Message.label(list_field_label_key(field.id), field.field_name)
