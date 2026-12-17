"""Data access for a ticket's thread and its history tables.

The append-only tables share a file because they share a shape: written
once by the service, read back in order for one ticket, never changed.
"""

import uuid

from sqlalchemy import update

from app.core.constants import SortOrder
from app.modules.support.models.support_ticket_activity import SupportTicketActivity
from app.modules.support.models.support_ticket_assignment import (
    SupportTicketAssignment,
)
from app.modules.support.models.support_ticket_attachment import (
    SupportTicketAttachment,
)
from app.modules.support.models.support_ticket_feedback import SupportTicketFeedback
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.models.support_ticket_status_history import (
    SupportTicketStatusHistory,
)
from app.shared.repositories.base import BaseRepository
from app.shared.repositories.filters import Filter


class SupportTicketMessageRepository(BaseRepository[SupportTicketMessage]):
    model = SupportTicketMessage
    default_sort_by = "created_at"

    async def list_for_ticket(
        self, ticket_id: uuid.UUID, *, include_internal: bool
    ) -> list[SupportTicketMessage]:
        """The thread, oldest first.

        `include_internal` has no default on purpose: forgetting it would
        show staff notes to the requester, and a required argument cannot be
        forgotten.
        """
        filters = [Filter.eq("ticket_id", ticket_id)]
        if not include_internal:
            filters.append(Filter.eq("is_internal_note", False))
        return await self.list(
            filters=filters, sort_by="created_at", sort_order=SortOrder.ASC
        )

    async def get_in_ticket(
        self, message_id: uuid.UUID, ticket_id: uuid.UUID
    ) -> SupportTicketMessage | None:
        return await self.get_by(
            Filter.eq("id", message_id), Filter.eq("ticket_id", ticket_id)
        )

    async def move_to_ticket(self, source_id: uuid.UUID, target_id: uuid.UUID) -> int:
        """Move a merged ticket's thread onto the ticket that took it over.

        Returns how many of the moved messages were replies, the number the
        target's `total_replies` grows by.
        """
        messages = await self.list(filters=[Filter.eq("ticket_id", source_id)])
        replies = sum(
            1
            for message in messages
            if not message.is_internal_note and not message.is_system_message
        )
        await self.session.execute(
            update(SupportTicketMessage)
            .where(SupportTicketMessage.ticket_id == source_id)
            .values(ticket_id=target_id)
            .execution_options(synchronize_session=False)
        )
        return replies


class SupportTicketAttachmentRepository(BaseRepository[SupportTicketAttachment]):
    model = SupportTicketAttachment
    default_sort_by = "created_at"

    async def list_for_ticket(
        self, ticket_id: uuid.UUID
    ) -> list[SupportTicketAttachment]:
        return await self.list(
            filters=[Filter.eq("ticket_id", ticket_id)],
            sort_by="created_at",
            sort_order=SortOrder.ASC,
        )

    async def count_for_ticket(self, ticket_id: uuid.UUID) -> int:
        """Live attachments only: a removed file frees its place."""
        return await self.count(filters=[Filter.eq("ticket_id", ticket_id)])

    async def move_to_ticket(self, source_id: uuid.UUID, target_id: uuid.UUID) -> int:
        """Move a merged ticket's live files; returns how many moved."""
        moved = await self.count_for_ticket(source_id)
        await self.session.execute(
            update(SupportTicketAttachment)
            .where(
                SupportTicketAttachment.ticket_id == source_id,
                SupportTicketAttachment.deleted_at.is_(None),
            )
            .values(ticket_id=target_id)
            .execution_options(synchronize_session=False)
        )
        return moved


class SupportTicketAssignmentRepository(BaseRepository[SupportTicketAssignment]):
    model = SupportTicketAssignment
    default_sort_by = "created_at"

    async def list_for_ticket(
        self, ticket_id: uuid.UUID
    ) -> list[SupportTicketAssignment]:
        """Oldest first."""
        return await self.list(
            filters=[Filter.eq("ticket_id", ticket_id)],
            sort_by="created_at",
            sort_order=SortOrder.ASC,
        )


class SupportTicketStatusHistoryRepository(BaseRepository[SupportTicketStatusHistory]):
    model = SupportTicketStatusHistory
    default_sort_by = "created_at"

    async def list_for_ticket(
        self, ticket_id: uuid.UUID
    ) -> list[SupportTicketStatusHistory]:
        """Oldest first."""
        return await self.list(
            filters=[Filter.eq("ticket_id", ticket_id)],
            sort_by="created_at",
            sort_order=SortOrder.ASC,
        )


class SupportTicketActivityRepository(BaseRepository[SupportTicketActivity]):
    model = SupportTicketActivity
    default_sort_by = "created_at"

    async def list_for_ticket(
        self, ticket_id: uuid.UUID
    ) -> list[SupportTicketActivity]:
        """Oldest first."""
        return await self.list(
            filters=[Filter.eq("ticket_id", ticket_id)],
            sort_by="created_at",
            sort_order=SortOrder.ASC,
        )


class SupportTicketFeedbackRepository(BaseRepository[SupportTicketFeedback]):
    model = SupportTicketFeedback
    default_sort_by = "created_at"

    async def get_for_ticket(
        self, ticket_id: uuid.UUID
    ) -> SupportTicketFeedback | None:
        return await self.get_by_field("ticket_id", ticket_id)
