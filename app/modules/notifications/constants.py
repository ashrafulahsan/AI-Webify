"""Constants and vocabulary for notifications.

Ported from bwin's notifications. A **notification** is written once, in
`notifications`; who received it lives in `notification_recipients`, one row
per account, created when it is sent. Text a reader sees is translated: a
notification's title, short message and details live in the `translations`
table under `labels.notification.<id hex>.*`, keyed by id because a
notification has no slug, and the row's columns hold the default language.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

NOTIFICATION_TITLE_MAX_LENGTH = 255
NOTIFICATION_SHORT_MESSAGE_MAX_LENGTH = 1000
#: Room for a page of text or markup, not for a document.
NOTIFICATION_DETAILS_MAX_LENGTH = 50_000
NOTIFICATION_ICON_MAX_LENGTH = 100
NOTIFICATION_ENUM_MAX_LENGTH = 50
#: How many roles or accounts one notification may name.
NOTIFICATION_MAX_TARGETS = 500

#: Where search looks: the default language's wording.
NOTIFICATION_SEARCH_FIELDS = ["title", "short_message"]


class NotificationType(StrEnum):
    """Who wrote it.

    An administrator's announcement may be edited until it is published; a
    system notification records something that happened, and is never
    written through the API. Display names live under
    `labels.notification_type.<value>`.
    """

    ADMIN = "admin"
    SYSTEM = "system"


class DeliveryType(StrEnum):
    """How the audience is chosen; `target_ids` is read against it.

    bwin's `course` delivery is not carried over: webify has no courses.
    Display names live under `labels.notification_delivery.<value>`.
    """

    #: Every active account.
    GLOBAL = "global"
    #: Active accounts holding any of the roles named.
    ROLE = "role"
    #: The active accounts named.
    USER = "user"


#: The delivery types that need `target_ids`; `global` takes none.
TARGETED_DELIVERY_TYPES: frozenset[DeliveryType] = frozenset(
    {DeliveryType.ROLE, DeliveryType.USER}
)


class NotificationPriority(StrEnum):
    """Display names live under `labels.notification_priority.<value>`."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


#: The fields whose text is translated rather than only stored on the row.
LABEL_FIELDS = ("title", "short_message", "details_content")

#: What a published notification may no longer change: it has been read, and
#: rewriting it would leave readers remembering a notice that is not on file.
#: Deactivating it, giving it an expiry or a new priority withdraws or
#: re-ranks it rather than rewrites it, so those stay open.
FROZEN_ONCE_PUBLISHED = frozenset(
    {*LABEL_FIELDS, "icon", "image_media_id", "has_details_page", "publish_at"}
)


class SystemEvent(StrEnum):
    """Notifications the platform raises for itself, through
    `NotificationManager.send_event`.

    Naming them keeps one event worded the same wherever it is raised; the
    wording lives under `notifications.events.<event>.title|short_message`,
    in every language. bwin's events were about courses and tickets; these
    are about what webify has.
    """

    ACCOUNT_CREATED = "account_created"
    PASSWORD_CHANGED = "password_changed"
    EMAIL_VERIFIED = "email_verified"
    CONTACT_INQUIRY_RECEIVED = "contact_inquiry_received"
    COMMENT_AWAITING_APPROVAL = "comment_awaiting_approval"
    POST_PUBLISHED = "post_published"


#: Each event's default priority; the call may override it.
SYSTEM_EVENT_PRIORITIES: dict[SystemEvent, NotificationPriority] = {
    SystemEvent.ACCOUNT_CREATED: NotificationPriority.NORMAL,
    SystemEvent.PASSWORD_CHANGED: NotificationPriority.HIGH,
    SystemEvent.EMAIL_VERIFIED: NotificationPriority.LOW,
    SystemEvent.CONTACT_INQUIRY_RECEIVED: NotificationPriority.NORMAL,
    SystemEvent.COMMENT_AWAITING_APPROVAL: NotificationPriority.NORMAL,
    SystemEvent.POST_PUBLISHED: NotificationPriority.LOW,
}


def event_text_key(event: SystemEvent | str, field: str) -> str:
    """`notifications.events.<event>.title` or `.short_message`."""
    return f"notifications.events.{event}.{field}"


# -- Label keys -----------------------------------------------------------


def notification_label_prefix(notification_id: uuid.UUID) -> str:
    """Prefix shared by every label of one notification, ending in a dot."""
    return f"labels.notification.{notification_id.hex}."


def notification_label_key(notification_id: uuid.UUID, field: str = "title") -> str:
    """`labels.notification.<hex id>.<field>`, for a field in `LABEL_FIELDS`."""
    return f"{notification_label_prefix(notification_id)}{field}"


def type_label(value: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.notification_type.{value}")


def delivery_label(value: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.notification_delivery.{value}")


def priority_label(value: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.notification_priority.{value}")
