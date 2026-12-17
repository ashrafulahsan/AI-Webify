"""Who may do what to a ticket, and where a ticket may go next.

The policy answers what neither the route's permission nor the data scope
can: whether *this* ticket is the caller's to close, reopen, rate or edit.
The lifecycle is bwin's: a ticket never goes back to `open`, and `closed` is
left only by a reopen.
"""

import uuid

import pytest

from app.core.i18n import Message
from app.modules.permissions.constants import DataScope
from app.modules.support import policy
from app.modules.support.constants import (
    ACTIVE_STATUSES,
    STATUS_TRANSITIONS,
    TERMINAL_STATUSES,
    TicketStatus,
    activity_type_label,
    can_transition,
    humanize,
    priority_label,
    source_label,
    status_label,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.policy import TicketScope
from tests.unit.factories import make_role, make_user

OWN = DataScope.OWN

CUSTOMER = make_user(
    make_role(
        "customer",
        level=10,
        grants={"ticket.view": OWN, "ticket.create": OWN, "ticket.reply": OWN},
    )
)
#: Works the tickets handed to them, no more.
AGENT = make_user(
    make_role(
        "agent",
        level=40,
        grants={
            "ticket.view": DataScope.ASSIGNED,
            "ticket.reply": DataScope.ALL,
            "ticket.status": DataScope.ALL,
        },
    )
)
#: Runs the desk.
DESK = make_user(
    make_role(
        "support",
        level=60,
        grants=[
            "ticket.view",
            "ticket.view_all",
            "ticket.reply",
            "ticket.assign",
            "ticket.internal_note",
        ],
    )
)
#: Hands tickets out: sees the whole queue through `ticket.assign` alone.
DISPATCHER = make_user(make_role("dispatcher", grants=["ticket.assign"]))
NOBODY = make_user()


def make_ticket(**values) -> SupportTicket:
    return SupportTicket(
        id=values.pop("id", uuid.uuid4()),
        ticket_no=values.pop("ticket_no", "TKT-2026-000001"),
        subject=values.pop("subject", "Cannot sign in"),
        description=values.pop("description", "The page keeps reloading."),
        requester_id=values.pop("requester_id", CUSTOMER.id),
        status=values.pop("status", TicketStatus.OPEN.value),
        priority=values.pop("priority", "medium"),
        source=values.pop("source", "web"),
        **values,
    )


# -- Reach -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user", "scope"),
    [
        (CUSTOMER, TicketScope.OWN),
        (AGENT, TicketScope.ASSIGNED),
        (DESK, TicketScope.ALL),
        (DISPATCHER, TicketScope.ALL),
        (NOBODY, TicketScope.OWN),
    ],
)
def test_the_scope_follows_the_widest_grant(user, scope) -> None:
    assert policy.scope_for(user) is scope


def test_view_all_opens_the_queue_whatever_the_view_grant() -> None:
    narrowed = make_user(
        make_role(grants={"ticket.view": OWN, "ticket.view_all": DataScope.ALL})
    )

    assert policy.scope_for(narrowed) is TicketScope.ALL


def test_a_requester_sees_only_their_own_tickets() -> None:
    assert policy.can_view_ticket(CUSTOMER, make_ticket())
    assert not policy.can_view_ticket(CUSTOMER, make_ticket(requester_id=uuid.uuid4()))


def test_an_agent_sees_their_assigned_and_their_own_tickets() -> None:
    elsewhere = uuid.uuid4()

    assert policy.can_view_ticket(
        AGENT, make_ticket(requester_id=elsewhere, assigned_to=AGENT.id)
    )
    assert policy.can_view_ticket(AGENT, make_ticket(requester_id=AGENT.id))
    assert not policy.can_view_ticket(AGENT, make_ticket(requester_id=elsewhere))


def test_the_desk_sees_every_ticket() -> None:
    assert policy.can_view_ticket(DESK, make_ticket(requester_id=uuid.uuid4()))


def test_only_those_reaching_past_their_own_are_staff() -> None:
    assert policy.is_staff(DESK)
    assert policy.is_staff(AGENT)
    assert not policy.is_staff(CUSTOMER)
    assert not policy.is_staff(NOBODY)


def test_an_unassigned_ticket_has_no_assignee() -> None:
    assert not policy.is_assignee(AGENT, make_ticket())


# -- Conversation ------------------------------------------------------------


def test_internal_notes_need_their_own_permission() -> None:
    assert policy.can_see_internal_notes(DESK)
    assert not policy.can_see_internal_notes(AGENT)
    assert not policy.can_see_internal_notes(CUSTOMER)


def test_a_reply_needs_the_permission_and_the_ticket_in_reach() -> None:
    mine = make_ticket()
    theirs = make_ticket(requester_id=uuid.uuid4())

    assert policy.can_reply_to(CUSTOMER, mine)
    assert not policy.can_reply_to(CUSTOMER, theirs)
    assert not policy.can_reply_to(DISPATCHER, theirs)


def test_an_internal_note_is_hidden_from_the_requester() -> None:
    note = SupportTicketMessage(message="Refund approved.", is_internal_note=True)
    reply = SupportTicketMessage(message="We are on it.", is_internal_note=False)

    assert not note.is_visible_to_requester
    assert reply.is_visible_to_requester


