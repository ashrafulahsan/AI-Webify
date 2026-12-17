"""Data access for notifications."""

import uuid

from sqlalchemy import select, update

from app.modules.notifications.models.notification import Notification
from app.shared.repositories.base import BaseRepository


class NotificationRepository(BaseRepository[Notification]):
    model = Notification

    async def adjust_counters(
        self,
        notification_id: uuid.UUID,
        *,
        reads: int = 0,
        detail_views: int = 0,
    ) -> None:
        """Move the denormalized counters in SQL, not in Python.

        `total_reads = total_reads + 1` as one UPDATE: a global notification
        is read by many people at once, and two requests that both read the
        old value would between them record one read instead of two.
        """
        values: dict[str, object] = {}
        if reads:
            values["total_reads"] = Notification.total_reads + reads
        if detail_views:
            values["total_detail_views"] = (
                Notification.total_detail_views + detail_views
            )
        if not values:
            return

        await self.session.execute(
            update(Notification)
            .where(Notification.id == notification_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def set_recipient_total(self, notification_id: uuid.UUID, total: int) -> None:
        """Set the recipient count outright, after resolving an audience."""
        await self.session.execute(
            update(Notification)
            .where(Notification.id == notification_id)
            .values(total_recipients=total)
            .execution_options(synchronize_session=False)
        )

    async def reset_engagement(self, notification_id: uuid.UUID) -> None:
        """Zero the read counters, for an audience being rebuilt."""
        await self.session.execute(
            update(Notification)
            .where(Notification.id == notification_id)
            .values(total_reads=0, total_detail_views=0)
            .execution_options(synchronize_session=False)
        )

    async def reload(self, notification: Notification) -> Notification:
        """Load `notification` again, counters and relationships included,
        after statements that changed it behind the session's back."""
        result = await self.session.execute(
            select(Notification)
            .where(Notification.id == notification.id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()
