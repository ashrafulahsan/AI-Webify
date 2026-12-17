"""One handover of a ticket, from one owner to the next."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UUIDPrimaryKeyMixin
from app.modules.support.constants import TICKET_REASON_MAX_LENGTH
from app.modules.users.models.user import User


class SupportTicketAssignment(Base, UUIDPrimaryKeyMixin):
    """Who had the ticket, who has it now, and why. Append-only.

    `assigned_to` null is a return to the unassigned queue.
    """

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_from: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
    )
    reason: Mapped[str | None] = mapped_column(
        String(TICKET_REASON_MAX_LENGTH), default=None
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        nullable=False,
    )

    assignee: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicketAssignment.assigned_to]
    )

    __table_args__ = (
        Index(
            "ix_support_ticket_assignments_ticket_id_created_at",
            "ticket_id",
            "created_at",
        ),
    )
