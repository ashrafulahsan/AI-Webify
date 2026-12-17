"""The one way another module raises a notification.

Ported from bwin's `NotificationManager`. Every part of the platform that
wants to tell somebody something goes through it, which keeps an event
worded the same way wherever it is raised, and keeps the two tables' shape
in one place.

**It never commits.** The notification is written into the caller's
session and lands with whatever the caller was doing: a "password changed"
notice that outlives a rolled-back change tells of something that did not
happen. The caller commits, then calls `publish()` so this process's
catalog holds the new labels.

**It never raises into the caller.** `send` returns `None` when it cannot
write a notification, having logged why. A notification is a side effect
of something else succeeding, and failing that something because its
notice could not be written is the wrong trade. Its writes run in a
savepoint, so a failed one rolls back alone and leaves the caller's
transaction usable - which bwin's did not.

**It writes every language.** The wording is a `Message`, rendered once
per language into the notification's labels; the row's columns hold the
default language. A plain string is one language's text, stored in the
columns only.
"""

import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, Language
from app.core.i18n import Message, Text
from app.modules.notifications.constants import (
    SYSTEM_EVENT_PRIORITIES,
    TARGETED_DELIVERY_TYPES,
    DeliveryType,
    NotificationPriority,
    NotificationType,
    SystemEvent,
    event_text_key,
    notification_label_key,
)
from app.modules.notifications.models.notification import Notification
from app.modules.notifications.repositories.notification import (
    NotificationRepository,
)
from app.modules.notifications.services.notification_recipient import (
    NotificationRecipientService,
)
from app.modules.translations.services.labels import LabelWriter

logger = logging.getLogger(__name__)


def _in(language: Language, text: Text | None) -> str | None:
    if text is None:
        return None
    return text.render(language) if isinstance(text, Message) else text


class NotificationManager:
    """Raises system notifications from anywhere in the platform.

    manager = NotificationManager(session)
    await manager.send_event(
        SystemEvent.CONTACT_INQUIRY_RECEIVED,
        role_ids=[admin_role.id],
        params={"name": inquiry.name},
    )
    await session.commit()
    manager.publish()
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = NotificationRepository(session)
        self.recipients = NotificationRecipientService(session)
        self.labels = LabelWriter(session)

    async def send(
        self,
        *,
        title: Text,
        short_message: Text,
        details_content: Text | None = None,
        user_ids: Sequence[uuid.UUID] | None = None,
        role_ids: Sequence[uuid.UUID] | None = None,
        delivery_type: DeliveryType | None = None,
        notification_type: NotificationType = NotificationType.SYSTEM,
        priority: NotificationPriority = NotificationPriority.NORMAL,
        icon: str | None = None,
        image_media_id: uuid.UUID | None = None,
        has_details_page: bool = True,
        publish_at: datetime | None = None,
        expires_at: datetime | None = None,
        created_by: uuid.UUID | None = None,
    ) -> Notification | None:
        """Write a notification and resolve its audience.

        The audience follows the arguments: `user_ids` means those
        accounts, `role_ids` those roles, neither everybody. Pass
        `delivery_type` to say so rather than leave it inferred. A details
        page with nothing on it is worse than none, so without
        `details_content` the short message stands in.

        Returns the notification, or `None` if it could not be written.
        """
        delivery = delivery_type or self._infer_delivery(user_ids, role_ids)
        targets = {
            DeliveryType.USER: list(user_ids or []),
            DeliveryType.ROLE: list(role_ids or []),
        }.get(delivery, [])
        if delivery in TARGETED_DELIVERY_TYPES and not targets:
            logger.warning(
                "Not sending a %s notification with no targets: it would "
                "reach nobody.",
                delivery.value,
            )
            return None

        details = details_content if details_content is not None else short_message
        try:
            async with self.session.begin_nested():
                notification = await self.repository.create(
                    title=_in(DEFAULT_LANGUAGE, title),
                    short_message=_in(DEFAULT_LANGUAGE, short_message),
                    details_content=_in(DEFAULT_LANGUAGE, details),
                    notification_type=notification_type.value,
                    delivery_type=delivery.value,
                    target_ids=[str(target) for target in targets],
                    priority=priority.value,
                    icon=icon,
                    image_media_id=image_media_id,
                    has_details_page=has_details_page,
                    is_active=True,
                    publish_at=publish_at,
                    expires_at=expires_at,
                    created_by=created_by,
                    updated_by=created_by,
                )
                await self._write_labels(
                    notification,
                    {
                        "title": title,
                        "short_message": short_message,
                        "details_content": details,
                    },
                )
                await self.recipients.resolve(notification, targets)
        except SQLAlchemyError:
            # Logged and swallowed: see the module docstring. The savepoint
            # is gone; the caller's transaction is still theirs.
            logger.exception("Could not raise a %s notification", delivery.value)
            return None
        return notification

    async def send_event(
        self,
        event: SystemEvent,
        *,
        user_ids: Sequence[uuid.UUID] | None = None,
        role_ids: Sequence[uuid.UUID] | None = None,
        params: dict[str, Any] | None = None,
        details_content: Text | None = None,
        priority: NotificationPriority | None = None,
        **extra: Any,
    ) -> Notification | None:
        """Raise one of the platform's known events, in its standard
        wording: `notifications.events.<event>.title|short_message`, filled
        with `params`."""
        values = params or {}
        return await self.send(
            title=Message(event_text_key(event, "title"), **values),
            short_message=Message(event_text_key(event, "short_message"), **values),
            details_content=details_content,
            user_ids=user_ids,
            role_ids=role_ids,
            priority=priority or SYSTEM_EVENT_PRIORITIES[event],
            **extra,
        )

    def publish(self) -> None:
        """Apply the new labels to this process's catalog. Call after the
        caller's commit."""
        self.labels.publish()

    async def _write_labels(
        self, notification: Notification, fields: dict[str, Text]
    ) -> None:
        """Each field that is a `Message`, rendered into every language."""
        translated = {
            field: text for field, text in fields.items() if isinstance(text, Message)
        }
        if not translated:
            return
        for language in Language:
            await self.labels.write(
                language,
                {
                    notification_label_key(notification.id, field): _in(language, text)
                    for field, text in translated.items()
                },
            )

    @staticmethod
    def _infer_delivery(
        user_ids: Sequence[uuid.UUID] | None, role_ids: Sequence[uuid.UUID] | None
    ) -> DeliveryType:
        if user_ids:
            return DeliveryType.USER
        if role_ids:
            return DeliveryType.ROLE
        return DeliveryType.GLOBAL
