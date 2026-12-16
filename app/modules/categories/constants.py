"""Constants for the categories module.

Categories are organised in two levels. A **category type** names a taxonomy
- "Blog Topics", "Portfolio Sections" - and the **categories** inside it form
a tree. Keeping the taxonomy in its own table means a new one is a row rather
than a migration, and stops unrelated vocabularies sharing a namespace.

A category's and a type's name and description are shown in the reader's
language: the `translations` table holds them per language under
`labels.category.<slug>.*` and `labels.category_type.<slug>.*`, and the
row's own columns are the last fallback.
"""

from enum import StrEnum
from typing import TYPE_CHECKING

from app.shared.custom_fields.constants import MAX_CUSTOM_FIELDS

if TYPE_CHECKING:
    from app.core.i18n import Message

CATEGORY_NAME_MAX_LENGTH = 150

#: Short enough that the longest label key,
#: `labels.category_type.<slug>.description`, stays inside the 255 characters
#: a translation key may have.
CATEGORY_SLUG_MAX_LENGTH = 180

#: A stored image URL: `/media/categories/<uuid>.webp` on local storage, or a
#: storage service's absolute URL.
CATEGORY_IMAGE_MAX_LENGTH = 500

CATEGORY_STATUS_MAX_LENGTH = 20

#: How deep a tree may go, counting a top-level category as level 1. Deep
#: trees read badly in a navigation menu and cost a query per level to walk.
MAX_CATEGORY_DEPTH = 5

#: Custom fields one category may carry.
MAX_CATEGORY_CUSTOM_FIELDS = MAX_CUSTOM_FIELDS

#: Columns a free-text search looks at.
CATEGORY_SEARCH_FIELDS = ("name", "slug", "description")


class CategoryStatus(StrEnum):
    """Whether a category, or a whole type, is offered for use.

    Inactive is not deletion: a category no longer assigned to new content
    still names the content already filed under it. The website sees active
    ones only. Display names live under `labels.category_status.<value>`.
    """

    ACTIVE = "active"
    INACTIVE = "inactive"


DEFAULT_CATEGORY_STATUS = CategoryStatus.ACTIVE


def status_label(status: str) -> "Message":
    """The status as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.category_status.{status}")


# -- Label keys -----------------------------------------------------------
#
# A slug's hyphens become underscores: translation keys allow neither hyphens
# nor capitals, and slugs have no underscores of their own, so the mapping
# cannot collide.


def category_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one category, ending in a dot."""
    return f"labels.category.{slug.replace('-', '_')}."


def category_label_key(slug: str, field: str = "name") -> str:
    """`labels.category.web_design.name`: one category's `name` or `description`."""
    return f"{category_label_prefix(slug)}{field}"


def category_type_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one category type, ending in a dot."""
    return f"labels.category_type.{slug.replace('-', '_')}."


def category_type_label_key(slug: str, field: str = "name") -> str:
    """`labels.category_type.blog_topics.name`."""
    return f"{category_type_label_prefix(slug)}{field}"


#: Fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("name", "description")
