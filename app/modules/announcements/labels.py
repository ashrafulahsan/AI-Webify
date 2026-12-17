"""An announcement's text as the reader sees it.

Responses use `announcement_text`, in the request language; activity entries
are stored and rendered again for each reader, so they keep the key, through
`announcement_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.announcements.constants import announcement_label_key

if TYPE_CHECKING:
    from app.modules.announcements.models.announcement import Announcement


def announcement_text(announcement: "Announcement", field: str) -> str | None:
    """One translated field in the request language: its label, else the
    default-language column."""
    stored = getattr(announcement, field)
    return lookup_or(announcement_label_key(announcement.id, field), stored) or stored


def announcement_label(announcement: "Announcement") -> Message:
    """The title for a message that is stored and read again later."""
    return Message.label(announcement_label_key(announcement.id), announcement.title)
