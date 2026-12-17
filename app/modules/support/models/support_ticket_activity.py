"""One line on a ticket's timeline."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UUIDPrimaryKeyMixin
from app.modules.support.constants import (
    ACTIVITY_DESCRIPTION_MAX_LENGTH,
    ACTIVITY_TYPE_MAX_LENGTH,
    DESCRIPTION_KEY_MAX_LENGTH,
)
from app.modules.users.models.user import User


class SupportTicketActivity(Base, UUIDPrimaryKeyMixin):
    """What happened to a ticket, shown inside it. Append-only.

    The sentence is stored as the activity log stores one: the translation
    key and its parameters, which the reader's language renders again, next
    to the English text for anyone reading the table directly.

    `created_at` is `clock_timestamp()`, not the transaction's `now()`: one
    request writes several lines, and they must keep their order.
    """

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="Who did it; null for the system.",
    )
    activity_type: Mapped[str] = mapped_column(
        String(ACTIVITY_TYPE_MAX_LENGTH), nullable=False
    )
    activity_description: Mapped[str] = mapped_column(
        String(ACTIVITY_DESCRIPTION_MAX_LENGTH),
        nullable=False,
        doc="The sentence in the default language, as it read at the time.",
    )
    description_key: Mapped[str | None] = mapped_column(
        String(DESCRIPTION_KEY_MAX_LENGTH), default=None
    )
    description_params: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, default=None
    )
    #: `metadata` is reserved on declarative classes, hence the attribute
    #: name; the column keeps bwin's name.
    activity_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata", JSONB, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        nullable=False,
    )

    actor: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicketActivity.user_id]
    )

    __table_args__ = (
        Index(
            "ix_support_ticket_activities_ticket_id_created_at",
            "ticket_id",
            "created_at",
        ),
    )
