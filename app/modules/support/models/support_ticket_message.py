"""One entry in a ticket's thread: a reply, a staff note, or a system line."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.support.constants import DESCRIPTION_KEY_MAX_LENGTH
from app.modules.users.models.user import User


class SupportTicketMessage(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A message on a ticket.

    Three kinds share the table, as in bwin. A **reply** is what someone
    wrote, stored as written. An **internal note** is a reply only staff
    holding `ticket.internal_note` ever see. A **system message** records a
    move between the replies ("Assigned to Rahim"); it keeps the key and
    parameters it came from, so the thread renders it in each reader's
    language, with `message` holding the English text.

    `created_at` is `clock_timestamp()` rather than the mixin's `now()`: a
    reply and the system line it causes are written in one transaction and
    must keep their order.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        nullable=False,
    )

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
        doc="The author; null for a system line nobody made.",
    )
    message: Mapped[str] = mapped_column(Text, nullable=False)
    message_key: Mapped[str | None] = mapped_column(
        String(DESCRIPTION_KEY_MAX_LENGTH),
        default=None,
        doc="A system message's translation key.",
    )
    message_params: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, default=None, doc="Its parameters, as the activity log stores them."
    )
    is_internal_note: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    is_system_message: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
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

    author: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicketMessage.user_id]
    )

    __table_args__ = (
        # A ticket's thread, oldest first.
        Index(
            "ix_support_ticket_messages_ticket_id_created_at",
            "ticket_id",
            "created_at",
        ),
    )

    @property
    def is_visible_to_requester(self) -> bool:
        return not self.is_internal_note
