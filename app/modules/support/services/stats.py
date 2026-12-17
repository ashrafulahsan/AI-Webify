"""The support desk's statistics, all counted in the database."""

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import Message
from app.modules.categories.labels import category_name
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.support.constants import (
    TERMINAL_STATUSES,
    TicketPriority,
    TicketStatus,
    priority_label,
    status_label,
)
from app.modules.support.repositories.ticket import SupportTicketRepository
from app.modules.support.schemas.stats import (
    CategoryCount,
    CountByKey,
    TicketStatistics,
)

SECONDS_PER_HOUR = 3600


def hours(seconds: float | None) -> float | None:
    """Seconds as hours, rounded to two places for display."""
    return None if seconds is None else round(seconds / SECONDS_PER_HOUR, 2)


class SupportStatsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = SupportTicketRepository(session)
        self.categories = CategoryRepository(session)

    async def dashboard(
        self,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        assigned_to: uuid.UUID | None = None,
    ) -> TicketStatistics:
        """The whole dashboard, for the tickets raised in the window.

        `assigned_to` narrows every figure to one agent's queue, for their
        own dashboard. (bwin kept its averages desk-wide there; an agent's
        own figures are what that screen is for.)
        """
        window = {
            "date_from": date_from,
            "date_to": date_to,
            "assigned_to": assigned_to,
        }
        by_status = await self.repository.count_by_status(**window)
        by_priority = await self.repository.count_by_priority(**window)
        by_category = await self.repository.count_by_category(**window)
        response = await self.repository.average_response_seconds(**window)
        resolution = await self.repository.average_resolution_seconds(**window)

        total = sum(by_status.values())
        finished = sum(by_status[status.value] for status in TERMINAL_STATUSES)
        return TicketStatistics(
            total_tickets=total,
            # "Open" in the business sense: everything still being worked.
            open_tickets=total - finished,
            in_progress_tickets=by_status[TicketStatus.IN_PROGRESS],
            resolved_tickets=by_status[TicketStatus.RESOLVED],
            closed_tickets=by_status[TicketStatus.CLOSED],
            escalated_tickets=await self.repository.count_escalated(**window),
            unassigned_tickets=await self.repository.count_unassigned(**window),
            reopened_tickets=by_status[TicketStatus.REOPENED],
            average_response_seconds=response,
            average_response_hours=hours(response),
            average_resolution_seconds=resolution,
            average_resolution_hours=hours(resolution),
            average_satisfaction=await self.repository.average_satisfaction(**window),
            by_status=[
                CountByKey(
                    key=status.value,
                    label=status_label(status.value).render(),
                    count=by_status[status.value],
                )
                for status in TicketStatus
            ],
            by_priority=[
                CountByKey(
                    key=priority.value,
                    label=priority_label(priority.value).render(),
                    count=by_priority.get(priority.value, 0),
                )
                for priority in TicketPriority
            ],
            by_category=[
                await self._category_count(category_id, count)
                for category_id, count in by_category
            ],
        )

    async def _category_count(
        self, category_id: uuid.UUID | None, count: int
    ) -> CategoryCount:
        category = (
            await self.categories.get(category_id, include_deleted=True)
            if category_id is not None
            else None
        )
        return CategoryCount(
            category_id=category_id,
            key=category.slug if category is not None else "uncategorised",
            label=(
                category_name(category)
                if category is not None
                else Message("support.uncategorised").render()
            ),
            count=count,
        )
