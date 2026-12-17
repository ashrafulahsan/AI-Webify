"""A file attached to a ticket, kept out of the public media library."""

import uuid

from sqlalchemy import BigInteger, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.support.constants import (
    ATTACHMENT_FILE_NAME_MAX_LENGTH,
    ATTACHMENT_MIME_TYPE_MAX_LENGTH,
    ATTACHMENT_PATH_MAX_LENGTH,
)
from app.modules.users.models.user import User


class SupportTicketAttachment(
    Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin
):
    """One attached file.

    Not a `media_files` row, unlike every other file on the platform. The
    library is the website's: its files are served to anyone at `/media`,
    listed to every `media.view` holder and offered by the picker. A
    customer's screenshot of their account is none of those things. So the
    bytes go under `PRIVATE_UPLOAD_DIR`, which nothing serves, and come back
    only through the download route, which checks the ticket every time.

    `file_name` is the name the file is stored under, made by the server;
    `original_name` is the uploader's, for display only.
    """

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("support_ticket_messages.id", ondelete="CASCADE"),
        default=None,
        index=True,
        doc="The reply it came with, when it came with one.",
    )
    file_name: Mapped[str] = mapped_column(
        String(ATTACHMENT_FILE_NAME_MAX_LENGTH), nullable=False
    )
    original_name: Mapped[str] = mapped_column(
        String(ATTACHMENT_FILE_NAME_MAX_LENGTH), nullable=False
    )
    file_path: Mapped[str] = mapped_column(
        String(ATTACHMENT_PATH_MAX_LENGTH),
        nullable=False,
        doc="The storage key under the private upload directory.",
    )
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(
        String(ATTACHMENT_MIME_TYPE_MAX_LENGTH), default=None
    )
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )

    uploader: Mapped[User | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [SupportTicketAttachment.uploaded_by]
    )

    __table_args__ = (
        Index(
            "ix_support_ticket_attachments_ticket_id_created_at",
            "ticket_id",
            "created_at",
        ),
    )
