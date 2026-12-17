"""Resolving audiences, and tracking what each recipient did.

Both are about one notification and one account, and both are the only
things that move the counters on `notifications`. Nothing here commits: the
service that owns the operation does, so a notification and its recipients
land in one transaction - one committed without its audience would exist
and reach nobody.
"""

import logging
import uuid
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundException
from app.modules.notifications.constants import DeliveryType
from app.modules.notifications.models.notification import Notification
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.notifications.repositories.notification import (
    NotificationRepository,
)
from app.modules.notifications.repositories.notification_recipient import (
    NotificationRecipientRepository,
)
from app.shared.utils.dates import utc_now

logger = logging.getLogger(__name__)


class NotificationRecipientService:
    """Builds audiences and records engagement, in the caller's transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = NotificationRecipientRepository(session)
        self.notifications = NotificationRepository(session)

    # -- Audiences --------------------------------------------------------

    async def resolve(
        self, notification: Notification, target_ids: Sequence[uuid.UUID]
    ) -> int:
        """Create the rows for a notification's audience; return how many
        accounts it reached, which becomes `total_recipients`.

        Safe to run again: the unique pair adds only whoever is missing.
        """
        match DeliveryType(notification.delivery_type):
            case DeliveryType.GLOBAL:
                await self.repository.add_all_active_users(notification.id)
            case DeliveryType.ROLE:
                await self.repository.add_users_in_roles(notification.id, target_ids)
            case DeliveryType.USER:
                await self.repository.add_users(notification.id, target_ids)

        # Counted, not summed from the inserts: a second pass skips the rows
        # that existed, so rows written is not accounts reached.
        total = await self.repository.count_for_notification(notification.id)
        await self.notifications.set_recipient_total(notification.id, total)
        if total == 0:
            logger.warning("Notification %s reached no recipients", notification.id)
        return total

    async def rebuild(
        self, notification: Notification, target_ids: Sequence[uuid.UUID]
    ) -> int:
        """Replace the audience wholesale, discarding what the previous
        recipients had read: only before publication, which the caller
        enforces."""
        await self.repository.clear_for_notification(notification.id)
        await self.notifications.reset_engagement(notification.id)
        return await self.resolve(notification, target_ids)

    # -- One account's copy -------------------------------------------------

    async def get_for_user(
        self, notification_id: uuid.UUID, user_id: uuid.UUID
    ) -> NotificationRecipient:
        """The caller's own copy of a notification on display, or a 404.

        Never a 403: that would confirm the notification exists and that
        someone else has it, which an id should not tell a stranger.

        An expired one still opens, unlike in bwin: the list offers it with
        `include_expired`, and it is the recipient's own history. Withdrawn,
        switched off or not yet published, it is not found.
        """
        recipient = await self.repository.get_for_user(notification_id, user_id)
        if recipient is None or not recipient.notification.is_on_display:
            raise NotFoundException("notification")
        return recipient

    async def mark_read(self, recipient: NotificationRecipient) -> bool:
        """Record a read; return whether it was the first.

        `read_count` moves every time. `is_read`, `read_at` and the
        notification's `total_reads` move once: `total_reads` is the read
        percentage's numerator, which a re-read must not push past 100.
        """
        moment = utc_now()
        first = not recipient.is_read
        recipient.read_count += 1
        recipient.last_viewed_at = moment
        if first:
            recipient.is_read = True
            recipient.read_at = moment
        await self.session.flush()

        if first:
            await self.notifications.adjust_counters(recipient.notification_id, reads=1)
        return first

    async def record_detail_view(self, recipient: NotificationRecipient) -> None:
        """Record an opening of the details page, counted every time on the
        notification too: coming back is worth seeing."""
        moment = utc_now()
        recipient.details_view_count += 1
        recipient.last_viewed_at = moment
        if not recipient.details_viewed:
            recipient.details_viewed = True
            recipient.details_viewed_at = moment
        await self.session.flush()
        await self.notifications.adjust_counters(
            recipient.notification_id, detail_views=1
        )

    async def mark_all_read(self, user_id: uuid.UUID) -> int:
        """Mark everything unread on display read; return how many. Each
        notification's `total_reads` moves by one per account it changed."""
        notification_ids = await self.repository.mark_all_read(user_id)
        for notification_id in notification_ids:
            await self.notifications.adjust_counters(notification_id, reads=1)
        return len(notification_ids)

    async def archive(
        self, recipient: NotificationRecipient, *, archived: bool = True
    ) -> bool:
        """Put a notification away, or take it back out; return whether
        anything changed."""
        if recipient.is_archived == archived:
            return False
        recipient.is_archived = archived
        recipient.archived_at = utc_now() if archived else None
        await self.session.flush()
        return True
