"""A gallery's name as the reader sees it.

Exceptions render at once and use `gallery_name`; activity entries are
stored and rendered again for each reader, so they keep the key, through
`gallery_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.galleries.constants import gallery_label_key

if TYPE_CHECKING:
    from app.modules.galleries.models.gallery import Gallery


def gallery_name(gallery: "Gallery") -> str:
    """The gallery's name in the request language."""
    return lookup_or(gallery_label_key(gallery.slug), gallery.name) or gallery.name


def gallery_label(gallery: "Gallery") -> Message:
    """The gallery's name for a message that is stored and read again later."""
    return Message.label(gallery_label_key(gallery.slug), gallery.name)
