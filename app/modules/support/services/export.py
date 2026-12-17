"""The ticket queue as a CSV document."""

import csv
import io
import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.labels import category_name
from app.modules.support.constants import (
    EXPORT_ROW_LIMIT,
    TicketPriority,
    TicketStatus,
    priority_label,
    source_label,
    status_label,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.policy import TicketScope
from app.modules.support.services.ticket import SupportTicketService
from app.modules.users.models.user import User
from app.shared.services.activity_log_service import ActivityLogService


def _moment(value: datetime | None) -> str:
    return value.isoformat() if value is not None else ""


#: First characters a spreadsheet reads as the start of a formula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: str) -> str:
    """`value`, made inert for a spreadsheet.

    A subject is the customer's own text, and the file is opened by staff:
    `=HYPERLINK(...)` would run as a formula there. A leading apostrophe
    makes the spreadsheet show the text as typed.
    """
    return f"'{value}" if value.startswith(FORMULA_PREFIXES) else value


def _yes_no(value: bool) -> str:
    return Message("support.export.yes" if value else "support.export.no").render()


#: Each column: its heading, in the reader's language, and its value.
COLUMNS: list[tuple[Message, Callable[[SupportTicket], str]]] = [
    (Message("support.export.ticket_no"), lambda t: t.ticket_no),
    (Message("support.export.subject"), lambda t: t.subject),
    (Message("support.export.status"), lambda t: status_label(t.status).render()),
    (
        Message("support.export.priority"),
        lambda t: priority_label(t.priority).render(),
    ),
    (
        Message("support.export.category"),
        lambda t: category_name(t.category) if t.category is not None else "",
    ),
    (
        Message("support.export.requester"),
        lambda t: t.requester.full_name if t.requester is not None else "",
    ),
    (
        Message("support.export.requester_email"),
        lambda t: (t.requester.email or "") if t.requester is not None else "",
    ),
    (
        Message("support.export.assignee"),
        lambda t: t.assignee.full_name if t.assignee is not None else "",
    ),
    (Message("support.export.source"), lambda t: source_label(t.source).render()),
    (Message("support.export.escalated"), lambda t: _yes_no(t.is_escalated)),
    (Message("support.export.replies"), lambda t: str(t.total_replies)),
    (Message("support.export.attachments"), lambda t: str(t.attachment_count)),
    (
        Message("support.export.rating"),
        lambda t: (
            str(t.satisfaction_rating) if t.satisfaction_rating is not None else ""
        ),
    ),
    (Message("support.export.created_at"), lambda t: _moment(t.created_at)),
    (
        Message("support.export.first_response_at"),
        lambda t: _moment(t.first_response_at),
    ),
    (Message("support.export.last_reply_at"), lambda t: _moment(t.last_reply_at)),
    (Message("support.export.resolved_at"), lambda t: _moment(t.resolved_at)),
    (Message("support.export.closed_at"), lambda t: _moment(t.closed_at)),
]


class _Window:
    """One page holding the whole export."""

    page = 1
    page_size = EXPORT_ROW_LIMIT


class SupportExportService:
    """Renders a filtered queue as CSV, in the reader's language."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.tickets = SupportTicketService(session)
        self.activity = ActivityLogService(session, ActivityModule.SUPPORT)

    async def export_csv(
        self,
        *,
        actor: User,
        search: str | None = None,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        category_id: uuid.UUID | None = None,
        requester_id: uuid.UUID | None = None,
        assigned_to: uuid.UUID | None = None,
        is_escalated: bool | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> str:
        """The caller's filtered queue, newest first, at most
        `EXPORT_ROW_LIMIT` rows.

        Through the ticket service, with its scope rules, so an export never
        holds a row its requester could not have opened.
        """
        rows, total = await self.tickets.list_tickets(
            _Window(),
            actor=actor,
            search=search,
            status=status,
            priority=priority,
            category_id=category_id,
            requester_id=requester_id,
            assigned_to=assigned_to,
            is_escalated=is_escalated,
            date_from=date_from,
            date_to=date_to,
            scope=TicketScope.ALL,
            sort_by="created_at",
            sort_order=SortOrder.DESC,
        )

        buffer = io.StringIO()
        # QUOTE_ALL: a subject holding a comma, a quote or a line break
        # cannot shift the rest of its row.
        writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\n")
        writer.writerow([heading.render() for heading, _ in COLUMNS])
        for ticket in rows:
            writer.writerow([safe_cell(value(ticket)) for _, value in COLUMNS])

        await self.activity.record(
            ActivityAction.EXPORT,
            entity_type="SupportTicket",
            description=Message(
                "activity.support.exported", count=len(rows), total=total
            ),
            new_values={"exported": len(rows), "matched": total},
        )
        await self.session.commit()
        return buffer.getvalue()
