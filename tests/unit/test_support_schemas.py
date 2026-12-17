"""What a ticket request accepts, and how a ticket reads back.

A requester cannot choose a status or a priority; text is trimmed before its
length is checked, so a blank subject is too short; an empty reason is no
reason. Labels, system lines and timeline sentences are rendered in the
reader's language from what was stored, not from the English beside it.
"""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.i18n import Message, reset_language, set_current_language
from app.modules.support.constants import (
    FEEDBACK_MAX_RATING,
    TICKET_SUBJECT_MAX_LENGTH,
    TicketPriority,
    TicketSource,
)
from app.modules.support.models.support_ticket_activity import SupportTicketActivity
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.models.support_ticket_status_history import (
    SupportTicketStatusHistory,
)
from app.modules.support.schemas.ticket import (
    ActivityRead,
    AdminTicketCreate,
    FeedbackCreate,
    MessageCreate,
    MessageRead,
    StatusHistoryRead,
    TicketAssign,
    TicketCategoryBrief,
    TicketCreate,
    TicketEscalate,
    TicketStatusChange,
    TicketSummary,
    TicketUpdate,
    blank_to_none,
)

NOW = datetime(2026, 12, 17, 9, 30, tzinfo=UTC)


@pytest.fixture
def bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


# -- Writes ------------------------------------------------------------------


def test_a_new_ticket_starts_where_the_desk_says() -> None:
    """No status or priority is taken from the requester."""
    payload = TicketCreate.model_validate(
        {
            "subject": "  Form broken  ",
            "description": "Since today.",
            "status": "resolved",
            "priority": "urgent",
        }
    )

    assert payload.subject == "Form broken"
    assert payload.source is TicketSource.WEB
    assert not hasattr(payload, "priority")


@pytest.mark.parametrize("subject", ["", "   "])
def test_a_blank_subject_is_refused(subject: str) -> None:
    with pytest.raises(ValidationError):
        TicketCreate(subject=subject, description="Text.")


def test_a_subject_has_a_length_limit() -> None:
    with pytest.raises(ValidationError):
        TicketCreate(subject="x" * (TICKET_SUBJECT_MAX_LENGTH + 1), description="T.")


def test_the_desk_files_from_the_admin_panel_by_default() -> None:
    payload = AdminTicketCreate(
        subject="Phoned in", description="Cannot pay.", requester_id=uuid.uuid4()
    )

    assert payload.source is TicketSource.ADMIN
    assert payload.priority is TicketPriority.MEDIUM
    assert payload.assigned_to is None


def test_an_edit_sends_only_what_it_changes() -> None:
    payload = TicketUpdate.model_validate({"subject": " New "})

    assert payload.model_dump(exclude_unset=True) == {"subject": "New"}


def test_an_edit_cannot_blank_the_description() -> None:
    with pytest.raises(ValidationError):
        TicketUpdate(description="  ")


def test_an_empty_reason_is_no_reason() -> None:
    assert TicketAssign(assigned_to=None, reason="  ").reason is None
    assert blank_to_none(None) is None
    assert blank_to_none(" why ") == "why"


def test_an_assignment_names_the_assignee_or_null() -> None:
    with pytest.raises(ValidationError):
        TicketAssign.model_validate({})


def test_an_escalation_needs_a_reason() -> None:
    with pytest.raises(ValidationError):
        TicketEscalate(reason="   ")
    assert TicketEscalate(reason=" Angry ").reason == "Angry"


def test_a_status_change_names_a_known_status() -> None:
    with pytest.raises(ValidationError):
        TicketStatusChange.model_validate({"status": "lost"})
    assert TicketStatusChange(status="on_hold", remarks=" ").remarks is None


@pytest.mark.parametrize("rating", [0, FEEDBACK_MAX_RATING + 1])
def test_a_rating_is_one_to_five(rating: int) -> None:
    with pytest.raises(ValidationError):
        FeedbackCreate(rating=rating)


def test_a_rating_may_come_without_words() -> None:
    assert FeedbackCreate(rating=5, feedback=" ").feedback is None


def test_a_blank_reply_is_refused() -> None:
    with pytest.raises(ValidationError):
        MessageCreate(message=" \n ")


