"""Constants for the lists module.

Ported from bwin's master CRUD, which bwin's admin panel shows as "List". A
**list** is a category of the **List Category** taxonomy: an FAQ, a team, a
set of testimonials. Each list defines its own **fields** (its custom
fields: "Question", "Answer"; "Role", "Photo") and holds **items** that
answer them. Adding a question to a list is therefore a row rather than a
migration.

The category is what ties the three together: an item may only answer the
fields of its own list. A foreign key can name a table but never a subset of
one, so the services enforce that on every write. The taxonomy is seeded by
migration under a fixed id, so the module works on a fresh database and every
environment agrees on which type it is.

Text the reader sees is translated: an item's title and description live in
the `translations` table under `labels.list_item.<slug>.*`, a field's name
under `labels.list_field.<id hex>.name` (a field has no slug of its own). The
rows' columns hold the default language and are the last fallback. Answers
are data, stored once whatever the language.

Items and fields are each ordered within their list by `sort_order`, counted
from 0, with a reorder endpoint; bwin's 1-based `order` was not carried over,
as for menus.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from app.shared.custom_fields.constants import MAX_CUSTOM_FIELDS

if TYPE_CHECKING:
    from app.core.i18n import Message

LIST_ITEM_TITLE_MAX_LENGTH = 200
LIST_ITEM_LINK_MAX_LENGTH = 500
LIST_ITEM_VIDEO_LINK_MAX_LENGTH = 500
LIST_STATUS_MAX_LENGTH = 20

#: Short enough that the longest label key,
#: `labels.list_item.<slug>.description`, stays inside the 255 characters a
#: translation key may have.
LIST_ITEM_SLUG_MAX_LENGTH = 180

#: The category type a list must come from. Pinned, so that every
#: environment resolves the same taxonomy; the id bwin's database gives its
#: `list-type`.
LIST_CATEGORY_TYPE_ID: Final[uuid.UUID] = uuid.UUID(
    "b647dcef-e40f-41aa-b77d-c24da36d9113"
)

#: The same row by slug, as bwin's admin panel names it. The id is looked up
#: first and the slug second, so a database that seeded the row under another
#: id still works.
LIST_CATEGORY_TYPE_SLUG = "list-type"

#: Fields one list may define: the same cap as a record's custom fields, for
#: the same reason - past it the form stops being usable.
MAX_LIST_FIELDS = MAX_CUSTOM_FIELDS

#: Columns a free-text search looks at: the default language's wording.
LIST_ITEM_SEARCH_FIELDS = ("title", "slug", "description", "link")
LIST_FIELD_SEARCH_FIELDS = ("field_name", "field_key")

#: How an item's link may begin. It is written into an `href` on the
#: website, so `javascript:`, `data:` and every other scheme are refused.
#: Compared without regard to case. The same set as a menu item's.
LIST_LINK_PREFIXES = ("http://", "https://", "/", "#", "mailto:", "tel:")

#: A video link is a page on a video site (YouTube, Vimeo), never a path.
VIDEO_LINK_PREFIXES = ("http://", "https://")


class ListStatus(StrEnum):
    """Whether an item or a field is in use.

    An inactive item is hidden from the website. An inactive field is no
    longer asked of items, but the answers already given are kept for the
    day it comes back. Display names live under `labels.list_status.<value>`.
    """

    ACTIVE = "active"
    INACTIVE = "inactive"


def status_label(status: str) -> "Message":
    """The status as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.list_status.{status}")


# -- Label keys -----------------------------------------------------------
#
# A slug's hyphens become underscores, as for categories: translation keys
# allow no hyphens, and slugs have no underscores of their own.


def list_item_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one item, ending in a dot."""
    return f"labels.list_item.{slug.replace('-', '_')}."


def list_item_label_key(slug: str, field: str = "title") -> str:
    """`labels.list_item.<slug>.title` or `.description`."""
    return f"{list_item_label_prefix(slug)}{field}"


def list_field_label_prefix(field_id: uuid.UUID) -> str:
    """Prefix shared by every label of one field, ending in a dot."""
    return f"labels.list_field.{field_id.hex}."


def list_field_label_key(field_id: uuid.UUID) -> str:
    """`labels.list_field.<hex id>.name`: the field's name on the form."""
    return f"{list_field_label_prefix(field_id)}name"


#: An item's fields whose text is translated rather than only stored.
ITEM_LABEL_FIELDS = ("title", "description")
