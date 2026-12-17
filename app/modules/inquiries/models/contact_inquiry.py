"""Contact inquiry model: one submission of a website contact form."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.inquiries.constants import (
    CLOSED_STATUSES,
    DEFAULT_INQUIRY_TYPE,
    INQUIRY_EMAIL_MAX_LENGTH,
    INQUIRY_INTEREST_MAX_LENGTH,
    INQUIRY_IP_MAX_LENGTH,
    INQUIRY_NAME_MAX_LENGTH,
    INQUIRY_PHONE_MAX_LENGTH,
    INQUIRY_STATUS_MAX_LENGTH,
    INQUIRY_TYPE_MAX_LENGTH,
    InquiryStatus,
)


class ContactInquiry(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """Someone who filled in a contact form.

    Every form on the website writes here, with `type` naming which: they ask
    the same questions, and one table makes "how many people asked about
    work last month" a query rather than a union.

    The row is personal data from someone who need not have an account, as
    in bwin. It is soft deleted, so a removal leaves a record that it
    happened, and `ip_address` and `user_agent` are kept only because they
    make abuse of a public form traceable: the rate limit counts by address.
    The visitor's words are their own, so nothing here is translated.
    """

    full_name: Mapped[str] = mapped_column(
        String(INQUIRY_NAME_MAX_LENGTH), nullable=False
    )
    email: Mapped[str] = mapped_column(
        String(INQUIRY_EMAIL_MAX_LENGTH),
        nullable=False,
        index=True,
        doc="Lower case, so the same person matches themselves.",
    )
    phone: Mapped[str] = mapped_column(
        String(INQUIRY_PHONE_MAX_LENGTH),
        nullable=False,
        index=True,
        doc="E.164, so `01712-345678` and `+8801712345678` match.",
    )
    type: Mapped[str] = mapped_column(
        String(INQUIRY_TYPE_MAX_LENGTH),
        default=DEFAULT_INQUIRY_TYPE,
        server_default=DEFAULT_INQUIRY_TYPE,
        nullable=False,
        index=True,
        doc="Which form: the last segment of its page's URL, e.g. `contact-us`.",
    )
    interested_in: Mapped[list[str]] = mapped_column(
        ARRAY(String(INQUIRY_INTEREST_MAX_LENGTH)),
        nullable=False,
        doc="One or more `InterestedIn` values; the form is a multi select.",
    )
    message: Mapped[str | None] = mapped_column(Text, default=None)

    # -- Handling ---------------------------------------------------------
    status: Mapped[str] = mapped_column(
        String(INQUIRY_STATUS_MAX_LENGTH),
        default=InquiryStatus.NEW.value,
        server_default=InquiryStatus.NEW.value,
        nullable=False,
        index=True,
    )
    notes: Mapped[str | None] = mapped_column(
        Text, default=None, doc="Internal; never returned by a public endpoint."
    )

    # -- Provenance -------------------------------------------------------
    ip_address: Mapped[str | None] = mapped_column(
        String(INQUIRY_IP_MAX_LENGTH),
        default=None,
        doc="Where the submission came from; what the rate limit counts.",
    )
    user_agent: Mapped[str | None] = mapped_column(Text, default=None)

    # -- Triage -----------------------------------------------------------
    is_read: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False, index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    read_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
        doc="Who opened it first. Every later view is in the activity log.",
    )

    # -- Audit ------------------------------------------------------------
    # No `created_by`: the form is public. `updated_by` is whoever last
    # handled it.
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )

    __table_args__ = (
        # The inbox: by status, newest first.
        Index("ix_contact_inquiries_status_created_at", "status", "created_at"),
        Index("ix_contact_inquiries_created_at", "created_at"),
        # What the rate limit reads on every public submission; without it
        # the guard against flooding the form would be a table scan.
        Index("ix_contact_inquiries_ip_address_created_at", "ip_address", "created_at"),
        # "Everyone who picked work" is `interested_in @> '{work}'`, which a
        # GIN index answers without a scan.
        Index(
            "ix_contact_inquiries_interested_in",
            "interested_in",
            postgresql_using="gin",
        ),
    )

    @property
    def is_open(self) -> bool:
        """Whether anyone still has work to do on it."""
        return self.status not in CLOSED_STATUSES

    def __repr__(self) -> str:
        return f"<ContactInquiry {self.id} {self.status}>"
