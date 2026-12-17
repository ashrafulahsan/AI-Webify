"""What an account can do with its own notifications.

Separate from `NotificationService`, which writes announcements: this one
receives them, and the difference is the security boundary. Nothing here
takes a notification id without the caller, and every lookup goes through
the caller's own recipient row.

This layer owns the transaction and writes the activity log;
`NotificationRecipientService` underneath changes the rows and commits
nothing.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.notifications.labels import notification_label
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.notifications.repositories.notification_recipient import (
    NotificationRecipientRepository,
)
from app.modules.notifications.services.notification_recipient import (
    NotificationRecipientService,
)
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import ActivityLogService

if TYPE_CHECKING:
    from app.modules.users.models.user import User


class UserNotificationService:
    """The recipient's side of notifications."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = NotificationRecipientRepository(session)
        self.recipients = NotificationRecipientService(session)
        self.activity = ActivityLogService(session, ActivityModule.NOTIFICATIONS)

    async def list_for_user(
        self,
        user_id: uuid.UUID,
        pagination: SupportsPagination,
        *,
        is_read: bool | None = None,
        is_archived: bool | None = False,
        include_expired: bool = False,
    ) -> tuple[list[NotificationRecipient], int]:
        return await self.repository.paginate_for_user(
            user_id,
            pagination,
            is_read=is_read,
            is_archived=is_archived,
            include_expired=include_expired,
        )

    async def unread_count(self, user_id: uuid.UUID) -> int:
        return await self.repository.count_unread(user_id)

    async def open(
        self, notification_id: uuid.UUID, actor: "User", *, details_view: bool = True
    ) -> NotificationRecipient:
        """The caller's copy, recording that they saw it: a read, and with
        `details_view` an opening of the details page too."""
        recipient = await self.recipients.get_for_user(notification_id, actor.id)
        first_read = await self.recipients.mark_read(recipient)
        if details_view:
            await self.recipients.record_detail_view(recipient)

        notification = recipient.notification
        await self.activity.record(
            ActivityAction.VIEW if details_view else ActivityAction.READ,
            entity=notification,
            description=(
                Message(
                    "activity.notifications.viewed",
                    notification=notification_label(notification),
                )
                if details_view
                else Message(
                    "activity.notifications.read",
                    notification=notification_label(notification),
                )
            ),
            new_values={
                "first_read": first_read,
                "details_view": details_view,
                "read_count": recipient.read_count,
            },
        )
        await self.session.commit()
        return await self.repository.reload(recipient)

    async def mark_read(
        self, notification_id: uuid.UUID, actor: "User"
    ) -> NotificationRecipient:
        """Record a read without counting a details page view."""
        return await self.open(notification_id, actor, details_view=False)

    async def mark_all_read(self, actor: "User") -> int:
        """Mark everything on display and unread read; return how many.

        One entry in the log for the whole call rather than one per
        notification: the action was "clear my badge", and forty entries
        would bury forty other things.
        """
        marked = await self.recipients.mark_all_read(actor.id)
        if marked:
            await self.activity.record(
                ActivityAction.READ,
                entity_type="NotificationRecipient",
                entity_id=actor.id,
                description=Message("activity.notifications.all_read", count=marked),
                new_values={"marked": marked},
            )
        await self.session.commit()
        return marked

    async def archive(
        self, notification_id: uuid.UUID, actor: "User", *, archived: bool = True
    ) -> NotificationRecipient:
        """Put a notification away, or take it back out. Doing either twice
        changes nothing the second time, and logs nothing."""
        recipient = await self.recipients.get_for_user(notification_id, actor.id)
        if not await self.recipients.archive(recipient, archived=archived):
            return recipient

        notification = recipient.notification
        await self.activity.record(
            ActivityAction.ARCHIVE,
            entity=notification,
            description=Message(
                (
                    "activity.notifications.archived"
                    if archived
                    else "activity.notifications.unarchived"
                ),
                notification=notification_label(notification),
            ),
            new_values={"is_archived": archived},
        )
        await self.session.commit()
        return await self.repository.reload(recipient)