# -- Closing, reopening ------------------------------------------------------


def test_the_requester_closes_their_own_ticket() -> None:
    assert policy.can_close(CUSTOMER, make_ticket())


def test_the_assignee_closes_the_ticket_they_work() -> None:
    ticket = make_ticket(requester_id=uuid.uuid4(), assigned_to=AGENT.id)

    assert policy.can_close(AGENT, ticket)
    assert policy.can_reopen(AGENT, ticket)


def test_an_agent_cannot_close_a_colleagues_ticket() -> None:
    """Even holding `ticket.status`: the ticket is someone else's to work."""
    reachable = make_user(
        make_role(grants={"ticket.view": DataScope.ALL, "ticket.status": DataScope.ALL})
    )
    ticket = make_ticket(requester_id=uuid.uuid4(), assigned_to=uuid.uuid4())

    # The whole queue in reach means the whole desk: allowed.
    assert policy.can_close(reachable, ticket)
    assert not policy.can_close(AGENT, ticket)


def test_nobody_closes_a_ticket_out_of_reach() -> None:
    assert not policy.can_close(CUSTOMER, make_ticket(requester_id=uuid.uuid4()))


# -- Editing, rating, files --------------------------------------------------


def test_the_requester_edits_only_while_the_ticket_is_worked() -> None:
    assert policy.can_edit(CUSTOMER, make_ticket())
    assert not policy.can_edit(CUSTOMER, make_ticket(status="resolved"))
    assert not policy.can_edit(CUSTOMER, make_ticket(requester_id=uuid.uuid4()))


def test_staff_edit_at_any_point() -> None:
    assert policy.can_edit(DESK, make_ticket(status="closed"))


@pytest.mark.parametrize("status", ["resolved", "closed"])
def test_the_requester_rates_a_finished_ticket(status: str) -> None:
    assert policy.can_submit_feedback(CUSTOMER, make_ticket(status=status))


def test_a_ticket_still_worked_cannot_be_rated() -> None:
    assert not policy.can_submit_feedback(CUSTOMER, make_ticket(status="in_progress"))


def test_only_the_requester_rates() -> None:
    assert not policy.can_submit_feedback(DESK, make_ticket(status="resolved"))


def test_the_desk_attaches_files_without_the_reply_permission() -> None:
    ticket = make_ticket(requester_id=uuid.uuid4())

    assert policy.can_attach_to(DISPATCHER, ticket)
    assert not policy.can_attach_to(NOBODY, ticket)


def test_the_requester_removes_only_files_they_attached() -> None:
    ticket = make_ticket()

    assert policy.can_remove_attachment(CUSTOMER, ticket, CUSTOMER.id)
    assert not policy.can_remove_attachment(CUSTOMER, ticket, DESK.id)
    assert policy.can_remove_attachment(DESK, ticket, CUSTOMER.id)


# -- Lifecycle ---------------------------------------------------------------


def test_every_status_has_its_transitions() -> None:
    assert set(STATUS_TRANSITIONS) == set(TicketStatus)
    assert set(TicketStatus) == ACTIVE_STATUSES | TERMINAL_STATUSES
    assert not ACTIVE_STATUSES & TERMINAL_STATUSES


def test_a_ticket_never_goes_back_to_open() -> None:
    for status in TicketStatus:
        if status is not TicketStatus.OPEN:
            assert not can_transition(status, TicketStatus.OPEN), status


def test_a_closed_ticket_is_left_only_by_a_reopen() -> None:
    assert can_transition("closed", "reopened")
    assert not can_transition("closed", "in_progress")
    assert not can_transition("closed", "resolved")


def test_a_resolved_ticket_is_closed_or_reopened() -> None:
    assert can_transition("resolved", "closed")
    assert can_transition("resolved", "reopened")
    assert not can_transition("resolved", "on_hold")


def test_staying_put_is_allowed() -> None:
    assert can_transition("on_hold", "on_hold")


def test_the_working_statuses_reach_each_other() -> None:
    assert can_transition("in_progress", "waiting_for_customer")
    assert can_transition("waiting_for_customer", "on_hold")
    assert can_transition("reopened", "resolved")


def test_an_unknown_status_is_refused() -> None:
    with pytest.raises(ValueError):
        can_transition("open", "lost")


# -- Labels ------------------------------------------------------------------


def test_humanize_makes_a_readable_fallback() -> None:
    assert humanize("waiting_for_customer") == "Waiting for customer"


@pytest.mark.parametrize(
    ("label", "value", "key"),
    [
        (status_label, "on_hold", "labels.ticket_status.on_hold"),
        (priority_label, "urgent", "labels.ticket_priority.urgent"),
        (source_label, "admin", "labels.ticket_source.admin"),
        (activity_type_label, "merged", "labels.ticket_activity_type.merged"),
    ],
)
def test_each_enum_is_named_by_its_label(label, value: str, key: str) -> None:
    message = label(value)

    assert isinstance(message, Message)
    assert message.key == key
