"""The requester's rating of a finished ticket."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, UUIDPrimaryKeyMixin
from app.modules.support.constants import FEEDBACK_MAX_RATING, FEEDBACK_MIN_RATING


class SupportTicketFeedback(Base, UUIDPrimaryKeyMixin):
    """One rating per ticket, given once and never changed.

    The unique `ticket_id` is what makes "once" hold when two submissions
    race; the service's check only gives the friendlier refusal.
    """

    __tablename__ = "support_ticket_feedback"

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    feedback: Mapped[str | None] = mapped_column(Text, default=None)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            f"rating BETWEEN {FEEDBACK_MIN_RATING} AND {FEEDBACK_MAX_RATING}",
            name="rating_range",
        ),
    )
