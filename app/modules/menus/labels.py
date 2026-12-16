"""A menu item's title as the reader sees it.

Exceptions render at once and use `menu_title`; activity entries are stored
and rendered again for each reader, so they keep the key, through
`menu_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.menus.constants import menu_label_key

if TYPE_CHECKING:
    from app.modules.menus.models.menu import Menu


def menu_title(menu: "Menu") -> str:
    """The item's title in the request language."""
    return lookup_or(menu_label_key(menu.id), menu.title) or menu.title


def menu_label(menu: "Menu") -> Message:
    """The item's title for a message that is stored and read again later."""
    return Message.label(menu_label_key(menu.id), menu.title)
