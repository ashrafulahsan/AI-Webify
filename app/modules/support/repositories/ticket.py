"""Data access for support tickets, including the dashboard's figures.

Every figure is computed in the database: loading the tickets to count them
works on a demo and falls over on a real desk.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update

from app.modules.support.constants import (
    TERMINAL_STATUSES,
    TICKET_NO_PREFIX,
    TICKET_NO_SEQUENCE_DIGITS,
    TicketStatus,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.shared.access.enforcement import unscoped_lookup
from app.shared.repositories.base import BaseRepository


class SupportTicketRepository(BaseRepository[SupportTicket]):
    model = SupportTicket

    async def get_by_ticket_no(self, ticket_no: str) -> SupportTicket | None:
        return await self.get_by_field("ticket_no", ticket_no.strip().upper())

    @unscoped_lookup
    async def count_in_category(self, category_id: uuid.UUID) -> int:
        """Live tickets filed under a category: what keeps it in use. Every
        ticket counts, whoever is asking."""
        result = await self.session.execute(
            select(func.count())
            .select_from(SupportTicket)
            .where(
                SupportTicket.category_id == category_id,
                SupportTicket.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())

    # -- Numbering --------------------------------------------------------

    @unscoped_lookup
    async def next_ticket_no(self, year: int) -> str:
        """Reserve the next number of `year`, e.g. `TKT-2026-000042`.

        Two tickets raised at once would read the same highest number, so
        the read waits behind a transaction-scoped advisory lock keyed on the
        year, released when the transaction ends either way. Deleted tickets
        count: a number once quoted is never given out again. The unique
        index on `ticket_no` remains the last word.
        """
        prefix = f"{TICKET_NO_PREFIX}-{year}-"
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"support_ticket_no:{year}"},
        )
        # `split_part` rather than a substring offset, and compared as a
        # number, so 000010 follows 000009.
        result = await self.session.execute(
            text("""
                SELECT COALESCE(MAX(split_part(ticket_no, '-', 3)::bigint), 0)
                FROM support_tickets
                WHERE starts_with(ticket_no, :prefix)
                """),
            {"prefix": prefix},
        )
        highest = int(result.scalar_one() or 0)
        return f"{prefix}{highest + 1:0{TICKET_NO_SEQUENCE_DIGITS}d}"

    # -- Counters ---------------------------------------------------------

    async def bump_counters(
        self, ticket: SupportTicket, *, replies: int = 0, attachments: int = 0
    ) -> None:
        """Move the copied counters by SQL arithmetic, not read-and-write.

        Two replies landing at once would otherwise both read the same number
        and one increment would vanish. `GREATEST(..., 0)` keeps a counter
        from going below zero whatever happened before.
        """
        values: dict[str, Any] = {}
        if replies:
            values["total_replies"] = func.greatest(
                SupportTicket.total_replies + replies, 0
            )
        if attachments:
            values["attachment_count"] = func.greatest(
                SupportTicket.attachment_count + attachments, 0
            )
        if not values:
            return

        await self.session.execute(
            update(SupportTicket)
            .where(SupportTicket.id == ticket.id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        await self.session.refresh(ticket)

    # -- Dashboard --------------------------------------------------------

    @staticmethod
    def _window(
        date_from: datetime | None,
        date_to: datetime | None,
        assigned_to: uuid.UUID | None = None,
    ) -> list[Any]:
        conditions: list[Any] = [SupportTicket.deleted_at.is_(None)]
        if date_from is not None:
            conditions.append(SupportTicket.created_at >= date_from)
        if date_to is not None:
            conditions.append(SupportTicket.created_at <= date_to)
        if assigned_to is not None:
            conditions.append(SupportTicket.assigned_to == assigned_to)
        return conditions

    async def count_by_status(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        assigned_to: uuid.UUID | None = None,
    ) -> dict[str, int]:
        """Tickets per status, every status present."""
        result = await self.session.execute(
            select(SupportTicket.status, func.count())
            .where(*self._window(date_from, date_to, assigned_to))
            .group_by(SupportTicket.status)
        )
        counts = {status.value: 0 for status in TicketStatus}
        counts.update({row[0]: int(row[1]) for row in result.all()})
        return counts

    async def count_by_priority(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        assigned_to: uuid.UUID | None = None,
    ) -> dict[str, int]:
        result = await self.session.execute(
            select(SupportTicket.priority, func.count())
            .where(*self._window(date_from, date_to, assigned_to))
            .group_by(SupportTicket.priority)
        )
        return {row[0]: int(row[1]) for row in result.all()}

    async def count_by_category(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        assigned_to: uuid.UUID | None = None,
    ) -> list[tuple[uuid.UUID | None, int]]:
        """Tickets per category id (null: none), largest first."""
        count = func.count(SupportTicket.id)
        result = await self.session.execute(
            select(SupportTicket.category_id, count)
            .where(*self._window(date_from, date_to, assigned_to))
            .group_by(SupportTicket.category_id)
            .order_by(count.desc())
        )
        return [(row[0], int(row[1])) for row in result.all()]

    async def count_where(
        self,
        *conditions: Any,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        assigned_to: uuid.UUID | None = None,
    ) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(SupportTicket)
            .where(*self._window(date_from, date_to, assigned_to), *conditions)
        )
        return int(result.scalar_one())

    async def count_escalated(self, **window: Any) -> int:
        return await self.count_where(SupportTicket.is_escalated.is_(True), **window)

    async def count_unassigned(self, **window: Any) -> int:
        """Unfinished tickets nobody owns: the backlog to triage."""
        return await self.count_where(
            SupportTicket.assigned_to.is_(None),
            SupportTicket.status.not_in([status.value for status in TERMINAL_STATUSES]),
            **window,
        )

    async def _average(
        self, expression: Any, *conditions: Any, **window: Any
    ) -> float | None:
        result = await self.session.execute(
            select(func.avg(expression)).where(
                *self._window(
                    window.get("date_from"),
                    window.get("date_to"),
                    window.get("assigned_to"),
                ),
                *conditions,
            )
        )
        average = result.scalar_one()
        return float(average) if average is not None else None

    async def average_response_seconds(self, **window: Any) -> float | None:
        """Mean seconds from raising a ticket to the desk's first reply.

        Over answered tickets only: counting the unanswered as zero would
        make a backlog look like excellent service.
        """
        return await self._average(
            func.extract(
                "epoch", SupportTicket.first_response_at - SupportTicket.created_at
            ),
            SupportTicket.first_response_at.is_not(None),
            **window,
        )

    async def average_resolution_seconds(self, **window: Any) -> float | None:
        """Mean seconds from raising a ticket to resolving it.

        `closed_at` stands in for a ticket closed without being marked
        resolved, or the quickest journeys would drop out of the figure.
        """
        finished = func.coalesce(SupportTicket.resolved_at, SupportTicket.closed_at)
        return await self._average(
            func.extract("epoch", finished - SupportTicket.created_at),
            finished.is_not(None),
            **window,
        )

    async def average_satisfaction(self, **window: Any) -> float | None:
        return await self._average(
            SupportTicket.satisfaction_rating,
            SupportTicket.satisfaction_rating.is_not(None),
            **window,
        )
