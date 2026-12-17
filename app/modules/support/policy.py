"""Who may do what to a ticket in hand: pure predicates, no database.

Ported from bwin's `support.policy`, with its student as the **requester**.
The route checks the permission and the data scope narrows the queries; what
neither can say is whether *this* ticket is the caller's to close, and that
is answered here. Kept free of IO so every rule is a unit test.
"""

from enum import StrEnum

from app.modules.permissions.constants import DataScope
from app.modules.support.constants import TERMINAL_STATUSES, TicketStatus
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.permissions import SupportPermission
from app.modules.users.models.user import User


class TicketScope(StrEnum):
    """How much of the queue a caller reaches."""

    OWN = "own"
    ASSIGNED = "assigned"
    ALL = "all"


def scope_for(user: User) -> TicketScope:
    """The widest slice of the queue this caller is entitled to.

    The scope of their `ticket.view` grant, except that `ticket.view_all`
    and `ticket.assign` open the whole queue: whoever hands tickets out must
    see them. Without `ticket.view` at all, their own tickets.
    """
    held = user.permission_codes
    if SupportPermission.VIEW_ALL in held or SupportPermission.ASSIGN in held:
        return TicketScope.ALL

    granted = user.scope_for(SupportPermission.VIEW)
    if granted is DataScope.ALL:
        return TicketScope.ALL
    if granted is DataScope.ASSIGNED:
        return TicketScope.ASSIGNED
    return TicketScope.OWN


def is_owner(user: User, ticket: SupportTicket) -> bool:
    """The ticket is theirs: raised by them, or for them."""
    return ticket.requester_id == user.id


def is_assignee(user: User, ticket: SupportTicket) -> bool:
    return ticket.assigned_to is not None and ticket.assigned_to == user.id


def is_staff(user: User) -> bool:
    """Anyone whose reach goes past their own tickets: the desk."""
    return scope_for(user) is not TicketScope.OWN


def can_view_ticket(user: User, ticket: SupportTicket) -> bool:
    scope = scope_for(user)
    if scope is TicketScope.ALL:
        return True
    if scope is TicketScope.ASSIGNED:
        return is_assignee(user, ticket) or is_owner(user, ticket)
    return is_owner(user, ticket)


def can_see_internal_notes(user: User) -> bool:
    """Only with `ticket.internal_note`: being able to reply is not enough to
    read what the desk said about a ticket among themselves."""
    return SupportPermission.INTERNAL_NOTE in user.permission_codes


def can_reply_to(user: User, ticket: SupportTicket) -> bool:
    return SupportPermission.REPLY in user.permission_codes and can_view_ticket(
        user, ticket
    )


def can_close(user: User, ticket: SupportTicket) -> bool:
    """The requester, the assignee, and whoever sees the whole queue.

    `ticket.status` alone is not enough: an agent has no business closing a
    ticket that is someone else's to work.
    """
    if not can_view_ticket(user, ticket):
        return False
    if is_owner(user, ticket) or is_assignee(user, ticket):
        return True
    return scope_for(user) is TicketScope.ALL


def can_reopen(user: User, ticket: SupportTicket) -> bool:
    """The same people as `can_close`. Whether the window has passed is the
    service's question: it needs the settings table."""
    return can_close(user, ticket)


def can_edit(user: User, ticket: SupportTicket) -> bool:
    """Staff edit a ticket's text at any point; its requester while it is
    still being worked, since rewriting an answered question makes the
    thread read wrong."""
    if is_staff(user):
        return True
    return is_owner(user, ticket) and ticket.is_open


def can_submit_feedback(user: User, ticket: SupportTicket) -> bool:
    """Only the requester, and only once the ticket is finished."""
    return is_owner(user, ticket) and TicketStatus(ticket.status) in TERMINAL_STATUSES


def can_attach_to(user: User, ticket: SupportTicket) -> bool:
    """Whoever may reply, and the desk."""
    return can_reply_to(user, ticket) or (
        is_staff(user) and can_view_ticket(user, ticket)
    )


def can_remove_attachment(
    user: User, ticket: SupportTicket, uploaded_by: object
) -> bool:
    """The desk; or the requester, for a file they attached themselves."""
    if is_staff(user):
        return True
    return is_owner(user, ticket) and uploaded_by == user.id
