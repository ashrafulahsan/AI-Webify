"""Data access for newsletter subscriptions."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.modules.activity_logs.models.activity_log import ActivityLog, ActivityModule
from app.modules.subscriptions.constants import SubscriptionStatus
from app.modules.subscriptions.models.subscription import Subscription
from app.shared.repositories.base import BaseRepository


class SubscriptionRepository(BaseRepository[Subscription]):
    model = Subscription

    async def get_by_email(
        self, email: str, *, include_deleted: bool = False
    ) -> Subscription | None:
        """Find an address.

        `include_deleted` matters more here than elsewhere: `email` is unique
        across the whole table, so a deleted row still holds the address.
        Signing up again has to find that row and revive it.
        """
        return await self.get_by_field("email", email, include_deleted=include_deleted)

    async def get_by_confirmation_token(self, token_hash: str) -> Subscription | None:
        return await self.get_by_field("confirmation_token_hash", token_hash)

    async def email_holder(
        self, email: str, *, exclude_id: uuid.UUID | None = None
    ) -> Subscription | None:
        """The row holding `email`, deleted rows included, other than
        `exclude_id`."""
        conditions = [Subscription.email == email]
        if exclude_id is not None:
            conditions.append(Subscription.id != exclude_id)
        result = await self.session.execute(
            select(Subscription).where(*conditions).limit(1)
        )
        return result.scalar_one_or_none()

    async def add_pending(self, **values: Any) -> Subscription | None:
        """Insert a new address, or `None` when another request inserted it
        first.

        Two signups for one new address can arrive together (a double-clicked
        button). The unique index decides which one writes; the other gets
        `None` instead of an integrity error.
        """
        statement = (
            insert(Subscription)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[Subscription.email])
            .returning(Subscription)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def count_signups_from_address_since(
        self, ip_address: str, since: datetime, description_keys: Sequence[str]
    ) -> int:
        """Public signups from one address since `since`, whatever came of
        them.

        Read from the activity log, where every signup leaves one of
        `description_keys`, rather than from this table: a signup for an
        address already on the list writes no row here, and counting rows
        would let a caller tell such an address from the rest. The log is
        append-only, so deleting a flood of rows does not reset the count
        either.
        """
        result = await self.session.execute(
            select(func.count())
            .select_from(ActivityLog)
            .where(
                ActivityLog.module == ActivityModule.SUBSCRIPTIONS.value,
                ActivityLog.created_at >= since,
                ActivityLog.ip_address == ip_address,
                ActivityLog.description_key.in_(description_keys),
            )
        )
        return int(result.scalar_one())

    async def count_by_status(self) -> dict[str, int]:
        """Live subscriptions per status, every status listed. Counted in SQL,
        so the size of the list is known without loading it."""
        result = await self.session.execute(
            select(Subscription.status, func.count())
            .where(Subscription.deleted_at.is_(None))
            .group_by(Subscription.status)
        )
        counts = {status.value: 0 for status in SubscriptionStatus}
        counts.update({row[0]: int(row[1]) for row in result.all()})
        return counts

    async def count_by_source(self) -> dict[str, int]:
        """Live subscriptions per source; one without a source is not counted."""
        result = await self.session.execute(
            select(Subscription.source, func.count())
            .where(Subscription.deleted_at.is_(None), Subscription.source.is_not(None))
            .group_by(Subscription.source)
        )
        return {row[0]: int(row[1]) for row in result.all()}
