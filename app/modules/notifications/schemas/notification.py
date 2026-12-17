"""Request and response schemas for notifications.

Text is written in the request language and read in the reader's: the
response schemas swap in each field's label. The rules that compare fields
with each other or with the stored row - targets against the delivery type,
the expiry against the publication - are the service's, so a partial update
is checked against what it changes.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.modules.notifications.constants import (
    LABEL_FIELDS,
    NOTIFICATION_DETAILS_MAX_LENGTH,
    NOTIFICATION_ICON_MAX_LENGTH,
    NOTIFICATION_MAX_TARGETS,
    NOTIFICATION_SHORT_MESSAGE_MAX_LENGTH,
    NOTIFICATION_TITLE_MAX_LENGTH,
    DeliveryType,
    NotificationPriority,
    delivery_label,
    notification_label_key,
    priority_label,
    type_label,
)
from app.shared.utils.dates import ensure_utc

if TYPE_CHECKING:
    from app.modules.notifications.models.notification_recipient import (
        NotificationRecipient,
    )

# -- Cleaning ---------------------------------------------------------------


def clean_title(value: str) -> str:
    title = value.strip()
    if not title:
        raise PydanticCustomError("title_blank", "The title cannot be blank.")
    return title


def clean_short_message(value: str) -> str:
    message = value.strip()
    if not message:
        # Translated through `validation.short_message_blank`.
        raise PydanticCustomError(
            "short_message_blank", "The short message cannot be blank."
        )
    return message


def blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def as_utc(value: datetime | None) -> datetime | None:
    """A time without a zone is taken as UTC, so it compares with stored
    ones."""
    return ensure_utc(value) if value is not None else None


def unique_targets(value: Any) -> Any:
    """Drop repeated ids, keeping the order given."""
    if isinstance(value, list):
        return list(dict.fromkeys(value))
    return value


# -- Requests ---------------------------------------------------------------


class NotificationCreate(BaseModel):
    """An administrator's announcement, written in the request language.

    `notification_type` is not accepted: everything sent through the API is
    an `admin` notification. A `system` one records that the platform did
    something, and letting a person file one by hand would blur the two.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Scheduled maintenance",
                "short_message": "The website will be offline on Sunday night.",
                "details_content": "<p>From 01:00 to 03:00, Dhaka time.</p>",
                "delivery_type": "role",
                "target_ids": ["8f1d6c2a-4b3e-4f5a-9c7d-1e2f3a4b5c6d"],
                "priority": "high",
                "publish_at": None,
                "expires_at": None,
            }
        }
    )

    title: str = Field(min_length=1, max_length=NOTIFICATION_TITLE_MAX_LENGTH)
    short_message: str = Field(
        min_length=1,
        max_length=NOTIFICATION_SHORT_MESSAGE_MAX_LENGTH,
        description="The line shown in the notification list.",
    )
    details_content: str | None = Field(
        default=None,
        max_length=NOTIFICATION_DETAILS_MAX_LENGTH,
        description="The body of the details page; may be HTML. Left out, "
        "the short message stands in.",
    )
    delivery_type: DeliveryType = Field(description="How the audience is chosen.")
    target_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=NOTIFICATION_MAX_TARGETS,
        description="Role ids for `role`, account ids for `user`; none for "
        "`global`.",
    )
    priority: NotificationPriority = NotificationPriority.NORMAL
    icon: str | None = Field(default=None, max_length=NOTIFICATION_ICON_MAX_LENGTH)
    image_media_id: uuid.UUID | None = Field(
        default=None, description="A picture: an image of the media library."
    )
    has_details_page: bool = True
    is_active: bool = True
    publish_at: datetime | None = Field(
        default=None, description="Leave null to publish at once."
    )
    expires_at: datetime | None = Field(
        default=None, description="Leave null never to expire."
    )

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        return clean_title(value)

    @field_validator("short_message")
    @classmethod
    def _check_short_message(cls, value: str) -> str:
        return clean_short_message(value)

    @field_validator("details_content", "icon")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)

    @field_validator("publish_at", "expires_at")
    @classmethod
    def _as_utc(cls, value: datetime | None) -> datetime | None:
        return as_utc(value)

    @field_validator("target_ids", mode="before")
    @classmethod
    def _unique_targets(cls, value: Any) -> Any:
        return unique_targets(value)


class NotificationUpdate(BaseModel):
    """Changing an announcement; only the fields sent change.

    Before publication anything may change, the audience included. After
    it, only `is_active`, `expires_at` and `priority`, which withdraw or
    re-rank it rather than rewrite it - and the wording in a language that
    has none of its own yet, which translates it. Null leaves the title,
    message, details, audience, priority and switches as they are.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=NOTIFICATION_TITLE_MAX_LENGTH
    )
    short_message: str | None = Field(
        default=None, min_length=1, max_length=NOTIFICATION_SHORT_MESSAGE_MAX_LENGTH
    )
    details_content: str | None = Field(
        default=None, max_length=NOTIFICATION_DETAILS_MAX_LENGTH
    )
    delivery_type: DeliveryType | None = None
    target_ids: list[uuid.UUID] | None = Field(
        default=None,
        max_length=NOTIFICATION_MAX_TARGETS,
        description="Replaces the audience, which is rebuilt.",
    )
    priority: NotificationPriority | None = None
    icon: str | None = Field(default=None, max_length=NOTIFICATION_ICON_MAX_LENGTH)
    image_media_id: uuid.UUID | None = None
    has_details_page: bool | None = None
    is_active: bool | None = None
    publish_at: datetime | None = None
    expires_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None

    @field_validator("short_message")
    @classmethod
    def _check_short_message(cls, value: str | None) -> str | None:
        return clean_short_message(value) if value is not None else None

    @field_validator("details_content", "icon")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)

    @field_validator("publish_at", "expires_at")
    @classmethod
    def _as_utc(cls, value: datetime | None) -> datetime | None:
        return as_utc(value)

    @field_validator("target_ids", mode="before")
    @classmethod
    def _unique_targets(cls, value: Any) -> Any:
        return unique_targets(value)


# -- Responses -------------------------------------------------------------


class NotificationAuthor(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str


class RecipientAccount(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str | None


class _LocalizedNotification(BaseModel):
    """Swaps the stored text for the reader's language, and names the enums.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    short_message: str
    notification_type: str
    type_label: str = Field(
        default="", description="The type, in the request language."
    )
    priority: str
    priority_label: str = Field(
        default="", description="The priority, in the request language."
    )

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedNotification":
        fields = type(self).model_fields
        for field in LABEL_FIELDS:
            if field in fields:
                stored = getattr(self, field)
                key = notification_label_key(self.id, field)
                setattr(self, field, lookup_or(key, stored) or stored)
        self.type_label = type_label(self.notification_type).render()
        self.priority_label = priority_label(self.priority).render()
        if "delivery_label" in fields:
            self.delivery_label = delivery_label(  # type: ignore[attr-defined]
                self.delivery_type  # type: ignore[attr-defined]
            ).render()
        return self


