"""Newsletter subscription model: one address that asked to hear from the
site."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import DEFAULT_LANGUAGE
from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.subscriptions.constants import (
    MAILABLE_STATUSES,
    SUBSCRIPTION_EMAIL_MAX_LENGTH,
    SUBSCRIPTION_IP_ADDRESS_MAX_LENGTH,
    SUBSCRIPTION_LANGUAGE_MAX_LENGTH,
    SUBSCRIPTION_NAME_MAX_LENGTH,
    SUBSCRIPTION_REASON_MAX_LENGTH,
    SUBSCRIPTION_SOURCE_MAX_LENGTH,
    SUBSCRIPTION_STATUS_MAX_LENGTH,
    TOKEN_FINGERPRINT_LENGTH,
    SubscriptionStatus,
)
from app.shared.utils.dates import utc_now


class Subscription(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """One address on, or once on, the newsletter's list.

    The row outlives the relationship on purpose, as in bwin. Someone who
    unsubscribes keeps their row, set to `UNSUBSCRIBED`: throwing it away
    would let the next import put the address straight back.

    Only the confirmation token touches this table, and only as a SHA-256
    digest; it is spent once. The unsubscribe token is not stored at all: it
    is derived from the row's id (`app.modules.subscriptions.tokens`).

    `language` is the language the address signed up in, so what is later
    sent to it can be in that language. bwin had one language and no such
    column.
    """

    email: Mapped[str] = mapped_column(
        String(SUBSCRIPTION_EMAIL_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="Lower case, so one address cannot be listed twice. Unique across "
        "deleted rows too: a deleted row still holds its address.",
    )
    name: Mapped[str | None] = mapped_column(
        String(SUBSCRIPTION_NAME_MAX_LENGTH),
        default=None,
        doc="Optional. A signup box that demands a name collects fewer.",
    )
    status: Mapped[str] = mapped_column(
        String(SUBSCRIPTION_STATUS_MAX_LENGTH),
        default=SubscriptionStatus.PENDING.value,
        server_default=SubscriptionStatus.PENDING.value,
        nullable=False,
        index=True,
    )
    source: Mapped[str | None] = mapped_column(
        String(SUBSCRIPTION_SOURCE_MAX_LENGTH),
        default=None,
        index=True,
        doc="Where the signup came from: `website`, `admin`, a placement.",
    )
    language: Mapped[str] = mapped_column(
        String(SUBSCRIPTION_LANGUAGE_MAX_LENGTH),
        default=DEFAULT_LANGUAGE.value,
        server_default=DEFAULT_LANGUAGE.value,
        nullable=False,
        doc="The language to write to this address in.",
    )

    # -- Confirmation ---------------------------------------------------
    confirmation_token_hash: Mapped[str | None] = mapped_column(
        String(TOKEN_FINGERPRINT_LENGTH),
        unique=True,
        default=None,
        doc="SHA-256 of the confirmation token. Cleared once it is spent.",
    )
    confirmation_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    confirmation_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="When the last link went out: what the resend cooldown reads.",
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        default=None,
        doc="When the address proved it wanted this: the record of consent.",
    )

    # -- Leaving --------------------------------------------------------
    unsubscribed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    unsubscribe_reason: Mapped[str | None] = mapped_column(
        String(SUBSCRIPTION_REASON_MAX_LENGTH),
        default=None,
        doc="Optional, and offered rather than required.",
    )

    # -- Consent record -------------------------------------------------
    signup_ip: Mapped[str | None] = mapped_column(
        String(SUBSCRIPTION_IP_ADDRESS_MAX_LENGTH),
        default=None,
        doc="Where the last signup came from, so 'we never asked for this' "
        "can be answered.",
    )

    # -- Audit ----------------------------------------------------------
    # `SET NULL`: removing a staff account must not remove the subscribers
    # they added. Both stay null for a signup from the public form.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )

    __table_args__ = (
        # The query every send starts with: who is on the list, newest first.
        Index("ix_subscriptions_status_created_at", "status", "created_at"),
    )

    # -- Derived state --------------------------------------------------

    @property
    def is_confirmed(self) -> bool:
        return self.status == SubscriptionStatus.SUBSCRIBED

    @property
    def is_mailable(self) -> bool:
        """Whether a send may reach this address now. `PENDING` is left out:
        an address that has not confirmed is not on the list."""
        return self.deleted_at is None and self.status in MAILABLE_STATUSES

    @property
    def confirmation_expired(self) -> bool:
        return (
            self.confirmation_expires_at is not None
            and self.confirmation_expires_at <= utc_now()
        )

    def __repr__(self) -> str:
        return f"<Subscription {self.id} {self.status}>"