# -- Reads -------------------------------------------------------------------


def summary(**values) -> TicketSummary:
    return TicketSummary.model_validate(
        {
            "id": uuid.uuid4(),
            "ticket_no": "TKT-2026-000001",
            "subject": "Form broken",
            "category_id": None,
            "requester_id": uuid.uuid4(),
            "assigned_to": None,
            "priority": "high",
            "status": "waiting_for_customer",
            "source": "web",
            "is_escalated": False,
            "total_replies": 0,
            "attachment_count": 0,
            "satisfaction_rating": None,
            "last_reply_at": None,
            "resolved_at": None,
            "closed_at": None,
            "created_at": NOW,
            "updated_at": NOW,
            **values,
        }
    )


def test_a_ticket_names_its_states() -> None:
    row = summary()

    assert row.priority_label == "High"
    assert row.status_label == "Waiting for customer"
    assert row.source_label == "Website"


def test_a_ticket_names_its_states_in_the_readers_language(bengali) -> None:
    row = summary()

    assert row.priority_label == "উচ্চ"
    assert row.status_label == "গ্রাহকের অপেক্ষায়"


def test_a_category_row_is_reduced_to_its_name() -> None:
    category = type(
        "Row",
        (),
        {
            "id": uuid.uuid4(),
            "name": "Billing",
            "slug": "qa-billing",
            "category_type_id": uuid.uuid4(),
        },
    )()

    brief = TicketCategoryBrief.model_validate(category)

    assert (brief.name, brief.slug) == ("Billing", "qa-billing")


def message_row(**values) -> SupportTicketMessage:
    return SupportTicketMessage(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        user_id=None,
        is_internal_note=False,
        created_at=NOW,
        updated_at=NOW,
        **values,
    )


def test_a_reply_reads_as_written(bengali) -> None:
    row = message_row(message="Hello", is_system_message=False)

    assert MessageRead.model_validate(row).message == "Hello"


def test_a_system_line_reads_in_the_readers_language(bengali) -> None:
    sentence = Message("support.timeline.reopened", user="Karim")
    row = message_row(
        message="Karim reopened the ticket.",
        is_system_message=True,
        message_key=sentence.key,
        message_params=sentence.to_params_json(),
    )

    read = MessageRead.model_validate(row)

    assert read.message == "Karim টিকিটটি আবার খুলেছেন।"
    # How it is stored is not the reader's business.
    assert "message_key" not in read.model_dump()


def test_a_status_move_names_both_ends() -> None:
    row = SupportTicketStatusHistory(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        old_status=None,
        new_status="open",
        changed_by=None,
        remarks=None,
        created_at=NOW,
    )

    read = StatusHistoryRead.model_validate(row)
    assert (read.old_status_label, read.new_status_label) == (None, "Open")

    row.old_status = "on_hold"
    assert StatusHistoryRead.model_validate(row).old_status_label == "On hold"


def test_a_timeline_line_is_rendered_again_with_its_labels(bengali) -> None:
    sentence = Message(
        "support.timeline.priority_changed",
        old=Message.label("labels.ticket_priority.low", "Low"),
        new=Message.label("labels.ticket_priority.urgent", "Urgent"),
    )
    row = SupportTicketActivity(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        user_id=None,
        activity_type="priority_changed",
        activity_description="Priority changed from Low to Urgent.",
        description_key=sentence.key,
        description_params=sentence.to_params_json(),
        activity_metadata={"old": "low", "new": "urgent"},
        created_at=NOW,
    )

    read = ActivityRead.model_validate(row)

    assert read.activity_type_label == "অগ্রাধিকার পরিবর্তন"
    assert read.activity_description == "অগ্রাধিকার নিম্ন থেকে জরুরি করা হয়েছে।"
    assert read.metadata == {"old": "low", "new": "urgent"}
    assert "description_key" not in read.model_dump()


def test_a_line_without_a_key_keeps_its_text() -> None:
    row = SupportTicketActivity(
        id=uuid.uuid4(),
        ticket_id=uuid.uuid4(),
        user_id=None,
        activity_type="merged",
        activity_description="Merged.",
        created_at=NOW,
    )

    assert ActivityRead.model_validate(row).activity_description == "Merged."