class NotificationSummary(_LocalizedNotification):
    """One row of the administrator's list."""

    delivery_type: str
    delivery_label: str = Field(
        default="", description="The delivery, in the request language."
    )
    icon: str | None
    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The picture's library file: title, alternative text, size."
    )
    has_details_page: bool
    is_active: bool
    publish_at: datetime | None
    expires_at: datetime | None
    is_published: bool
    is_scheduled: bool = Field(description="Its publication is still to come.")
    is_expired: bool
    total_recipients: int
    total_reads: int = Field(description="Recipients who have read it.")
    total_detail_views: int = Field(description="Openings of the details page.")
    read_percentage: float
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class NotificationRead(NotificationSummary):
    """One notification as its author edits it."""

    details_content: str
    target_ids: list[uuid.UUID] | None
    updated_by: uuid.UUID | None
    author: NotificationAuthor | None = Field(
        description="Who wrote it; null for a system notification or a "
        "deleted account."
    )


class NotificationStatistics(BaseModel):
    """How far a notification reached, counted from its recipients."""

    total_recipients: int
    total_reads: int
    total_unread: int
    total_detail_views: int
    unique_detail_viewers: int
    total_archived: int
    read_percentage: float
    detail_view_percentage: float = Field(
        description="Share of recipients who opened the details page."
    )


class NotificationDetail(BaseModel):
    """The administrator's page for one notification."""

    notification: NotificationRead
    statistics: NotificationStatistics


class RecipientSummary(BaseModel):
    """One account's copy, for the administrator's recipient list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    user: RecipientAccount | None
    is_read: bool
    read_at: datetime | None
    read_count: int
    details_viewed: bool
    details_view_count: int
    details_viewed_at: datetime | None
    last_viewed_at: datetime | None
    is_archived: bool
    archived_at: datetime | None
    delivered_at: datetime


class MyNotification(_LocalizedNotification):
    """One notification as its recipient sees it.

    Flat, as in bwin: one object per row rather than a notification inside
    a delivery record. The id is the notification's, which every
    `/my-notifications` route takes.
    """

    id: uuid.UUID = Field(description="The notification's id.")
    icon: str | None
    image: MediaPublicRead | None = Field(description="The picture, if it has one.")
    has_details_page: bool
    publish_at: datetime | None
    expires_at: datetime | None
    is_read: bool
    read_at: datetime | None
    read_count: int
    details_viewed: bool
    details_view_count: int
    details_viewed_at: datetime | None
    last_viewed_at: datetime | None
    is_archived: bool
    archived_at: datetime | None
    delivered_at: datetime
    received_at: datetime = Field(
        description="When it reached the recipient: the row's creation."
    )

    @classmethod
    def _values(cls, recipient: "NotificationRecipient") -> dict[str, Any]:
        notification = recipient.notification
        image = notification.image_media
        return {
            "id": notification.id,
            "title": notification.title,
            "short_message": notification.short_message,
            "notification_type": notification.notification_type,
            "priority": notification.priority,
            "icon": notification.icon,
            "image": MediaPublicRead.model_validate(image) if image else None,
            "has_details_page": notification.has_details_page,
            "publish_at": notification.publish_at,
            "expires_at": notification.expires_at,
            "is_read": recipient.is_read,
            "read_at": recipient.read_at,
            "read_count": recipient.read_count,
            "details_viewed": recipient.details_viewed,
            "details_view_count": recipient.details_view_count,
            "details_viewed_at": recipient.details_viewed_at,
            "last_viewed_at": recipient.last_viewed_at,
            "is_archived": recipient.is_archived,
            "archived_at": recipient.archived_at,
            "delivered_at": recipient.delivered_at,
            "received_at": recipient.created_at,
        }

    @classmethod
    def from_recipient(cls, recipient: "NotificationRecipient") -> "MyNotification":
        return cls(**cls._values(recipient))


class MyNotificationDetail(MyNotification):
    """One of your notifications opened, with its details."""

    details_content: str

    @classmethod
    def from_recipient(
        cls, recipient: "NotificationRecipient"
    ) -> "MyNotificationDetail":
        return cls(
            **cls._values(recipient),
            details_content=recipient.notification.details_content,
        )


class UnreadCount(BaseModel):
    """The badge."""

    model_config = ConfigDict(json_schema_extra={"example": {"count": 3}})

    count: int


class MarkAllReadResult(BaseModel):
    """How many notifications one call marked read."""

    marked: int
