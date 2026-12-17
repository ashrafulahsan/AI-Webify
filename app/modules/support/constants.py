"""Constants for the support desk.

Ported from bwin's support module, without its LMS concepts. bwin's tickets
were raised by a *student* about a *course* and handed to the course's
*trainer*; here anyone with an account raises one (the **requester**), there
are no courses, and whoever holds the desk's permissions works them. bwin's
`waiting_for_student` is `waiting_for_customer` here, and its
`waiting_for_trainer` (a third person the desk waits on) is `on_hold`.

A ticket is filed under an optional category of the **Support Ticket**
taxonomy, which a migration seeds under a fixed id with a few starting
topics, as the menus, lists and posts modules do.

Nothing a reader sees is stored as finished English. A timeline line and a
system message in the thread keep a translation key and its parameters next
to an English rendering, as the activity log does, and are rendered again in
the reader's language on the way out.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from app.core.i18n import Message

TICKET_NO_MAX_LENGTH = 30
TICKET_SUBJECT_MAX_LENGTH = 255
#: Ample for a problem described in full; bwin set no limit, which let one
#: request store megabytes of text.
TICKET_TEXT_MAX_LENGTH = 20_000
TICKET_REASON_MAX_LENGTH = 500
TICKET_REMARKS_MAX_LENGTH = 500
TICKET_STATUS_MAX_LENGTH = 30
TICKET_PRIORITY_MAX_LENGTH = 20
TICKET_SOURCE_MAX_LENGTH = 20
FEEDBACK_TEXT_MAX_LENGTH = 2_000

ATTACHMENT_FILE_NAME_MAX_LENGTH = 255
ATTACHMENT_PATH_MAX_LENGTH = 500
ATTACHMENT_MIME_TYPE_MAX_LENGTH = 150

ACTIVITY_TYPE_MAX_LENGTH = 50
ACTIVITY_DESCRIPTION_MAX_LENGTH = 500
DESCRIPTION_KEY_MAX_LENGTH = 150

#: `TKT-2026-000001`: the prefix, the year, and a counter that starts again
#: every year.
TICKET_NO_PREFIX = "TKT"
TICKET_NO_SEQUENCE_DIGITS = 6

FEEDBACK_MIN_RATING = 1
FEEDBACK_MAX_RATING = 5

#: The Support Ticket category type, seeded by migration under this id.
SUPPORT_CATEGORY_TYPE_ID: Final[uuid.UUID] = uuid.UUID(
    "5b8e2f4c-9d1a-4c7e-b3f6-0a2d4e6c8b1f"
)
#: Its slug, the fallback when a database has the type under another id.
SUPPORT_CATEGORY_TYPE_SLUG = "support-ticket"


class TicketStatus(StrEnum):
    """Where a ticket is in its life. Labels: `labels.ticket_status.*`."""

    OPEN = "open"
    IN_PROGRESS = "in_progress"
    #: The desk answered and waits on the requester.
    WAITING_FOR_CUSTOMER = "waiting_for_customer"
    #: The desk waits on someone else: a supplier, another team.
    ON_HOLD = "on_hold"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"
    REOPENED = "reopened"


class TicketPriority(StrEnum):
    """How urgent a ticket is. Labels: `labels.ticket_priority.*`."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TicketSource(StrEnum):
    """Where a ticket was raised from. Labels: `labels.ticket_source.*`."""

    WEB = "web"
    MOBILE = "mobile"
    #: Filed by the desk on someone's behalf.
    ADMIN = "admin"


class TicketActivityType(StrEnum):
    """One kind of line on a ticket's timeline.

    Labels: `labels.ticket_activity_type.*`.
    """

    CREATED = "ticket_created"
    STATUS_CHANGED = "status_changed"
    PRIORITY_CHANGED = "priority_changed"
    CATEGORY_CHANGED = "category_changed"
    ASSIGNED = "assigned"
    REASSIGNED = "reassigned"
    REPLY_ADDED = "reply_added"
    INTERNAL_NOTE_ADDED = "internal_note_added"
    ATTACHMENT_UPLOADED = "attachment_uploaded"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    CLOSED = "closed"
    REOPENED = "reopened"
    MERGED = "merged"
    FEEDBACK_SUBMITTED = "feedback_submitted"


#: A ticket in one of these is finished: resolved, or closed for good.
TERMINAL_STATUSES: frozenset[TicketStatus] = frozenset(
    {TicketStatus.RESOLVED, TicketStatus.CLOSED}
)

