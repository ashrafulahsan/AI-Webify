"""The unsubscribe token, and why it is derived rather than stored.

Ported from bwin. Every message sent to the list carries an unsubscribe
link, so whatever composes that message needs the token at send time,
perhaps years after the signup. A random token hashed into the row cannot
give it back, and storing it in the clear would make a leaked table a list
of working links.

So the token is not stored. It is an HMAC of the subscription's id under the
application secret: the sender recomputes it whenever it needs one, nobody
can guess it without the secret, and checking it is a recomputation rather
than a lookup.

Rotating `SECRET_KEY` voids every outstanding unsubscribe link, as it voids
every issued access token.
"""

import hashlib
import hmac
import uuid

from app.core.config import settings

#: Separates the id from its signature inside one token.
_SEPARATOR = "."

#: Domain separation: without it, a signature minted here would be valid
#: anywhere else the same secret signs a bare UUID.
_PURPOSE = "newsletter-unsubscribe"


def _signature(subscription_id: uuid.UUID) -> str:
    return hmac.new(
        settings.secret_key.get_secret_value().encode("utf-8"),
        f"{_PURPOSE}:{subscription_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


def build_unsubscribe_token(subscription_id: uuid.UUID) -> str:
    """The token for one subscription's unsubscribe link: its id and a hex
    signature joined by a dot, safe in a URL."""
    return f"{subscription_id}{_SEPARATOR}{_signature(subscription_id)}"


def parse_unsubscribe_token(token: str) -> uuid.UUID | None:
    """The subscription a token belongs to, or `None` if it is not genuine.

    Anything malformed is `None` rather than an exception: this reads
    whatever arrives from a link, and a truncated link is a bad request.
    """
    raw_id, separator, signature = token.strip().partition(_SEPARATOR)
    if not separator or not signature:
        return None

    try:
        subscription_id = uuid.UUID(raw_id)
    except ValueError:
        return None

    # Constant time: `==` would leak how much of a forged signature was right.
    if not hmac.compare_digest(signature, _signature(subscription_id)):
        return None

    return subscription_id
