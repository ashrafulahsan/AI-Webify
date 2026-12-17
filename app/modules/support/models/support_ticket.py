"""Support ticket model: one request for help, and where it stands."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.models.category import Category
from app.modules.support.constants import (
    FEEDBACK_MAX_RATING,
    FEEDBACK_MIN_RATING,
    TERMINAL_STATUSES,
    TICKET_NO_MAX_LENGTH,
    TICKET_PRIORITY_MAX_LENGTH,
    TICKET_REASON_MAX_LENGTH,
    TICKET_SOURCE_MAX_LENGTH,
    TICKET_STATUS_MAX_LENGTH,
    TICKET_SUBJECT_MAX_LENGTH,
    TicketPriority,
    TicketSource,
    TicketStatus,
)
from app.modules.users.models.user import User


class SupportTicket(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """One ticket: bwin's, less the course it was about.

    The counters (`total_replies`, `attachment_count`) and the rating are
    copies kept on the row, so a queue can show them without a join; the
    message, attachment and feedback tables stay the record. Each counter is
    moved by SQL arithmetic, never read and written back.

    What the requester wrote is stored as written: it is not translated.
    """

    ticket_no: Mapped[str] = mapped_column(
        String(TICKET_NO_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="`TKT-2026-000001`: quoted to the requester, so never reused.",
    )
    subject: Mapped[str] = mapped_column(
        String(TICKET_SUBJECT_MAX_LENGTH), nullable=False
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)

    category_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # RESTRICT: a topic still filed against cannot vanish from under it.
        ForeignKey("categories.id", ondelete="RESTRICT"),
        default=None,
        index=True,
        doc="A category of the Support Ticket taxonomy, checked on write.",
    )
    requester_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        doc="Whom the ticket is for: who raised it, or for whom staff did.",
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        doc="Who works it. Null is the unassigned queue.",
    )

    priority: Mapped[str] = mapped_column(
        String(TICKET_PRIORITY_MAX_LENGTH),
        default=TicketPriority.MEDIUM.value,
        server_default=TicketPriority.MEDIUM.value,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(TICKET_STATUS_MAX_LENGTH),
        default=TicketStatus.OPEN.value,
        server_default=TicketStatus.OPEN.value,
        nullable=False,
    )
    source: Mapped[str] = mapped_column(
        String(TICKET_SOURCE_MAX_LENGTH),
        default=TicketSource.WEB.value,
        server_default=TicketSource.WEB.value,
        nullable=False,
    )

    # -- Timings ----------------------------------------------------------
    first_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="The desk's first reply; the response-time report reads it.",
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="The reopen window counts from here.",
    )
    last_reply_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, index=True
    )

    # -- Counters ---------------------------------------------------------
    total_replies: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Replies in the thread; notes and system lines are not counted.",
    )
    attachment_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    # -- Escalation -------------------------------------------------------
    is_escalated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )
    escalated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    escalated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    escalation_reason: Mapped[str | None] = mapped_column(
        String(TICKET_REASON_MAX_LENGTH), default=None
    )

    # -- Satisfaction -----------------------------------------------------
    satisfaction_rating: Mapped[int | None] = mapped_column(
        Integer,
        default=None,
        doc="1 to 5, copied from `support_ticket_feedback`.",
    )
    satisfaction_comment: Mapped[str | None] = mapped_column(Text, default=None)

    # -- Merging ----------------------------------------------------------
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="SET NULL"),
        default=None,
        doc="The ticket that took this one's conversation.",
    )
    merged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )

    # `selectin`: every response names the category, the requester and the
    # assignee, and a lazy load would be IO outside the async context.
    category: Mapped[Category | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicket.category_id]
    )
    requester: Mapped[User] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicket.requester_id]
    )
    assignee: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicket.assigned_to]
    )

    # The single-column lookups on `assigned_to`, `requester_id` and `status`
    # use the composite indexes below, which lead with them.
    __table_args__ = (
        CheckConstraint(
            "satisfaction_rating IS NULL OR satisfaction_rating BETWEEN "
            f"{FEEDBACK_MIN_RATING} AND {FEEDBACK_MAX_RATING}",
            name="satisfaction_rating_range",
        ),
        # An agent's queue, and the requester's own list, by status.
        Index("ix_support_tickets_assigned_to_status", "assigned_to", "status"),
        Index("ix_support_tickets_requester_id_status", "requester_id", "status"),
        # The triage view: what is open, most urgent first.
        Index("ix_support_tickets_status_priority", "status", "priority"),
        Index("ix_support_tickets_created_at", "created_at"),
    )

    # -- Derived state ----------------------------------------------------

    @property
    def is_open(self) -> bool:
        """Still being worked: neither resolved nor closed."""
        return TicketStatus(self.status) not in TERMINAL_STATUSES

    @property
    def is_closed(self) -> bool:
        return self.status == TicketStatus.CLOSED

    @property
    def is_resolved(self) -> bool:
        return self.status == TicketStatus.RESOLVED

    @property
    def is_merged(self) -> bool:
        return self.merged_into_id is not None

    @property
    def is_assigned(self) -> bool:
        return self.assigned_to is not None