#: Statuses a ticket may still be worked from.
ACTIVE_STATUSES: frozenset[TicketStatus] = frozenset(TicketStatus) - TERMINAL_STATUSES

#: The working statuses, each reachable from the others.
_WORKING = frozenset(
    {
        TicketStatus.IN_PROGRESS,
        TicketStatus.WAITING_FOR_CUSTOMER,
        TicketStatus.ON_HOLD,
        TicketStatus.ESCALATED,
        TicketStatus.RESOLVED,
        TicketStatus.CLOSED,
    }
)

#: Which statuses each status may move to, as in bwin.
#:
#: A ticket never goes back to `open`: `reopened` keeps "never touched"
#: apart from "came back" in the reports. `closed` is left only by a reopen,
#: inside the window the settings table sets.
STATUS_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.OPEN: _WORKING,
    TicketStatus.IN_PROGRESS: _WORKING - {TicketStatus.IN_PROGRESS},
    TicketStatus.WAITING_FOR_CUSTOMER: _WORKING - {TicketStatus.WAITING_FOR_CUSTOMER},
    TicketStatus.ON_HOLD: _WORKING - {TicketStatus.ON_HOLD},
    TicketStatus.ESCALATED: _WORKING - {TicketStatus.ESCALATED},
    TicketStatus.RESOLVED: frozenset({TicketStatus.CLOSED, TicketStatus.REOPENED}),
    TicketStatus.CLOSED: frozenset({TicketStatus.REOPENED}),
    TicketStatus.REOPENED: _WORKING,
}


def can_transition(current: TicketStatus | str, target: TicketStatus | str) -> bool:
    """Whether `current -> target` is a move the lifecycle allows.

    Staying where it is counts as allowed, so a repeated request is a no-op.
    """
    current_status = TicketStatus(current)
    target_status = TicketStatus(target)
    if current_status is target_status:
        return True
    return target_status in STATUS_TRANSITIONS[current_status]


TICKET_SEARCH_FIELDS = ("ticket_no", "subject", "description")


class SupportSettingKey(StrEnum):
    """The settings this module reads, seeded by its migration in the
    `support` group."""

    #: Days after closing during which a ticket may still be reopened: 0
    #: never, a negative number without a limit.
    REOPEN_WINDOW_DAYS = "support_ticket_reopen_days"
    #: The largest attachment, in megabytes.
    MAX_UPLOAD_MB = "support_ticket_max_upload_mb"
    #: Comma separated extensions an attachment may have.
    ALLOWED_EXTENSIONS = "support_ticket_allowed_extensions"
    #: How many attachments one ticket may hold.
    MAX_ATTACHMENTS_PER_TICKET = "support_ticket_max_attachments"


DEFAULT_REOPEN_WINDOW_DAYS = 7
DEFAULT_MAX_UPLOAD_MB = 10
DEFAULT_MAX_ATTACHMENTS_PER_TICKET = 20
#: bwin's list less `.zip` and `.log`: an attachment's first bytes are checked
#: against its extension (`app.modules.media.formats`), which knows neither.
DEFAULT_ALLOWED_EXTENSIONS = (
    ".jpg,.jpeg,.png,.webp,.gif,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt"
)

#: Where attachments are written, under `PRIVATE_UPLOAD_DIR`: one folder per
#: ticket.
ATTACHMENT_SUBDIRECTORY = "support_tickets"

#: The most rows one CSV export holds.
EXPORT_ROW_LIMIT = 10_000


def humanize(value: str) -> str:
    """`waiting_for_customer` -> `Waiting for customer`, a label's fallback."""
    return value.replace("_", " ").capitalize()


def status_label(status: str) -> "Message":
    """A status's name in the reader's language."""
    from app.core.i18n import Message

    return Message.label(f"labels.ticket_status.{status}", humanize(status))


def priority_label(priority: str) -> "Message":
    from app.core.i18n import Message

    return Message.label(f"labels.ticket_priority.{priority}", humanize(priority))


def source_label(source: str) -> "Message":
    from app.core.i18n import Message

    return Message.label(f"labels.ticket_source.{source}", humanize(source))


def activity_type_label(activity_type: str) -> "Message":
    from app.core.i18n import Message

    return Message.label(
        f"labels.ticket_activity_type.{activity_type}", humanize(activity_type)
    )
