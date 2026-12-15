"""Constants for the authentication module.

The messages here are translation keys: their text lives in the
`translations` table like every other string the API returns.
"""

from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

#: SHA-256 rendered as hex is always 64 characters.
TOKEN_FINGERPRINT_LENGTH = 64

USER_AGENT_MAX_LENGTH = 255
#: Long enough for IPv6, including an IPv4-mapped form.
IP_ADDRESS_MAX_LENGTH = 45

#: The scheme clients send tokens with: `Authorization: Bearer <token>`.
BEARER_SCHEME = "Bearer"

#: Returned for every failed sign-in, whatever actually went wrong. Saying
#: which half was wrong would confirm that an address is registered.
INVALID_CREDENTIALS_KEY = "auth.invalid_credentials"


class SignInPortal(StrEnum):
    """Which sign-in page a request comes from.

    Optional on a sign-in: when given, an account that belongs on the other
    page is refused (403 `WRONG_PORTAL`) once its password is proven - before
    a device slot is taken or a session opened, so a customer who types their
    password into the admin panel does not lock themselves out of the app.
    """

    #: The customer dashboard, where people build their websites: needs the
    #: customer role.
    APP = "app"
    #: The admin panel (platform staff): needs a role other than customer.
    ADMIN = "admin"


def portal_label(portal: "SignInPortal | None") -> "Message | str":
    """The sign-in page's name, translated: `labels.sign_in_portal.admin`."""
    from app.core.i18n import Message

    if portal is None:
        return ""
    return Message(f"labels.sign_in_portal.{portal.value}")


WRONG_PORTAL_KEYS = {
    SignInPortal.ADMIN: "auth.wrong_portal_admin",
    SignInPortal.APP: "auth.wrong_portal_app",
}


# -- Devices --------------------------------------------------------------

#: The header a client names its device in: a random id it made up once and
#: keeps (a browser keeps it in localStorage). Without one, the device is
#: told apart by its User-Agent instead.
DEVICE_ID_HEADER = "X-Device-Id"
DEVICE_ID_MAX_LENGTH = 100
#: The header a client describes the machine itself in: traits every browser
#: on it reports alike - operating system, screen, time zone, processor
#: threads, touch points. A browser's own id is lost with its storage (a
#: private window throws it away on closing); this is how the same machine
#: is still recognised, in any browser.
DEVICE_SIGNATURE_HEADER = "X-Device-Signature"
DEVICE_SIGNATURE_MAX_LENGTH = 200
#: A device is stored by the SHA-256 of its id - 64 hex characters - and so
#: is its signature.
DEVICE_KEY_LENGTH = 64
DEVICE_NAME_MAX_LENGTH = 100

#: Who the device rules bind: accounts that hold the customer role and no
#: other. Staff work from many machines, and are never limited. The rules
#: themselves are `CUSTOMER_DEVICE_LIMIT` and `CUSTOMER_SINGLE_SESSION`.
DEVICE_RULED_ROLE = "customer"

SIGNED_IN_ELSEWHERE_KEY = "auth.signed_in_elsewhere"
DEVICE_LIMIT_KEY = "auth.device_limit_reached"


class DeviceKind(StrEnum):
    """What a device is, as far as its User-Agent says - for its icon."""

    MOBILE = "mobile"
    DESKTOP = "desktop"


# -- Password recovery --------------------------------------------------

#: Returned for every password reset request, whether or not the account
#: exists, is suspended, or was throttled. Anything else would turn the
#: endpoint into a way of testing which addresses are registered.
RESET_REQUESTED_KEY = "auth.reset_requested"

#: How long a reset link stays usable. Short, because it is a credential
#: sitting in an inbox: long enough to notice the email and act on it, not
#: long enough to still work weeks later when the mailbox is resold or
#: restored from a backup.
PASSWORD_RESET_TTL = timedelta(hours=1)

#: Bytes of randomness behind a reset token, before URL-safe encoding. The
#: token is the only thing standing between a stranger and an account, and it
#: has to survive being guessed at.
PASSWORD_RESET_TOKEN_BYTES = 32

#: The shortest gap between two reset emails for one account. Without it, the
#: endpoint is a way to flood somebody else's inbox.
PASSWORD_RESET_COOLDOWN = timedelta(minutes=1)

#: How many links one account may be sent per hour, however they are spaced.
PASSWORD_RESET_MAX_PER_HOUR = 5

#: Digits in the one-time code emailed for a password reset.
PASSWORD_RESET_OTP_LENGTH = 6

#: How long the emailed code works. Shorter than the link: six digits can be
#: guessed at, a 32-byte token cannot.
PASSWORD_RESET_OTP_TTL = timedelta(minutes=10)

#: Wrong guesses allowed before the code stops working. With a million
#: possible codes, five guesses is a 1-in-200,000 chance.
PASSWORD_RESET_OTP_MAX_ATTEMPTS = 5

#: Returned for every failed code check, whatever went wrong.
INVALID_OTP_KEY = "auth.invalid_otp"


class ResetTokenState(StrEnum):
    """Why a reset token is not usable.

    Kept apart from the message shown to the user, which stays vague on
    purpose; this is what gets logged.
    """

    VALID = "valid"
    UNKNOWN = "unknown"
    EXPIRED = "expired"
    USED = "used"
    SUPERSEDED = "superseded"


class RevocationReason(StrEnum):
    """Why a refresh token stopped being usable.

    Recorded rather than inferred, so an audit can tell an ordinary sign-out
    from a session cut short by a suspected stolen token.
    """

    #: The user signed out of this session.
    LOGOUT = "logout"
    #: The user signed out everywhere.
    LOGOUT_ALL = "logout_all"
    #: Replaced by a newer token during a refresh.
    ROTATED = "rotated"
    #: An already-used token was presented again - see `AuthService.refresh`.
    REUSE_DETECTED = "reuse_detected"
    #: The account was suspended, deactivated or deleted.
    ACCOUNT_CLOSED = "account_closed"
    #: The password changed, so older sessions should not survive.
    PASSWORD_CHANGED = "password_changed"
    #: The user removed the device the session was on.
    DEVICE_REMOVED = "device_removed"
    #: A session from before devices were tracked, ended when the account
    #: signed in under the one-device-at-a-time rule.
    SINGLE_SESSION = "single_session"
