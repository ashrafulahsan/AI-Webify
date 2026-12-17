"""Writing what happened to a ticket.

A workflow move lands in up to three of the ticket's own tables - its
timeline, the history table for that kind of move, and its thread as a system
line - besides the platform's activity log. Collected here so the ticket
service makes one call per table, and nothing here commits: the history
lands in the caller's transaction, so it can never describe a change that
was rolled back.

Sentences are `Message`s. Each row keeps the key and its parameters, which
the reader's language renders again, and the English text beside them.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE
from app.core.i18n import Message
from app.modules.support.constants import (
    ACTIVITY_DESCRIPTION_MAX_LENGTH,
    TicketActivityType,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_activity import SupportTicketActivity
from app.modules.support.models.support_ticket_assignment import (
    SupportTicketAssignment,
)
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.models.support_ticket_status_history import (
    SupportTicketStatusHistory,
)
from app.shared.services.activity_log_service import jsonable


def english(message: Message) -> str:
    """The sentence as the default language reads it now."""
    return message.render(DEFAULT_LANGUAGE)


class TicketTimeline:
    """Writes a ticket's history into the caller's transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def activity(
        self,
        ticket: SupportTicket,
        activity_type: TicketActivityType,
        description: Message,
        *,
        actor_id: uuid.UUID | None,
        metadata: dict[str, Any] | None = None,
    ) -> SupportTicketActivity:
        """Add one line to the timeline shown inside the ticket."""
        entry = SupportTicketActivity(
            ticket_id=ticket.id,
            user_id=actor_id,
            activity_type=activity_type.value,
            activity_description=english(description)[:ACTIVITY_DESCRIPTION_MAX_LENGTH],
            description_key=description.key,
            description_params=description.to_params_json() or None,
            activity_metadata=(
                {key: jsonable(value) for key, value in metadata.items()}
                if metadata
                else None
            ),
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def status_change(
        self,
        ticket: SupportTicket,
        *,
        old_status: str | None,
        new_status: str,
        actor_id: uuid.UUID | None,
        remarks: str | None = None,
    ) -> SupportTicketStatusHistory:
        """Record a move in the status history."""
        entry = SupportTicketStatusHistory(
            ticket_id=ticket.id,
            old_status=old_status,
            new_status=new_status,
            changed_by=actor_id,
            remarks=remarks,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def assignment(
        self,
        ticket: SupportTicket,
        *,
        assigned_from: uuid.UUID | None,
        assigned_to: uuid.UUID | None,
        actor_id: uuid.UUID | None,
        reason: str | None = None,
    ) -> SupportTicketAssignment:
        """Record a handover, the first or the fifth."""
        entry = SupportTicketAssignment(
            ticket_id=ticket.id,
            assigned_from=assigned_from,
            assigned_to=assigned_to,
            reason=reason,
            created_by=actor_id,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def system_message(
        self, ticket: SupportTicket, message: Message, *, actor_id: uuid.UUID | None
    ) -> SupportTicketMessage:
        """Put a system line in the thread itself.

        For the moves a reader needs to see between the replies ("Reopened by
        Karim" only makes sense where it happened). It does not count as a
        reply: `total_replies` measures the conversation.
        """
        entry = SupportTicketMessage(
            ticket_id=ticket.id,
            user_id=actor_id,
            message=english(message),
            message_key=message.key,
            message_params=message.to_params_json() or None,
            is_internal_note=False,
            is_system_message=True,
            created_by=actor_id,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry
