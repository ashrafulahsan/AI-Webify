"""Constants for the galleries module.

A gallery is an ordered selection of files from the media library - images,
documents and videos alike - shown together on the website. The files stay
in the library: removing one from a gallery, or deleting the gallery, leaves
the file where it was.

A gallery's name and description are shown in the reader's language: the
`translations` table holds them per language under `labels.gallery.<slug>.*`,
and the row's own columns are the last fallback.
"""

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

GALLERY_NAME_MAX_LENGTH = 150

#: Short enough that the longest label key, `labels.gallery.<slug>.description`,
#: stays inside the 255 characters a translation key may have.
GALLERY_SLUG_MAX_LENGTH = 180

GALLERY_STATUS_MAX_LENGTH = 20

#: Files one gallery may hold. A page showing more wants paging, not one
#: gallery.
MAX_GALLERY_ITEMS = 200

#: Columns a free-text search looks at.
GALLERY_SEARCH_FIELDS = ("name", "slug", "description")


class GalleryStatus(StrEnum):
    """Whether the website shows a gallery.

    Display names live under `labels.gallery_status.<value>`.
    """

    ACTIVE = "active"
    INACTIVE = "inactive"


def status_label(status: str) -> "Message":
    """The status as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.gallery_status.{status}")


# -- Label keys -----------------------------------------------------------
#
# A slug's hyphens become underscores, as for categories: translation keys
# allow no hyphens, and slugs have no underscores of their own.


def gallery_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one gallery, ending in a dot."""
    return f"labels.gallery.{slug.replace('-', '_')}."


def gallery_label_key(slug: str, field: str = "name") -> str:
    """`labels.gallery.summer_trip.name`: one gallery's `name` or `description`."""
    return f"{gallery_label_prefix(slug)}{field}"


#: Fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("name", "description")
