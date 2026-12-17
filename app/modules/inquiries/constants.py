"""Constants and vocabulary for website contact inquiries.

Ported from bwin's inquiries. Every contact form on the website writes to
one table, `contact_inquiries`; `type` says which form it was. The form's
options and the handling states are enums, and their wording lives in the
`translations` table (`labels.inquiry_interest.*`, `labels.inquiry_status.*`)
rather than in the code, as bwin had it.
"""

from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.i18n import Message

INQUIRY_NAME_MAX_LENGTH = 255
INQUIRY_EMAIL_MAX_LENGTH = 255
INQUIRY_PHONE_MAX_LENGTH = 50
INQUIRY_INTEREST_MAX_LENGTH = 100
INQUIRY_STATUS_MAX_LENGTH = 50
INQUIRY_IP_MAX_LENGTH = 100
INQUIRY_TYPE_MAX_LENGTH = 100
#: A message is a visitor's own words: room for a long one, not for a dump.
INQUIRY_MESSAGE_MAX_LENGTH = 5000
INQUIRY_NOTES_MAX_LENGTH = 5000

#: Which form a submission came from: the last segment of the page's URL,
#: e.g. `contact-us` or `hire-me`. Free text checked as a slug rather than
#: an enum, so a new form on a new page needs no backend change.
INQUIRY_TYPE_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"

#: Given to a submission that names no form.
DEFAULT_INQUIRY_TYPE = "contact-us"

#: How much of a submitted user agent is kept. The tail of a browser's string
#: carries nothing an operator reads.
INQUIRY_USER_AGENT_MAX_LENGTH = 255

#: Where search looks.
INQUIRY_SEARCH_FIELDS = ["full_name", "email", "phone"]

#: How long after a submission an identical one is taken as the same: long
#: enough to absorb a double-clicked button, short enough that writing in
#: twice in an afternoon makes two inquiries.
DUPLICATE_WINDOW = timedelta(minutes=5)


class InterestedIn(StrEnum):
    """What the visitor says they are writing about: the form's options.

    bwin's options named its own services; these suit a personal website.
    Stored as text, so adding one is a deploy rather than a migration, and
    checked against this list on the way in, so the "interested in" counts
    stay meaningful. Display names live under `labels.inquiry_interest.*`.
    """

    WORK = "work"
    COLLABORATION = "collaboration"
    GENERAL_QUESTION = "general_question"
    NOT_SURE_YET = "not_sure_yet"


class InquiryStatus(StrEnum):
    """Where an inquiry has got to.

    Display names live under `labels.inquiry_status.<value>`.
    """

    NEW = "new"
    CONTACTED = "contacted"
    IN_PROGRESS = "in_progress"
    CONVERTED = "converted"
    CLOSED = "closed"
    SPAM = "spam"


#: Statuses that mean nobody is working the inquiry any more: left out of the
#: `open` count and by `?open_only=true`.
CLOSED_STATUSES: frozenset[InquiryStatus] = frozenset(
    {InquiryStatus.CONVERTED, InquiryStatus.CLOSED, InquiryStatus.SPAM}
)


class InquirySettingKey(StrEnum):
    """Settings this module reads, seeded by its data migration."""

    #: Submissions allowed from one address within the window; 0 turns the
    #: limit off.
    RATE_LIMIT_MAX = "contact_inquiry_rate_limit_max"
    #: Length of the window, in minutes.
    RATE_LIMIT_WINDOW_MINUTES = "contact_inquiry_rate_limit_window_minutes"


#: Used while the settings are missing. Five in fifteen minutes is generous
#: for a person and stingy for a script.
DEFAULT_RATE_LIMIT_MAX = 5
DEFAULT_RATE_LIMIT_WINDOW_MINUTES = 15


def humanize(value: str) -> str:
    """`"not_sure_yet"` -> `"Not sure yet"`."""
    return value.replace("_", " ").capitalize()


def status_label(status: str) -> "Message":
    """An inquiry's status as the reader's language names it."""
    from app.core.i18n import Message

    return Message.label(f"labels.inquiry_status.{status}", humanize(status))


def interest_label(interest: str) -> "Message":
    """One of the form's options as the reader's language names it.

    A stored value whose option was since renamed or removed still reads as
    words rather than as a key, as in bwin.
    """
    from app.core.i18n import Message

    return Message.label(f"labels.inquiry_interest.{interest}", humanize(interest))
