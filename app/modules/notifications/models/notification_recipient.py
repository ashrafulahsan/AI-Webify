"""Notification recipient model: one account's copy of one notification."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.notifications.models.notification import Notification
from app.modules.users.models.user import User


class NotificationRecipient(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """What one account did with one notification.

    Created when the notification is sent rather than worked out when it is
    read, as in bwin: otherwise someone given a role in March would receive
    February's announcements, and someone who lost it would lose the record
    of what they were told.

    No `deleted_at`: a row here is the record that a person was told
    something. Withdrawing the notification soft deletes the parent, which
    takes it out of every list; the rows go only with an account or a
    notification erased for good.
    """

    notification_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("notifications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        doc="When the row was created, which is when it was sent.",
    )

    # -- Reading ----------------------------------------------------------
    is_read: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="The first read; never revised, so 'how quickly' stays answerable.",
    )
    read_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Every read, the first included.",
    )

    # -- The details page -------------------------------------------------
    details_viewed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )
    details_view_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    details_viewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, doc="The first opening."
    )
    last_viewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, doc="The latest read or opening."
    )

    # -- Archiving --------------------------------------------------------
    is_archived: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Put away from the account's list, the record kept.",
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    notification: Mapped[Notification] = relationship(
        lazy="selectin", foreign_keys=lambda: [NotificationRecipient.notification_id]
    )
    user: Mapped[User] = relationship(
        lazy="selectin", foreign_keys=lambda: [NotificationRecipient.user_id]
    )

    __table_args__ = (
        # One copy per account: a second pass over an overlapping audience
        # adds nobody twice, so `ON CONFLICT DO NOTHING` is a correct no-op.
        UniqueConstraint(
            "notification_id", "user_id", name="uq_notification_recipients_pair"
        ),
        # "My notifications, unread first" and the badge count.
        Index("ix_notification_recipients_user_id_is_read", "user_id", "is_read"),
        Index("ix_notification_recipients_created_at", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<NotificationRecipient user={self.user_id} read={self.is_read}>"
