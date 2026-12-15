"""How a password reset code (and link) reaches the person who asked for it.

Delivery sits behind one small interface, `ResetLinkSender`, so the service
never knows how a message travels. There is no email or SMS transport yet, so
every request goes to the log (`LoggingResetLinkSender`) until one is added -
an email sender only has to implement `send`.

The logging sender writes the whole link and code to the application log
outside production, which is how a developer completes the flow without a
mailbox. In production it deliberately logs only *that* something was sent:
an access to the log file would otherwise be an access to every account.
"""

import logging
from typing import Protocol

from app.core.config import settings
from app.modules.users.models.user import User

logger = logging.getLogger(__name__)


class ResetLinkSender(Protocol):
    """Delivers a reset code and link to a user."""

    async def send(
        self, user: User, link: str, *, via: str, otp: str | None = None
    ) -> None:
        """Send to `user`. `via` is `email` or `phone`; `otp` is the code."""
        ...


class LoggingResetLinkSender:
    """Writes the link and code to the log instead of sending them.

    It never raises: a delivery failure must not roll back a reset request
    that was otherwise accepted, or the user would see an error and try again,
    tripping the throttle for something that was not their fault.
    """

    async def send(
        self, user: User, link: str, *, via: str, otp: str | None = None
    ) -> None:
        destination = user.email if via == "email" else user.phone

        if settings.is_production:
            # Production logs are widely readable; the link is a credential.
            logger.info("Password reset sent to user %s via %s", user.id, via)
            return

        logger.warning(
            "No %s transport configured. Password reset for %s (%s):\n"
            "  code: %s\n  link: %s",
            via,
            destination,
            user.id,
            otp or "(none)",
            link,
        )


#: The sender the service uses unless one is passed in. There is no email or
#: SMS transport yet; wire one in here (behind `ResetLinkSender`) when there is.
default_sender: ResetLinkSender = LoggingResetLinkSender()
