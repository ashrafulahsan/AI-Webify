"""A notification's text as the reader sees it.

Responses use `notification_text`, in the request language; activity
entries are stored and rendered again for each reader, so they keep the key,
through `notification_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.notifications.constants import notification_label_key

if TYPE_CHECKING:
    from app.modules.notifications.models.notification import Notification


def notification_text(notification: "Notification", field: str) -> str:
    """One translated field in the request language: its label, else the
    default-language column."""
    stored = getattr(notification, field)
    return lookup_or(notification_label_key(notification.id, field), stored) or stored


def notification_label(notification: "Notification") -> Message:
    """The title for a message that is stored and read again later."""
    return Message.label(notification_label_key(notification.id), notification.title)
