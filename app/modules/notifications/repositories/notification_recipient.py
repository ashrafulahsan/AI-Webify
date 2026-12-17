"""Data access for notification recipients.

The inserts are set-based on purpose, as in bwin: a global notification on a
platform with many thousand accounts is one `INSERT ... SELECT`, not as many
ORM objects held in memory and flushed one by one.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.modules.notifications.models.notification import Notification
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.roles.models.role import Role
from app.modules.users.constants import UserStatus
from app.modules.users.models.user import User
from app.modules.users.models.user_role import user_roles
from app.shared.repositories.base import BaseRepository
from app.shared.schemas.pagination import SupportsPagination
from app.shared.utils.dates import utc_now
from app.shared.utils.pagination import calculate_offset

#: Newest first, with a tiebreaker so pages are stable.
NEWEST_FIRST = (
    NotificationRecipient.created_at.desc(),
    NotificationRecipient.id.desc(),
)


def visible_now(moment: datetime) -> list[ColumnElement[bool]]:
    """A notification on display: not withdrawn, active, published."""
    return [
        Notification.deleted_at.is_(None),
        Notification.is_active.is_(True),
        or_(Notification.publish_at.is_(None), Notification.publish_at <= moment),
    ]


def not_expired(moment: datetime) -> ColumnElement[bool]:
    return or_(Notification.expires_at.is_(None), Notification.expires_at > moment)


class NotificationRecipientRepository(BaseRepository[NotificationRecipient]):
    model = NotificationRecipient

    # -- Audiences --------------------------------------------------------

    @staticmethod
    def _active_users() -> Select[Any]:
        """Accounts that can receive anything: active and not deleted. A
        pending, suspended or closed account cannot sign in to read it."""
        return select(User.id).where(
            User.status == UserStatus.ACTIVE.value, User.deleted_at.is_(None)
        )

    async def _insert_from(
        self, notification_id: uuid.UUID, user_ids: Select[Any]
    ) -> None:
        """Create a row per account `user_ids` selects, skipping anyone who
        has one already."""
        accounts = user_ids.subquery()
        statement = (
            pg_insert(NotificationRecipient)
            .from_select(
                ["notification_id", "user_id"],
                select(literal(notification_id, PgUUID(as_uuid=True)), accounts.c.id),
            )
            .on_conflict_do_nothing(constraint="uq_notification_recipients_pair")
        )
        await self.session.execute(statement)

    async def add_all_active_users(self, notification_id: uuid.UUID) -> None:
        await self._insert_from(notification_id, self._active_users())

    async def add_users_in_roles(
        self, notification_id: uuid.UUID, role_ids: Sequence[uuid.UUID]
    ) -> None:
        # DISTINCT: someone holding two of the roles is one person, and one
        # statement offering the same pair twice is more than ON CONFLICT
        # can absorb.
        query = (
            self._active_users()
            .join(user_roles, user_roles.c.user_id == User.id)
            .where(user_roles.c.role_id.in_(role_ids))
            .distinct()
        )
        await self._insert_from(notification_id, query)

    async def add_users(
        self, notification_id: uuid.UUID, user_ids: Sequence[uuid.UUID]
    ) -> None:
        await self._insert_from(
            notification_id, self._active_users().where(User.id.in_(user_ids))
        )

    async def known_role_ids(self, role_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """Which of these roles exist and are not deleted."""
        if not role_ids:
            return set()
        result = await self.session.execute(
            select(Role.id).where(Role.id.in_(role_ids), Role.deleted_at.is_(None))
        )
        return set(result.scalars().all())

    async def known_user_ids(self, user_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """Which of these accounts exist and are not deleted. An inactive one
        is known, and simply receives nothing until it is active again."""
        if not user_ids:
            return set()
        result = await self.session.execute(
            select(User.id).where(User.id.in_(user_ids), User.deleted_at.is_(None))
        )
        return set(result.scalars().all())

    async def clear_for_notification(self, notification_id: uuid.UUID) -> None:
        """Remove every row, for an audience being rebuilt."""
        await self.session.execute(
            delete(NotificationRecipient)
            .where(NotificationRecipient.notification_id == notification_id)
            .execution_options(synchronize_session=False)
        )

    async def count_for_notification(self, notification_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(NotificationRecipient)
            .where(NotificationRecipient.notification_id == notification_id)
        )
        return int(result.scalar_one())

    # -- One account's notifications ----------------------------------------

    async def get_for_user(
        self, notification_id: uuid.UUID, user_id: uuid.UUID
    ) -> NotificationRecipient | None:
        """The account's own row: the only one it may ever see."""
        result = await self.session.execute(
            select(NotificationRecipient).where(
                NotificationRecipient.notification_id == notification_id,
                NotificationRecipient.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def paginate_for_user(
        self,
        user_id: uuid.UUID,
        pagination: SupportsPagination,
        *,
        is_read: bool | None = None,
        is_archived: bool | None = False,
        include_expired: bool = False,
    ) -> tuple[list[NotificationRecipient], int]:
        """One page of an account's notifications on display, newest first.

        Joined to `notifications`: whether one is on display - active,
        published, not withdrawn - is a property of the notification.
        """
        moment = utc_now()
        conditions = [NotificationRecipient.user_id == user_id, *visible_now(moment)]
        if not include_expired:
            conditions.append(not_expired(moment))
        if is_read is not None:
            conditions.append(NotificationRecipient.is_read.is_(is_read))
        if is_archived is not None:
            conditions.append(NotificationRecipient.is_archived.is_(is_archived))

        return await self._page(conditions, pagination, join=True)

    async def count_unread(self, user_id: uuid.UUID) -> int:
        """The badge: unread, unarchived and on display, not expired."""
        moment = utc_now()
        result = await self.session.execute(
            select(func.count())
            .select_from(NotificationRecipient)
            .join(
                Notification, Notification.id == NotificationRecipient.notification_id
            )
            .where(
                NotificationRecipient.user_id == user_id,
                NotificationRecipient.is_read.is_(False),
                NotificationRecipient.is_archived.is_(False),
                *visible_now(moment),
                not_expired(moment),
            )
        )
        return int(result.scalar_one())

    async def mark_all_read(self, user_id: uuid.UUID) -> list[uuid.UUID]:
        """Mark every unread notification on display read, in one statement.

        Returns the notifications that changed, so each one's `total_reads`
        moves by exactly one, and one already read gains nothing.
        """
        moment = utc_now()
        rows = (
            await self.session.execute(
                select(NotificationRecipient.id, NotificationRecipient.notification_id)
                .join(
                    Notification,
                    Notification.id == NotificationRecipient.notification_id,
                )
                .where(
                    NotificationRecipient.user_id == user_id,
                    NotificationRecipient.is_read.is_(False),
                    *visible_now(moment),
                    not_expired(moment),
                )
            )
        ).all()
        if not rows:
            return []

        await self.session.execute(
            update(NotificationRecipient)
            .where(NotificationRecipient.id.in_([row[0] for row in rows]))
            .values(
                is_read=True,
                read_at=moment,
                last_viewed_at=moment,
                read_count=NotificationRecipient.read_count + 1,
            )
            .execution_options(synchronize_session=False)
        )
        return [row[1] for row in rows]

    async def reload(self, recipient: NotificationRecipient) -> NotificationRecipient:
        """Load the row and its notification again, after statements that
        changed them behind the session's back."""
        result = await self.session.execute(
            select(NotificationRecipient)
            .where(NotificationRecipient.id == recipient.id)
            .execution_options(populate_existing=True)
        )
        reloaded = result.scalar_one()
        await self.session.refresh(reloaded.notification)
        return reloaded

    # -- Figures ------------------------------------------------------------

    async def engagement(self, notification_id: uuid.UUID) -> dict[str, int]:
        """Read, view and archive tallies for one notification, counted from
        the rows."""
        result = await self.session.execute(
            select(
                func.count(),
                func.count().filter(NotificationRecipient.is_read.is_(True)),
                func.count().filter(NotificationRecipient.details_viewed.is_(True)),
                func.count().filter(NotificationRecipient.is_archived.is_(True)),
                func.coalesce(func.sum(NotificationRecipient.details_view_count), 0),
            )
            .select_from(NotificationRecipient)
            .where(NotificationRecipient.notification_id == notification_id)
        )
        total, read, viewers, archived, views = result.one()
        return {
            "total_recipients": int(total),
            "total_reads": int(read),
            "total_unread": int(total) - int(read),
            "unique_detail_viewers": int(viewers),
            "total_archived": int(archived),
            "total_detail_views": int(views),
        }

    async def paginate_recipients(
        self,
        notification_id: uuid.UUID,
        pagination: SupportsPagination,
        *,
        is_read: bool | None = None,
    ) -> tuple[list[NotificationRecipient], int]:
        """Who received one notification, newest first."""
        conditions = [NotificationRecipient.notification_id == notification_id]
        if is_read is not None:
            conditions.append(NotificationRecipient.is_read.is_(is_read))
        return await self._page(conditions, pagination)

    async def _page(
        self,
        conditions: list[ColumnElement[bool]],
        pagination: SupportsPagination,
        *,
        join: bool = False,
    ) -> tuple[list[NotificationRecipient], int]:
        def scoped(statement: Select[Any]) -> Select[Any]:
            if join:
                statement = statement.join(
                    Notification,
                    Notification.id == NotificationRecipient.notification_id,
                )
            return statement.where(*conditions)

        total = await self.session.execute(
            scoped(select(func.count()).select_from(NotificationRecipient))
        )
        rows = await self.session.execute(
            scoped(select(NotificationRecipient))
            .order_by(*NEWEST_FIRST)
            .offset(calculate_offset(pagination.page, pagination.page_size))
            .limit(pagination.page_size)
        )
        return list(rows.scalars().all()), int(total.scalar_one())
