"""The support desk's rules, with the repositories, settings and timeline
faked.

A ticket out of reach is not found, never forbidden. A reply turns the
ticket round; a workflow move is recorded in the status history, the
timeline, the thread and the activity log together; a request that changes
nothing writes nothing. Reopening keeps to the window the settings set, a
merged ticket stays closed, and only the requester rates, once.
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.permissions.constants import DataScope
from app.modules.support.constants import (
    DEFAULT_REOPEN_WINDOW_DAYS,
    SupportSettingKey,
    TicketActivityType,
    TicketPriority,
    TicketSource,
    TicketStatus,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_activity import SupportTicketActivity
from app.modules.support.models.support_ticket_feedback import SupportTicketFeedback
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.policy import TicketScope
from app.modules.support.schemas.ticket import (
    AdminTicketCreate,
    FeedbackCreate,
    TicketAssign,
    TicketCategoryChange,
    TicketCreate,
    TicketEscalate,
    TicketMerge,
    TicketPriorityChange,
    TicketStatusChange,
    TicketUpdate,
)
from app.modules.support.services.ticket import SupportTicketService
from app.modules.users.constants import UserStatus
from app.shared.repositories.filters import FilterOperator
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message

OWN = DataScope.OWN

CUSTOMER = make_user(
    make_role(
        "customer",
        level=10,
        grants={"ticket.view": OWN, "ticket.create": OWN, "ticket.reply": OWN},
    )
)
#: A customer who may read their tickets but not answer them.
READER = make_user(make_role("reader", level=10, grants={"ticket.view": OWN}))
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
DESK = make_user(
    make_role(
        "support",
        level=60,
        grants=[
            "ticket.view",
            "ticket.view_all",
            "ticket.reply",
            "ticket.assign",
            "ticket.status",
            "ticket.internal_note",
        ],
    )
)
#: Sees the whole queue through `ticket.assign`, may not reply.
DISPATCHER = make_user(make_role("dispatcher", grants=["ticket.assign"]))


def make_ticket(**values) -> SupportTicket:
    return SupportTicket(
        id=values.pop("id", uuid.uuid4()),
        ticket_no=values.pop("ticket_no", "TKT-2026-000001"),
        subject=values.pop("subject", "Cannot sign in"),
        description=values.pop("description", "The page keeps reloading."),
        category_id=values.pop("category_id", None),
        requester_id=values.pop("requester_id", CUSTOMER.id),
        assigned_to=values.pop("assigned_to", None),
        status=values.pop("status", TicketStatus.OPEN.value),
        priority=values.pop("priority", TicketPriority.MEDIUM.value),
        source=values.pop("source", TicketSource.WEB.value),
        is_escalated=values.pop("is_escalated", False),
        total_replies=values.pop("total_replies", 0),
        attachment_count=values.pop("attachment_count", 0),
        **values,
    )


def ago(**delta) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def stored() -> dict[str, object]:
    """The settings the service reads, by key; a missing one uses its
    default."""
    return {}


@pytest.fixture
def tickets() -> dict[uuid.UUID, SupportTicket]:
    """The tickets `repository.get` finds, by id."""
    return {}


@pytest.fixture
def people() -> dict[uuid.UUID, object]:
    """The accounts `users.get` finds, by id."""
    return {user.id: user for user in (CUSTOMER, AGENT, DESK, DISPATCHER)}


@pytest.fixture
def service(stored, tickets, people) -> SupportTicketService:
    service = SupportTicketService(AsyncMock())
    for name in (
        "repository",
        "messages",
        "attachments",
        "assignments",
        "status_history",
        "activities",
        "feedback",
        "taxonomy",
        "users",
        "timeline",
        "activity",
    ):
        setattr(service, name, AsyncMock())
    service.settings = MagicMock()
    service.settings.integer = AsyncMock(
        side_effect=lambda key, default: stored.get(key, default)
    )
    service.repository.get.side_effect = tickets.get
    service.repository.create.side_effect = lambda **values: make_ticket(**values)
    service.repository.update.side_effect = _apply
    service.repository.restore.side_effect = lambda row: _apply(row, deleted_at=None)
    service.repository.next_ticket_no.return_value = "TKT-2026-000042"
    service.users.get.side_effect = people.get
    service.messages.create.side_effect = lambda **values: SupportTicketMessage(
        id=uuid.uuid4(), **values
    )
    service.feedback.create.side_effect = lambda **values: SupportTicketFeedback(
        id=uuid.uuid4(), **values
    )
    service.feedback.get_for_ticket.return_value = None
    service.messages.move_to_ticket.return_value = 3
    service.attachments.move_to_ticket.return_value = 2
    return service


def stored_ticket(tickets, **values) -> SupportTicket:
    ticket = make_ticket(**values)
    tickets[ticket.id] = ticket
    return ticket


def committed(service: SupportTicketService) -> bool:
    return service.session.commit.await_count > 0


def logged_actions(service: SupportTicketService) -> list[ActivityAction]:
    return [call.args[0] for call in service.activity.record.await_args_list]


def logged_keys(service: SupportTicketService) -> list[str]:
    return [
        call.kwargs["description"].key
        for call in service.activity.record.await_args_list
    ]


def moved_statuses(service: SupportTicketService) -> list[tuple[str | None, str]]:
    return [
        (call.kwargs["old_status"], call.kwargs["new_status"])
        for call in service.timeline.status_change.await_args_list
    ]


def timeline_types(service: SupportTicketService) -> list[TicketActivityType]:
    return [call.args[1] for call in service.timeline.activity.await_args_list]


# -- Reads -------------------------------------------------------------------


async def test_a_ticket_out_of_reach_is_not_found(service, tickets) -> None:
    """Not forbidden: a 403 would confirm the ticket exists."""
    ticket = stored_ticket(tickets, requester_id=uuid.uuid4())

    with pytest.raises(NotFoundException):
        await service.get(ticket.id, actor=CUSTOMER)


async def test_a_missing_ticket_is_not_found(service) -> None:
    with pytest.raises(NotFoundException):
        await service.get(uuid.uuid4(), actor=DESK)


async def test_a_ticket_number_out_of_reach_is_not_found(service) -> None:
    service.repository.get_by_ticket_no.return_value = make_ticket(
        requester_id=uuid.uuid4()
    )

    with pytest.raises(NotFoundException):
        await service.get_by_ticket_no("TKT-2026-000001", actor=CUSTOMER)


async def test_a_requester_lists_only_their_own_tickets(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_tickets(MagicMock(), actor=CUSTOMER, requester_id=DESK.id)

    filters = service.repository.paginate.await_args.kwargs["filters"]
    assert (filters[0].field, filters[0].value) == ("requester_id", CUSTOMER.id)
    # Somebody else's id narrows further and never widens.
    assert (filters[1].field, filters[1].value) == ("requester_id", DESK.id)


def test_an_agent_asking_for_the_whole_queue_gets_their_own_slice() -> None:
    (only,) = SupportTicketService._scope_filters(AGENT, TicketScope.ALL)

    assert only.field == "id"
    assert only.operator is FilterOperator.IN


def test_the_desk_reaches_every_ticket_or_asks_for_less() -> None:
    assert SupportTicketService._scope_filters(DESK) == []
    assert SupportTicketService._scope_filters(DESK, TicketScope.ASSIGNED)


async def test_list_filters_combine(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_tickets(
        MagicMock(),
        actor=DESK,
        status=TicketStatus.ON_HOLD,
        priority=TicketPriority.HIGH,
        category_id=uuid.uuid4(),
        assigned_to=AGENT.id,
        is_escalated=True,
        unassigned=True,
        date_from=ago(days=7),
        date_to=ago(days=0),
    )

    fields = [f.field for f in service.repository.paginate.await_args.kwargs["filters"]]
    assert fields == [
        "status",
        "priority",
        "category_id",
        "assigned_to",
        "is_escalated",
        "assigned_to",
        "created_at",
        "created_at",
    ]


async def test_the_requester_reads_no_internal_note_or_its_trace(
    service, tickets
) -> None:
    ticket = stored_ticket(tickets)
    service.activities.list_for_ticket.return_value = [
        SupportTicketActivity(activity_type=TicketActivityType.REPLY_ADDED.value),
        SupportTicketActivity(
            activity_type=TicketActivityType.INTERNAL_NOTE_ADDED.value
        ),
    ]

    detail = await service.get_detail(ticket.id, actor=CUSTOMER)

    service.messages.list_for_ticket.assert_awaited_once_with(
        ticket.id, include_internal=False
    )
    assert [a.activity_type for a in detail["activities"]] == ["reply_added"]
    # The handovers are the desk's business.
    assert detail["assignments"] == []
    service.assignments.list_for_ticket.assert_not_awaited()


async def test_the_desk_reads_the_whole_story(service, tickets) -> None:
    ticket = stored_ticket(tickets)
    service.activities.list_for_ticket.return_value = [
        SupportTicketActivity(
            activity_type=TicketActivityType.INTERNAL_NOTE_ADDED.value
        ),
    ]

    detail = await service.get_detail(ticket.id, actor=DESK)

    assert len(detail["activities"]) == 1
    service.assignments.list_for_ticket.assert_awaited_once()
    await service.list_messages(ticket.id, actor=DESK)
    assert service.messages.list_for_ticket.await_args.kwargs == {
        "include_internal": True
    }


async def test_the_reopen_window_defaults_when_unset(service, stored) -> None:
    assert await service.reopen_window_days() == DEFAULT_REOPEN_WINDOW_DAYS

    stored[SupportSettingKey.REOPEN_WINDOW_DAYS] = 3
    assert await service.reopen_window_days() == 3


# -- Raising -----------------------------------------------------------------


async def test_a_new_ticket_opens_at_medium_priority(service) -> None:
    payload = TicketCreate(subject="Cannot sign in", description="Help.")

    ticket = await service.create(payload, actor=CUSTOMER)

    assert ticket.ticket_no == "TKT-2026-000042"
    assert ticket.requester_id == CUSTOMER.id
    assert (ticket.status, ticket.priority) == ("open", "medium")
    assert moved_statuses(service) == [(None, "open")]
    assert timeline_types(service) == [TicketActivityType.CREATED]
    assert logged_keys(service) == ["activity.support.created"]
    service.taxonomy.resolve.assert_not_awaited()
    service.session.refresh.assert_awaited_once()


async def test_a_ticket_is_filed_under_a_checked_category(service) -> None:
    category_id = uuid.uuid4()
    payload = TicketCreate(
        subject="Refund", description="Twice.", category_id=category_id
    )

    await service.create(payload, actor=CUSTOMER)

    service.taxonomy.resolve.assert_awaited_once_with(category_id)


async def test_the_desk_files_for_a_known_account_only(service) -> None:
    payload = AdminTicketCreate(
        subject="Phoned in", description="Cannot pay.", requester_id=uuid.uuid4()
    )

    with raises_message(ValidationException, "support.unknown_user"):
        await service.create_for_requester(payload, actor=DESK)

    service.repository.create.assert_not_awaited()


async def test_a_ticket_is_never_handed_to_a_customer(service) -> None:
    payload = AdminTicketCreate(
        subject="Phoned in",
        description="Cannot pay.",
        requester_id=CUSTOMER.id,
        assigned_to=CUSTOMER.id,
    )

    with raises_message(ValidationException, "support.not_an_agent"):
        await service.create_for_requester(payload, actor=DESK)

    # The assignee is checked first, so nothing was created.
    service.repository.create.assert_not_awaited()


async def test_a_suspended_agent_takes_no_tickets(service, people) -> None:
    suspended = make_user(
        make_role("support", grants=["ticket.view"]), status=UserStatus.SUSPENDED
    )
    people[suspended.id] = suspended

    with raises_message(ValidationException, "support.not_an_agent"):
        await service._require_agent(suspended.id)


async def test_the_desk_files_with_priority_and_assignee(service, tickets) -> None:
    payload = AdminTicketCreate(
        subject="Phoned in",
        description="Cannot pay.",
        requester_id=CUSTOMER.id,
        priority=TicketPriority.URGENT,
        assigned_to=AGENT.id,
    )
    service.repository.create.side_effect = lambda **values: stored_ticket(
        tickets, **values
    )

    ticket = await service.create_for_requester(payload, actor=DESK)

    assert ticket.requester_id == CUSTOMER.id
    assert ticket.source == "admin"
    assert ticket.priority == "urgent"
    assert ticket.assigned_to == AGENT.id
    # Picked up, so no longer untouched.
    assert ticket.status == "in_progress"
    assert logged_actions(service) == [
        ActivityAction.CREATE,
        ActivityAction.UPDATE,
        ActivityAction.ASSIGN,
        ActivityAction.STATUS_CHANGE,
    ]


# -- Editing -----------------------------------------------------------------


async def test_the_requester_cannot_rewrite_a_finished_ticket(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="resolved")

    with raises_message(BadRequestException, "support.ticket_finished"):
        await service.update(ticket.id, TicketUpdate(subject="New"), actor=CUSTOMER)


async def test_an_edit_that_changes_nothing_writes_nothing(service, tickets) -> None:
    ticket = stored_ticket(tickets)
    payload = TicketUpdate(subject=ticket.subject, description=None)

    await service.update(ticket.id, payload, actor=CUSTOMER)

    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()
    assert not committed(service)


async def test_an_edit_writes_and_logs_what_changed(service, tickets) -> None:
    ticket = stored_ticket(tickets)
    category_id = uuid.uuid4()
    payload = TicketUpdate(subject="Still cannot sign in", category_id=category_id)

    await service.update(ticket.id, payload, actor=CUSTOMER)

    assert ticket.subject == "Still cannot sign in"
    assert ticket.category_id == category_id
    service.taxonomy.resolve.assert_awaited_once_with(category_id)
    record = service.activity.record.await_args
    assert record.kwargs["old_values"]["subject"] == "Cannot sign in"
    assert committed(service)


# -- The thread --------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "is_staff_reply", "expected"),
    [
        ("open", True, TicketStatus.WAITING_FOR_CUSTOMER),
        ("in_progress", True, TicketStatus.WAITING_FOR_CUSTOMER),
        ("reopened", True, TicketStatus.WAITING_FOR_CUSTOMER),
        ("waiting_for_customer", False, TicketStatus.IN_PROGRESS),
        ("on_hold", False, TicketStatus.IN_PROGRESS),
        ("resolved", False, TicketStatus.REOPENED),
        ("resolved", True, None),
        ("escalated", True, None),
        ("escalated", False, None),
        # Nobody has picked it up: it is still open.
        ("open", False, None),
        ("in_progress", False, None),
    ],
)
def test_a_reply_turns_the_ticket_round(
    status: str, is_staff_reply: bool, expected
) -> None:
    ticket = make_ticket(status=status)

    assert (
        SupportTicketService.status_after_reply(ticket, is_staff_reply=is_staff_reply)
        is expected
    )


async def test_the_first_staff_reply_is_the_first_response(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress", assigned_to=AGENT.id)

    entry = await service.reply(ticket.id, "Try again now.", actor=AGENT)

    assert entry.user_id == AGENT.id and not entry.is_internal_note
    assert ticket.status == "waiting_for_customer"
    assert ticket.first_response_at is not None
    assert ticket.last_reply_at is not None
    service.repository.bump_counters.assert_awaited_once_with(ticket, replies=1)
    assert moved_statuses(service) == [("in_progress", "waiting_for_customer")]
    assert logged_actions(service) == [
        ActivityAction.STATUS_CHANGE,
        ActivityAction.REPLY,
    ]


async def test_a_later_staff_reply_keeps_the_first_response(service, tickets) -> None:
    first = ago(days=1)
    ticket = stored_ticket(
        tickets, status="waiting_for_customer", first_response_at=first
    )

    await service.reply(ticket.id, "Any news?", actor=DESK)

    assert ticket.first_response_at == first
    # Already waiting: no move to record.
    assert moved_statuses(service) == []


async def test_the_requester_writing_back_hands_it_to_the_desk(
    service, tickets
) -> None:
    ticket = stored_ticket(tickets, status="waiting_for_customer")

    await service.reply(ticket.id, "Still broken.", actor=CUSTOMER)

    assert ticket.status == "in_progress"
    assert ticket.first_response_at is None


async def test_the_requester_writing_on_a_resolved_ticket_reopens_it(
    service, tickets
) -> None:
    ticket = stored_ticket(tickets, status="resolved", resolved_at=ago(hours=2))

    await service.reply(ticket.id, "It broke again.", actor=CUSTOMER)

    assert ticket.status == "reopened"
    assert ticket.resolved_at is None


async def test_a_closed_ticket_takes_no_reply(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")

    with raises_message(BadRequestException, "support.closed_reply"):
        await service.reply(ticket.id, "Hello?", actor=CUSTOMER)


async def test_a_reply_needs_the_reply_permission(service, tickets) -> None:
    ticket = stored_ticket(tickets, requester_id=READER.id)

    with raises_message(ForbiddenException, "support.reply_not_allowed"):
        await service.reply(ticket.id, "Hello?", actor=READER)


async def test_an_internal_note_needs_its_own_permission(service, tickets) -> None:
    ticket = stored_ticket(tickets, assigned_to=AGENT.id)

    with raises_message(ForbiddenException, "support.internal_note_not_allowed"):
        await service.reply(
            ticket.id, "Between us.", actor=AGENT, is_internal_note=True
        )


async def test_an_internal_note_moves_nothing(service, tickets) -> None:
    """Not even on a closed ticket, where the desk may still take notes."""
    ticket = stored_ticket(tickets, status="closed")

    entry = await service.reply(
        ticket.id, "Refund went out.", actor=DESK, is_internal_note=True
    )

    assert entry.is_internal_note
    assert ticket.status == "closed"
    service.repository.update.assert_not_awaited()
    service.repository.bump_counters.assert_not_awaited()
    assert timeline_types(service) == [TicketActivityType.INTERNAL_NOTE_ADDED]
    assert logged_keys(service) == ["activity.support.internal_note"]


# -- Assigning ---------------------------------------------------------------


async def test_picking_up_an_open_ticket_starts_work_on_it(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    await service.assign(ticket.id, TicketAssign(assigned_to=AGENT.id), actor=DESK)

    assert ticket.assigned_to == AGENT.id
    assert ticket.status == "in_progress"
    service.timeline.assignment.assert_awaited_once()
    assert TicketActivityType.ASSIGNED in timeline_types(service)
    assert logged_keys(service) == [
        "activity.support.assigned",
        "activity.support.status_changed",
    ]


async def test_a_handover_is_a_reassignment(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="on_hold", assigned_to=AGENT.id)

    await service.assign(ticket.id, TicketAssign(assigned_to=DESK.id), actor=DESK)

    assert ticket.status == "on_hold"
    assert logged_actions(service) == [ActivityAction.REASSIGN]
    assert timeline_types(service) == [TicketActivityType.REASSIGNED]


async def test_unassigning_returns_the_ticket_to_the_queue(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress", assigned_to=AGENT.id)

    await service.assign(ticket.id, TicketAssign(assigned_to=None), actor=DESK)

    assert ticket.assigned_to is None
    assert logged_keys(service) == ["activity.support.unassigned"]


async def test_assigning_to_the_same_agent_changes_nothing(service, tickets) -> None:
    ticket = stored_ticket(tickets, assigned_to=AGENT.id)

    await service.assign(ticket.id, TicketAssign(assigned_to=AGENT.id), actor=DESK)

    service.repository.update.assert_not_awaited()
    assert not committed(service)


# -- Status ------------------------------------------------------------------


async def test_the_requester_does_not_move_the_status(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    with raises_message(ForbiddenException, "support.status_staff_only"):
        await service.change_status(
            ticket.id, TicketStatusChange(status="on_hold"), actor=CUSTOMER
        )


async def test_a_move_outside_the_lifecycle_is_refused(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="resolved")

    with raises_message(BadRequestException, "support.invalid_transition"):
        await service.change_status(
            ticket.id, TicketStatusChange(status="on_hold"), actor=DESK
        )


async def test_staying_put_records_nothing(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="on_hold")

    await service.change_status(
        ticket.id, TicketStatusChange(status="on_hold"), actor=DESK
    )

    service.repository.update.assert_not_awaited()


async def test_a_move_is_recorded_everywhere_at_once(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    await service.change_status(
        ticket.id, TicketStatusChange(status="on_hold", remarks="Supplier"), actor=DESK
    )

    assert ticket.status == "on_hold"
    assert moved_statuses(service) == [("in_progress", "on_hold")]
    assert service.timeline.status_change.await_args.kwargs["remarks"] == "Supplier"
    assert timeline_types(service) == [TicketActivityType.STATUS_CHANGED]
    service.timeline.system_message.assert_awaited_once()
    assert logged_keys(service) == ["activity.support.status_changed"]


async def test_resolving_stamps_the_resolution(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    await service.change_status(
        ticket.id, TicketStatusChange(status="resolved"), actor=DESK
    )

    assert ticket.resolved_at is not None
    assert timeline_types(service) == [TicketActivityType.RESOLVED]


async def test_escalating_by_status_raises_the_flag(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    await service.change_status(
        ticket.id, TicketStatusChange(status="escalated"), actor=DESK
    )

    assert ticket.is_escalated and ticket.escalated_by == DESK.id
    assert timeline_types(service) == [TicketActivityType.ESCALATED]


async def test_closing_and_reopening_take_their_own_paths(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    await service.change_status(
        ticket.id, TicketStatusChange(status="closed"), actor=DESK
    )
    assert ticket.status == "closed"

    await service.change_status(
        ticket.id, TicketStatusChange(status="reopened"), actor=DESK
    )
    assert ticket.status == "reopened"
    assert logged_actions(service) == [ActivityAction.CLOSE, ActivityAction.REOPEN]


# -- Priority, category ------------------------------------------------------


async def test_a_priority_change_is_logged_with_both_labels(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    await service.change_priority(
        ticket.id, TicketPriorityChange(priority="urgent"), actor=DESK
    )

    assert ticket.priority == "urgent"
    description = service.activity.record.await_args.kwargs["description"]
    assert description.key == "activity.support.priority_changed"
    assert description.params["old"].key == "labels.ticket_priority.medium"
    assert description.params["new"].key == "labels.ticket_priority.urgent"


async def test_the_same_priority_changes_nothing(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    await service.change_priority(
        ticket.id, TicketPriorityChange(priority="medium"), actor=DESK
    )

    service.repository.update.assert_not_awaited()


async def test_a_category_change_is_checked_and_named(service, tickets) -> None:
    ticket = stored_ticket(tickets)
    category_id = uuid.uuid4()
    service.taxonomy.resolve.return_value = MagicMock(
        slug="billing-issue", name="Billing"
    )

    await service.change_category(
        ticket.id, TicketCategoryChange(category_id=category_id), actor=DESK
    )

    assert ticket.category_id == category_id
    sentence = service.timeline.activity.await_args.args[2]
    assert sentence.key == "support.timeline.category_changed"


async def test_clearing_the_category_says_so(service, tickets) -> None:
    ticket = stored_ticket(tickets, category_id=uuid.uuid4())

    await service.change_category(
        ticket.id, TicketCategoryChange(category_id=None), actor=DESK
    )

    assert ticket.category_id is None
    service.taxonomy.resolve.assert_not_awaited()
    sentence = service.timeline.activity.await_args.args[2]
    assert sentence.key == "support.timeline.category_cleared"


async def test_the_same_category_changes_nothing(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    await service.change_category(
        ticket.id, TicketCategoryChange(category_id=None), actor=DESK
    )

    service.repository.update.assert_not_awaited()


# -- Escalating --------------------------------------------------------------


async def test_a_finished_ticket_is_not_escalated(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")

    with raises_message(BadRequestException, "support.escalate_finished"):
        await service.escalate(ticket.id, TicketEscalate(reason="Angry"), actor=DESK)


async def test_a_ticket_is_escalated_once(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress", is_escalated=True)

    with raises_message(ConflictException, "support.already_escalated"):
        await service.escalate(ticket.id, TicketEscalate(reason="Again"), actor=DESK)


async def test_escalating_may_hand_the_ticket_over(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress", assigned_to=AGENT.id)

    await service.escalate(
        ticket.id, TicketEscalate(reason="Angry", assigned_to=DESK.id), actor=DESK
    )

    assert ticket.status == "escalated"
    assert ticket.is_escalated and ticket.escalation_reason == "Angry"
    assert ticket.assigned_to == DESK.id
    service.timeline.assignment.assert_awaited_once()
    assert logged_actions(service) == [ActivityAction.REASSIGN, ActivityAction.ESCALATE]


async def test_escalating_to_the_assignee_hands_nothing_over(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress", assigned_to=DESK.id)

    await service.escalate(
        ticket.id, TicketEscalate(reason="Angry", assigned_to=DESK.id), actor=DESK
    )

    service.timeline.assignment.assert_not_awaited()
    assert logged_actions(service) == [ActivityAction.ESCALATE]


# -- Closing, reopening ------------------------------------------------------


async def test_closing_resolves_a_ticket_never_marked_resolved(
    service, tickets
) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    await service.close(ticket.id, actor=CUSTOMER, remarks="Sorted")

    assert ticket.status == "closed"
    assert ticket.closed_at is not None
    assert ticket.resolved_at == ticket.closed_at


async def test_closing_keeps_an_earlier_resolution(service, tickets) -> None:
    resolved = ago(days=1)
    ticket = stored_ticket(tickets, status="resolved", resolved_at=resolved)

    await service.close(ticket.id, actor=CUSTOMER)

    assert ticket.resolved_at == resolved


async def test_a_ticket_is_closed_once(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")

    with raises_message(ConflictException, "support.already_closed"):
        await service.close(ticket.id, actor=CUSTOMER)


async def test_only_a_finished_ticket_is_reopened(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    with raises_message(BadRequestException, "support.not_finished"):
        await service.reopen(ticket.id, actor=CUSTOMER)


async def test_a_merged_ticket_stays_closed(service, tickets) -> None:
    ticket = stored_ticket(
        tickets, status="closed", closed_at=ago(hours=1), merged_into_id=uuid.uuid4()
    )

    with raises_message(BadRequestException, "support.reopen_merged"):
        await service.reopen(ticket.id, actor=CUSTOMER)


async def test_a_reopen_keeps_to_the_window(service, tickets) -> None:
    ticket = stored_ticket(
        tickets, status="closed", closed_at=ago(days=DEFAULT_REOPEN_WINDOW_DAYS + 1)
    )

    with raises_message(BadRequestException, "support.reopen_window_passed"):
        await service.reopen(ticket.id, actor=CUSTOMER)


async def test_a_window_of_zero_days_never_reopens(service, tickets, stored) -> None:
    stored[SupportSettingKey.REOPEN_WINDOW_DAYS] = 0
    ticket = stored_ticket(tickets, status="closed", closed_at=ago(minutes=1))

    with raises_message(BadRequestException, "support.reopen_window_passed"):
        await service.reopen(ticket.id, actor=CUSTOMER)


async def test_a_negative_window_always_reopens(service, tickets, stored) -> None:
    stored[SupportSettingKey.REOPEN_WINDOW_DAYS] = -1
    ticket = stored_ticket(tickets, status="closed", closed_at=ago(days=365))

    await service.reopen(ticket.id, actor=CUSTOMER, reason="Back again")

    assert ticket.status == "reopened"


async def test_a_reopen_clears_the_finish(service, tickets) -> None:
    ticket = stored_ticket(
        tickets, status="resolved", resolved_at=ago(days=1), closed_at=None
    )

    await service.reopen(ticket.id, actor=CUSTOMER)

    assert ticket.status == "reopened"
    assert (ticket.closed_at, ticket.resolved_at) == (None, None)
    assert moved_statuses(service) == [("resolved", "reopened")]
    assert logged_keys(service) == ["activity.support.reopened"]


async def test_a_finished_ticket_without_dates_reopens(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")

    await service.reopen(ticket.id, actor=CUSTOMER)

    assert ticket.status == "reopened"


# -- Merging -----------------------------------------------------------------


async def test_a_ticket_is_not_merged_into_itself(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    with raises_message(BadRequestException, "support.merge_into_itself"):
        await service.merge(
            ticket.id, TicketMerge(target_ticket_id=ticket.id), actor=DESK
        )


async def test_a_merged_ticket_is_not_merged_again(service, tickets) -> None:
    source = stored_ticket(tickets, merged_into_id=uuid.uuid4())
    target = stored_ticket(tickets, ticket_no="TKT-2026-000002")

    with raises_message(ConflictException, "support.already_merged"):
        await service.merge(
            source.id, TicketMerge(target_ticket_id=target.id), actor=DESK
        )


async def test_nothing_is_merged_into_a_merged_ticket(service, tickets) -> None:
    source = stored_ticket(tickets)
    target = stored_ticket(
        tickets, ticket_no="TKT-2026-000002", merged_into_id=uuid.uuid4()
    )

    with raises_message(BadRequestException, "support.target_merged"):
        await service.merge(
            source.id, TicketMerge(target_ticket_id=target.id), actor=DESK
        )


async def test_a_merge_moves_the_thread_and_closes_the_duplicate(
    service, tickets
) -> None:
    source = stored_ticket(tickets, status="in_progress", total_replies=3)
    target = stored_ticket(tickets, ticket_no="TKT-2026-000002", total_replies=1)

    result = await service.merge(
        source.id, TicketMerge(target_ticket_id=target.id, reason="Same"), actor=DESK
    )

    assert result is target
    service.messages.move_to_ticket.assert_awaited_once_with(source.id, target.id)
    service.attachments.move_to_ticket.assert_awaited_once_with(source.id, target.id)
    assert source.merged_into_id == target.id
    assert source.status == "closed"
    assert (source.total_replies, source.attachment_count) == (0, 0)
    assert source.closed_at is not None and source.resolved_at is not None
    service.repository.bump_counters.assert_awaited_once_with(
        target, replies=3, attachments=2
    )
    assert timeline_types(service) == [
        TicketActivityType.MERGED,
        TicketActivityType.MERGED,
    ]
    assert logged_keys(service) == ["activity.support.merged"]


# -- Feedback ----------------------------------------------------------------


async def test_only_the_requester_rates(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="resolved")

    with raises_message(ForbiddenException, "support.feedback_not_requester"):
        await service.submit_feedback(ticket.id, FeedbackCreate(rating=5), actor=DESK)


async def test_a_ticket_still_worked_is_not_rated(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="in_progress")

    with raises_message(BadRequestException, "support.feedback_not_finished"):
        await service.submit_feedback(
            ticket.id, FeedbackCreate(rating=5), actor=CUSTOMER
        )


async def test_a_ticket_is_rated_once(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")
    service.feedback.get_for_ticket.return_value = SupportTicketFeedback(rating=4)

    with raises_message(ConflictException, "support.feedback_given"):
        await service.submit_feedback(
            ticket.id, FeedbackCreate(rating=5), actor=CUSTOMER
        )


async def test_the_rating_is_copied_onto_the_ticket(service, tickets) -> None:
    ticket = stored_ticket(tickets, status="closed")

    entry = await service.submit_feedback(
        ticket.id, FeedbackCreate(rating=4, feedback="Quick."), actor=CUSTOMER
    )

    assert (entry.rating, entry.submitted_by) == (4, CUSTOMER.id)
    assert (ticket.satisfaction_rating, ticket.satisfaction_comment) == (4, "Quick.")
    assert logged_actions(service) == [ActivityAction.FEEDBACK]


# -- Deleting ----------------------------------------------------------------


async def test_a_delete_is_logged_without_the_description(service, tickets) -> None:
    ticket = stored_ticket(tickets)

    await service.delete(ticket.id, actor=DESK)

    service.repository.soft_delete.assert_awaited_once_with(ticket)
    old_values = service.activity.record.await_args.kwargs["old_values"]
    assert old_values["ticket_no"] == ticket.ticket_no
    assert "description" not in old_values


async def test_a_restore_out_of_reach_is_not_found(service) -> None:
    service.repository.get_or_raise.return_value = make_ticket(
        requester_id=uuid.uuid4()
    )

    with pytest.raises(NotFoundException):
        await service.restore(uuid.uuid4(), actor=CUSTOMER)

    service.repository.restore.assert_not_awaited()


async def test_a_restore_is_logged(service) -> None:
    service.repository.get_or_raise.return_value = make_ticket()

    restored = await service.restore(uuid.uuid4(), actor=DESK)

    assert restored.deleted_at is None
    assert logged_actions(service) == [ActivityAction.RESTORE]
