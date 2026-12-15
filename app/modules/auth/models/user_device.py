"""The devices an account signs in from - what the device rules count.

A session (a refresh token) ends with a sign-out; the device it was on stays,
so "this account is used on two devices" still holds the next day. The row is
created on the first sign-in from a device and removed only when the user
removes it in Device management, which ends its sessions too.

A device is recognised by the id the client sends in `X-Device-Id` (the
website makes one up once and keeps it), stored as a SHA-256 so nothing a
client chose is kept verbatim. Without one, by its User-Agent.

That id belongs to one browser, though, and goes with its storage - a private
window throws it away on closing. So a device is also recognised by its
`signature`: the machine's traits from `X-Device-Signature`, which every
browser on it reports alike. Another browser, or another private window, on
the same machine is the same device.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.auth.constants import (
    DEVICE_KEY_LENGTH,
    DEVICE_NAME_MAX_LENGTH,
    IP_ADDRESS_MAX_LENGTH,
    USER_AGENT_MAX_LENGTH,
    DeviceKind,
)


class UserDevice(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One device an account has signed in from. `created_at` is the first
    sign-in from it."""

    user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    device_key: Mapped[str] = mapped_column(
        String(DEVICE_KEY_LENGTH),
        nullable=False,
        doc="SHA-256 of the client's device id (or of its User-Agent).",
    )
    signature: Mapped[str | None] = mapped_column(
        String(DEVICE_KEY_LENGTH),
        default=None,
        doc=(
            "SHA-256 of the machine's traits, as last reported - what other "
            "browsers on the same machine are matched by. Null for a client "
            "that sends none."
        ),
    )
    #: "Windows computer (Chrome)" - the device and the browser last used on it,
    #: worked out from the User-Agent, to recognise it by.
    name: Mapped[str] = mapped_column(String(DEVICE_NAME_MAX_LENGTH), nullable=False)
    kind: Mapped[str] = mapped_column(
        String(20),
        default=DeviceKind.DESKTOP.value,
        server_default=DeviceKind.DESKTOP.value,
        nullable=False,
    )
    #: As of the latest sign-in or renewal from it.
    user_agent: Mapped[str | None] = mapped_column(
        String(USER_AGENT_MAX_LENGTH), default=None
    )
    ip_address: Mapped[str | None] = mapped_column(
        String(IP_ADDRESS_MAX_LENGTH), default=None
    )
    last_login_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    #: The last sign-in or session renewal - roughly, last used.
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    # Leads with `user_id`, so it also serves "this account's devices". The
    # signature isn't unique: two machines built alike look the same.
    __table_args__ = (
        UniqueConstraint("user_id", "device_key"),
        Index("ix_user_devices_user_id_signature", "user_id", "signature"),
    )

    def __repr__(self) -> str:
        return f"<UserDevice {self.name} user={self.user_id}>"
