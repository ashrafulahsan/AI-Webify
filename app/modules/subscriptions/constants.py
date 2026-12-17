"""Constants and vocabulary for the newsletter.

Ported from bwin's subscriptions. A subscription is one email address that
asked to hear from the site; the table is `subscriptions`. Two decisions
shape the module, as in bwin.

**Confirmed opt-in.** Signing up does not put an address on the list: it
puts it in `PENDING` and issues a link. Only following that link makes the
address `SUBSCRIBED`. Anyone can type a stranger's address into a signup
box, and a list built without confirmation mails people who never asked.

**The public form answers everyone alike.** It never reveals whether an
address is already on the list, for the same reason the password reset
never reveals whether an account exists.
"""

from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

SUBSCRIPTION_EMAIL_MAX_LENGTH = 255
SUBSCRIPTION_NAME_MAX_LENGTH = 255
SUBSCRIPTION_STATUS_MAX_LENGTH = 20
SUBSCRIPTION_SOURCE_MAX_LENGTH = 50
SUBSCRIPTION_REASON_MAX_LENGTH = 255
SUBSCRIPTION_LANGUAGE_MAX_LENGTH = 5

#: Long enough for IPv6, including an IPv4-mapped form.
SUBSCRIPTION_IP_ADDRESS_MAX_LENGTH = 45

#: SHA-256 as hex. Only digests are stored, so a database dump gives up no
#: working confirmation link.
TOKEN_FINGERPRINT_LENGTH = 64

#: Bytes of randomness behind a confirmation token, before URL-safe encoding.
SUBSCRIPTION_TOKEN_BYTES = 32

#: Where search looks.
SUBSCRIPTION_SEARCH_FIELDS = ["email", "name"]


class SubscriptionStatus(StrEnum):
    """Where an address is in its relationship with the list.

    `PENDING` asked and has not confirmed: it is not on the list and is sent
    nothing but its own confirmation link. `SUBSCRIBED` confirmed. An
    `UNSUBSCRIBED` row is kept rather than deleted, so the next import cannot
    quietly put the address back. `BOUNCED` is mail that kept failing, kept
    out of every send. Display names live under
    `labels.subscription_status.<value>`.
    """

    PENDING = "pending"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBED = "unsubscribed"
    BOUNCED = "bounced"


#: The statuses a send may reach: one name for it, so a send, a count and a
#: filter cannot disagree about who is on the list.
MAILABLE_STATUSES: frozenset[SubscriptionStatus] = frozenset(
    {SubscriptionStatus.SUBSCRIBED}
)


class SubscriptionSource(StrEnum):
    """Where a signup came from, for the names the platform writes itself.

    Stored as free text, as in bwin: the website may name its own placements
    (`footer`, `homepage-popup`), and a signup from one nobody listed here is
    recorded, not refused.
    """

    WEBSITE = "website"
    ADMIN = "admin"


#: How long a confirmation link works. Longer than a password reset's: it
#: opens no account, and a Friday signup should not find a dead link on
#: Monday.
SUBSCRIPTION_CONFIRMATION_TTL = timedelta(days=7)

#: The shortest gap between two confirmation links to one address. Without
#: it the form is a way to flood somebody else's inbox.
SUBSCRIPTION_CONFIRMATION_COOLDOWN = timedelta(minutes=1)


class NewsletterSettingKey(StrEnum):
    """Settings this module reads, seeded by its data migration."""

    #: The website's page a confirmation link opens; the token is added as
    #: `?token=`.
    CONFIRM_PATH = "newsletter_confirm_path"
    #: The website's page the unsubscribe link in every message opens.
    UNSUBSCRIBE_PATH = "newsletter_unsubscribe_path"
    #: Signups allowed from one connection within the window; 0 turns the
    #: limit off.
    RATE_LIMIT_MAX = "newsletter_rate_limit_max"
    #: Length of the window, in minutes.
    RATE_LIMIT_WINDOW_MINUTES = "newsletter_rate_limit_window_minutes"


#: Used while the settings are missing or blank.
DEFAULT_CONFIRM_PATH = "/newsletter/confirm"
DEFAULT_UNSUBSCRIBE_PATH = "/newsletter/unsubscribe"
DEFAULT_RATE_LIMIT_MAX = 5
DEFAULT_RATE_LIMIT_WINDOW_MINUTES = 15


def humanize(value: str) -> str:
    """`"unsubscribed"` -> `"Unsubscribed"`."""
    return value.replace("_", " ").capitalize()


def status_label(status: str) -> "Message":
    """A subscription's status as the reader's language names it."""
    from app.core.i18n import Message

    return Message.label(f"labels.subscription_status.{status}", humanize(status))
