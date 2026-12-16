"""Constants for the menus module.

A menu item is a link in a navigation tree. Which navigation it belongs to -
the main bar, the footer, a sidebar - is not a column of its own: it is a
category of the **Menu Category** taxonomy. One vocabulary, managed in one
place, in a tree the categories module already knows how to name, translate
and retire.

That taxonomy is seeded by migration with a fixed id, so the module works on
a fresh database and every environment agrees on which type it is.

A menu item's title and description are shown in the reader's language: the
`translations` table holds them per language under `labels.menu.<id hex>.*`,
keyed by id because an item has no slug, and the row's own columns are the
last fallback.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from app.core.i18n import Message

MENU_TITLE_MAX_LENGTH = 200
MENU_ICON_MAX_LENGTH = 100
MENU_LINK_MAX_LENGTH = 500
MENU_STATUS_MAX_LENGTH = 20

#: The category type a menu item's category must come from. Pinned, so that
#: every environment resolves the same taxonomy; the same id as in bwin.
MENU_CATEGORY_TYPE_ID: Final[uuid.UUID] = uuid.UUID(
    "ae340508-652a-414a-b5b9-2daf24a728d8"
)

#: The same row by slug. The id is looked up first and the slug second, so a
#: database that seeded the row under another id still works.
MENU_CATEGORY_TYPE_SLUG = "menu-type"

#: How deep a menu may nest, counting the top level as 1. Matches
#: `MAX_CATEGORY_DEPTH`, for the same reason: deeper reads badly in a
#: navigation bar and costs a query per level to walk.
MAX_MENU_DEPTH = 5

#: Columns a free-text search looks at: the default language's wording.
MENU_SEARCH_FIELDS = ("title", "description", "link")

#: How a link may begin. A link is written into an `href` on the website, so
#: `javascript:`, `data:` and every other scheme are refused. Compared
#: without regard to case.
MENU_LINK_PREFIXES = ("http://", "https://", "/", "#", "mailto:", "tel:")


class MenuStatus(StrEnum):
    """Whether the website shows a menu item.

    An inactive item hides its whole branch: a submenu whose heading is gone
    has nowhere to hang. Display names live under `labels.menu_status.<value>`.
    """

    ACTIVE = "active"
    INACTIVE = "inactive"


def status_label(status: str) -> "Message":
    """The status as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.menu_status.{status}")


# -- Label keys -----------------------------------------------------------


def menu_label_prefix(menu_id: uuid.UUID) -> str:
    """Prefix shared by every label of one menu item, ending in a dot."""
    return f"labels.menu.{menu_id.hex}."


def menu_label_key(menu_id: uuid.UUID, field: str = "title") -> str:
    """`labels.menu.<hex id>.title` or `.description`."""
    return f"{menu_label_prefix(menu_id)}{field}"


#: Fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("title", "description")
