"""Notification model: one announcement, however many accounts receive it."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.media.models.media_file import MediaFile
from app.modules.notifications.constants import (
    NOTIFICATION_ENUM_MAX_LENGTH,
    NOTIFICATION_ICON_MAX_LENGTH,
    NOTIFICATION_TITLE_MAX_LENGTH,
    DeliveryType,
    NotificationPriority,
    NotificationType,
)
from app.modules.users.models.user import User
from app.shared.utils.dates import utc_now


class Notification(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """The announcement itself, written once.

    Who receives it lives in `notification_recipients`, one row per account,
    which is what makes a global notification one row here and "who has
    read this" answerable. The title, short message and details are the
    default language's; other languages are labels.

    The three counters are denormalized, as in bwin: a list wants "how many
    have seen this" on every row without a subquery. The recipient service
    is their only writer, and moves them in SQL.
    """

    title: Mapped[str] = mapped_column(
        String(NOTIFICATION_TITLE_MAX_LENGTH), nullable=False
    )
    short_message: Mapped[str] = mapped_column(
        Text, nullable=False, doc="The line shown in the notification list."
    )
    details_content: Mapped[str] = mapped_column(
        Text, nullable=False, doc="The body of the details page; may be HTML."
    )

    notification_type: Mapped[str] = mapped_column(
        String(NOTIFICATION_ENUM_MAX_LENGTH),
        default=NotificationType.ADMIN.value,
        server_default=NotificationType.ADMIN.value,
        nullable=False,
        index=True,
    )
    delivery_type: Mapped[str] = mapped_column(
        String(NOTIFICATION_ENUM_MAX_LENGTH),
        default=DeliveryType.GLOBAL.value,
        server_default=DeliveryType.GLOBAL.value,
        nullable=False,
        index=True,
    )
    target_ids: Mapped[list | None] = mapped_column(
        JSONB,
        default=None,
        doc="The roles or accounts it was aimed at, kept so the audience can "
        "be described and, before publication, rebuilt.",
    )
    priority: Mapped[str] = mapped_column(
        String(NOTIFICATION_ENUM_MAX_LENGTH),
        default=NotificationPriority.NORMAL.value,
        server_default=NotificationPriority.NORMAL.value,
        nullable=False,
        index=True,
    )

    icon: Mapped[str | None] = mapped_column(
        String(NOTIFICATION_ICON_MAX_LENGTH),
        default=None,
        doc="An icon's name, as the admin panel and website know it.",
    )
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file is deleted for good only once no live notification shows it,
        # so this clears the picture of withdrawn ones alone.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="A picture from the media library; bwin's `image_url`.",
    )
    has_details_page: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
        doc="False for a notice that says everything in its short message.",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default="true", nullable=False, index=True
    )

    publish_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        index=True,
        doc="When it becomes visible; null means at once.",
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        index=True,
        doc="When it stops being shown; null means never.",
    )

    # -- Denormalized engagement counters ---------------------------------
    total_recipients: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    total_reads: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Recipients who have read it, once each: the read percentage's "
        "numerator, which a re-read must not push past 100.",
    )
    total_detail_views: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Details pages opened, every time: how often people came back.",
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="Null for a system notification, which nobody wrote.",
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )

    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Notification.image_media_id]
    )
    author: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Notification.created_by]
    )

    __table_args__ = (
        Index("ix_notifications_created_at", "created_at"),
        # The window every recipient-side read filters on.
        Index("ix_notifications_is_active_publish_at", "is_active", "publish_at"),
    )

    # -- Derived state ------------------------------------------------------

    @property
    def is_published(self) -> bool:
        """Whether its publication moment has arrived."""
        return self.publish_at is None or self.publish_at <= utc_now()

    @property
    def is_scheduled(self) -> bool:
        return self.publish_at is not None and self.publish_at > utc_now()

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= utc_now()

    @property
    def is_on_display(self) -> bool:
        """Whether its recipients can open it: not withdrawn, switched on
        and published. Expired or not."""
        return self.deleted_at is None and self.is_active and self.is_published

    @property
    def is_visible(self) -> bool:
        """Whether a recipient's list shows it by default: on display and
        not expired."""
        return self.is_on_display and not self.is_expired

    @property
    def read_percentage(self) -> float:
        """Share of recipients who have read it, to one decimal place."""
        if not self.total_recipients:
            return 0.0
        return round(self.total_reads / self.total_recipients * 100, 1)

    def __repr__(self) -> str:
        return f"<Notification {self.id} {self.delivery_type}>"
