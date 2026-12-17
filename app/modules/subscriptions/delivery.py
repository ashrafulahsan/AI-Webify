"""How a confirmation link reaches the address that asked for it.

Webify has no mail transport yet. As in bwin, and as password recovery does
in `app.modules.auth.delivery`, delivery sits behind one small interface
with a logging implementation: a real sender only has to implement `send`,
and nothing in the service changes.

Outside production the logging sender writes the whole link to the log,
which is how a developer finishes the flow without a mailbox. In production
it logs only that a link was sent: the link is the token.
"""

import logging
from typing import Protocol

from app.core.config import settings

logger = logging.getLogger(__name__)


class ConfirmationLinkSender(Protocol):
    """Delivers a confirmation link to an address that asked to subscribe."""

    async def send(self, email: str, link: str, *, language: str) -> None:
        """Send `link` to `email`, written in `language`."""
        ...


class LoggingConfirmationLinkSender:
    """Writes the link to the log instead of sending it.

    It never raises: a delivery failure must not undo a signup that was
    otherwise accepted, or the visitor would see an error, try again, and
    meet the cooldown for something that was not their fault.
    """

    async def send(self, email: str, link: str, *, language: str) -> None:
        if settings.is_production:
            # Production logs are widely readable; the link is a credential.
            logger.info("Newsletter confirmation link sent")
            return

        logger.warning(
            "No mail transport configured. Newsletter confirmation link for "
            "%s (%s):\n  %s",
            email,
            language,
            link,
        )


#: The sender the service uses unless one is passed in.
default_sender: ConfirmationLinkSender = LoggingConfirmationLinkSender()
