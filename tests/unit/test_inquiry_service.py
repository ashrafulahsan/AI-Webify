"""The rules of contact inquiries, with the repository and settings faked.

The public form is rate limited per address and takes a double-clicked
submission as one; the inbox marks an inquiry read on first opening, keeps a
note unless it is sent, and writes nothing that changes nothing.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import TooManyRequestsException
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.inquiries.constants import (
    DEFAULT_RATE_LIMIT_MAX,
    DEFAULT_RATE_LIMIT_WINDOW_MINUTES,
    INQUIRY_USER_AGENT_MAX_LENGTH,
    InquirySettingKey,
    InquiryStatus,
    InterestedIn,
)
from app.modules.inquiries.models.contact_inquiry import ContactInquiry
from app.modules.inquiries.schemas.contact_inquiry import (
    InquiryCreate,
    InquiryStatusUpdate,
    InquiryUpdate,
)
from app.modules.inquiries.services.contact_inquiry import ContactInquiryService
from app.modules.settings.models.setting import Setting
from app.modules.settings.services.setting import SettingService
from app.shared.repositories.filters import Filter
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message

STAFF = make_user(make_role("support", grants=["inquiry.view", "inquiry.update"]))


def make_inquiry(**values) -> ContactInquiry:
    return ContactInquiry(
        id=values.pop("id", uuid.uuid4()),
        full_name=values.pop("full_name", "Jane Doe"),
        email=values.pop("email", "jane@example.com"),
        phone=values.pop("phone", "+8801712345678"),
        type=values.pop("type", "contact-us"),
        interested_in=values.pop("interested_in", ["work"]),
        message=values.pop("message", "Hello"),
        status=values.pop("status", InquiryStatus.NEW.value),
        notes=values.pop("notes", None),
        is_read=values.pop("is_read", False),
        **values,
    )


def form(**values) -> InquiryCreate:
    return InquiryCreate.model_validate(
        {
            "full_name": "Jane Doe",
            "email": "jane@example.com",
            "phone": "+8801712345678",
            "interested_in": ["work"],
            "message": "Hello",
            **values,
        }
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def settings() -> dict[str, int]:
    """The settings the rate limit reads, by key; a missing one uses its
    default."""
    return {}


@pytest.fixture
def service(settings) -> ContactInquiryService:
    service = ContactInquiryService(AsyncMock())
    service.repository = AsyncMock()
    service.activity = AsyncMock()
    service.settings = MagicMock()
    service.settings.integer = AsyncMock(
        side_effect=lambda key, default: settings.get(key, default)
    )
    service.repository.create.side_effect = lambda **values: make_inquiry(**values)
    service.repository.update.side_effect = _apply
    service.repository.soft_delete.side_effect = lambda row: row
    service.repository.restore.side_effect = lambda row: row
    service.repository.latest_from.return_value = None
    service.repository.count_from_address_since.return_value = 0
    return service


# -- The public form ------------------------------------------------------------


async def test_a_submission_is_stored_as_new_and_logged(service) -> None:
    inquiry = await service.submit(
        form(interested_in=["collaboration", "work"]),
        ip_address="203.0.113.7",
        user_agent="x" * 600,
    )

    values = service.repository.create.call_args.kwargs
    assert values["status"] == InquiryStatus.NEW
    assert values["interested_in"] == ["collaboration", "work"]
    assert values["ip_address"] == "203.0.113.7"
    assert len(values["user_agent"]) == INQUIRY_USER_AGENT_MAX_LENGTH
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.CREATE
    assert record.kwargs["description"].key == "activity.inquiries.submitted"
    # Only what an auditor needs: not the message, not the browser.
    assert set(record.kwargs["new_values"]) == {
        "email",
        "type",
        "interested_in",
        "status",
    }
    service.session.commit.assert_awaited_once()
    assert inquiry.email == "jane@example.com"


async def test_the_same_form_sent_again_is_the_first_inquiry(service) -> None:
    first = make_inquiry()
    service.repository.latest_from.return_value = first

    again = await service.submit(form(), ip_address="203.0.113.7")

    assert again is first
    service.repository.create.assert_not_awaited()
    service.session.commit.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        {"message": "Something else"},
        {"phone": "+8801812000111"},
        {"type": "hire-me"},
        {"interested_in": ["work", "collaboration"]},
        {"full_name": "J. Doe"},
    ],
)
async def test_a_different_form_from_the_same_address_is_a_new_inquiry(
    service, change
) -> None:
    service.repository.latest_from.return_value = make_inquiry()

    await service.submit(form(**change), ip_address="203.0.113.7")

    service.repository.create.assert_awaited_once()


async def test_the_form_is_refused_at_the_limit(service) -> None:
    service.repository.count_from_address_since.return_value = DEFAULT_RATE_LIMIT_MAX

    with raises_message(TooManyRequestsException, "inquiries.rate_limited"):
        await service.submit(form(), ip_address="203.0.113.7")

    service.repository.create.assert_not_awaited()


async def test_the_window_comes_from_the_settings(service, settings) -> None:
    settings[InquirySettingKey.RATE_LIMIT_MAX] = 2
    settings[InquirySettingKey.RATE_LIMIT_WINDOW_MINUTES] = 60
    service.repository.count_from_address_since.return_value = 1
    before = datetime.now(UTC)

    await service.submit(form(), ip_address="203.0.113.7")

    address, since = service.repository.count_from_address_since.call_args.args
    assert address == "203.0.113.7"
    assert 59 * 60 <= (before - since).total_seconds() <= 61 * 60


async def test_a_window_under_a_minute_counts_one_minute(service, settings) -> None:
    settings[InquirySettingKey.RATE_LIMIT_WINDOW_MINUTES] = 0
    before = datetime.now(UTC)

    await service.submit(form(), ip_address="203.0.113.7")

    _, since = service.repository.count_from_address_since.call_args.args
    assert 50 <= (before - since).total_seconds() <= 70


async def test_a_limit_of_zero_turns_it_off(service, settings) -> None:
    settings[InquirySettingKey.RATE_LIMIT_MAX] = 0
    service.repository.count_from_address_since.return_value = 1000

    await service.submit(form(), ip_address="203.0.113.7")

    service.repository.count_from_address_since.assert_not_awaited()
    service.repository.create.assert_awaited_once()


async def test_a_caller_without_an_address_is_let_through(service) -> None:
    await service.submit(form(), ip_address=None)

    service.settings.integer.assert_not_awaited()
    service.repository.create.assert_awaited_once()


def test_the_defaults_match_bwin() -> None:
    assert (DEFAULT_RATE_LIMIT_MAX, DEFAULT_RATE_LIMIT_WINDOW_MINUTES) == (5, 15)


# -- Reading the inbox ----------------------------------------------------------


async def test_the_inbox_filters_as_asked(service) -> None:
    service.repository.paginate.return_value = ([], 0)
    since = datetime(2026, 12, 1, tzinfo=UTC)

    await service.list_inquiries(
        MagicMock(),
        search="jane",
        status=InquiryStatus.NEW,
        interested_in=InterestedIn.WORK,
        form_type="hire-me",
        is_read=False,
        open_only=True,
        date_from=since,
        date_to=since,
    )

    kwargs = service.repository.paginate.call_args.kwargs
    filters = {(f.field, f.operator.value) for f in kwargs["filters"]}
    assert filters == {
        ("status", "eq"),
        ("interested_in", "has"),
        ("type", "eq"),
        ("is_read", "eq"),
        ("status", "not_in"),
        ("created_at", "gte"),
        ("created_at", "lte"),
    }
    assert Filter.has("interested_in", "work") in kwargs["filters"]
    assert kwargs["search_fields"] == ["full_name", "email", "phone"]


async def test_an_unfiltered_inbox_has_no_filters(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_inquiries(MagicMock())

    assert service.repository.paginate.call_args.kwargs["filters"] == []


async def test_the_counts_add_up(service) -> None:
    service.repository.count_by_status.return_value = {"new": 3, "spam": 1}
    service.repository.count_unread.return_value = 2
    service.repository.count_open.return_value = 3
    service.repository.count_by_interest.return_value = {"work": 4}
    service.repository.count_by_type.return_value = {"contact-us": 4}

    statistics = await service.statistics()

    assert (statistics.total, statistics.unread, statistics.open) == (4, 2, 3)
    assert statistics.by_interest == {"work": 4}


async def test_opening_an_unread_inquiry_marks_it_read(service) -> None:
    inquiry = make_inquiry()
    service.repository.get_or_raise.return_value = inquiry

    opened = await service.open(inquiry.id, actor=STAFF)

    assert opened.is_read is True
    assert opened.read_by == STAFF.id
    assert opened.read_at is not None
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.VIEW
    assert record.kwargs["new_values"] == {"first_view": True}
    service.session.commit.assert_awaited_once()


async def test_opening_it_again_is_logged_but_changes_nothing(service) -> None:
    read_at = datetime(2026, 12, 1, tzinfo=UTC)
    inquiry = make_inquiry(is_read=True, read_at=read_at, read_by=uuid.uuid4())
    service.repository.get_or_raise.return_value = inquiry

    await service.open(inquiry.id, actor=STAFF)

    service.repository.update.assert_not_awaited()
    assert inquiry.read_at == read_at
    assert service.activity.record.call_args.kwargs["new_values"] == {
        "first_view": False
    }


# -- Handling -------------------------------------------------------------------


async def test_a_status_change_keeps_the_note_unless_it_is_sent(service) -> None:
    inquiry = make_inquiry(notes="Called back.")
    service.repository.get_or_raise.return_value = inquiry

    await service.change_status(
        inquiry.id, InquiryStatusUpdate(status=InquiryStatus.CONTACTED), actor=STAFF
    )

    assert (inquiry.status, inquiry.notes) == ("contacted", "Called back.")
    assert inquiry.updated_by == STAFF.id
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.STATUS_CHANGE
    assert record.kwargs["old_values"] == {"status": "new"}
    assert record.kwargs["new_values"] == {"status": "contacted"}
    description = record.kwargs["description"]
    assert description.key == "activity.inquiries.status_changed"
    assert description.params["status"].key == "labels.inquiry_status.contacted"


async def test_a_status_change_clears_a_note_sent_as_null(service) -> None:
    inquiry = make_inquiry(notes="Called back.")
    service.repository.get_or_raise.return_value = inquiry

    await service.change_status(
        inquiry.id,
        InquiryStatusUpdate.model_validate({"status": "new", "notes": None}),
    )

    assert inquiry.notes is None
    assert service.activity.record.call_args.kwargs["new_values"] == {"notes": None}


async def test_the_same_status_again_writes_nothing(service) -> None:
    inquiry = make_inquiry()
    service.repository.get_or_raise.return_value = inquiry

    same = await service.change_status(
        inquiry.id, InquiryStatusUpdate(status=InquiryStatus.NEW), actor=STAFF
    )

    assert same is inquiry
    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_correction_changes_only_what_it_sends(service) -> None:
    inquiry = make_inquiry()
    service.repository.get_or_raise.return_value = inquiry

    await service.update(
        inquiry.id,
        InquiryUpdate.model_validate(
            {"phone": "01812 000111", "interested_in": ["collaboration"]}
        ),
        actor=STAFF,
    )

    assert inquiry.phone == "+8801812000111"
    assert inquiry.interested_in == ["collaboration"]
    assert inquiry.full_name == "Jane Doe"
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.UPDATE
    assert record.kwargs["old_values"] == {
        "phone": "+8801712345678",
        "interested_in": ["work"],
    }


async def test_a_correction_that_changes_nothing_writes_nothing(service) -> None:
    inquiry = make_inquiry()
    service.repository.get_or_raise.return_value = inquiry

    await service.update(inquiry.id, InquiryUpdate.model_validate({}), actor=STAFF)
    await service.update(
        inquiry.id, InquiryUpdate.model_validate({"full_name": "Jane Doe"})
    )

    service.repository.update.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_an_inquiry_goes_back_on_the_unread_pile(service) -> None:
    inquiry = make_inquiry(is_read=True)
    service.repository.get_or_raise.return_value = inquiry

    await service.mark_unread(inquiry.id, actor=STAFF)

    assert inquiry.is_read is False
    description = service.activity.record.call_args.kwargs["description"]
    assert description.key == "activity.inquiries.marked_unread"


async def test_an_unread_inquiry_marked_unread_is_left_alone(service) -> None:
    inquiry = make_inquiry(is_read=False)
    service.repository.get_or_raise.return_value = inquiry

    await service.mark_unread(inquiry.id, actor=STAFF)

    service.repository.update.assert_not_awaited()


async def test_a_deleted_inquiry_is_logged_without_the_visitors_words(
    service,
) -> None:
    inquiry = make_inquiry(user_agent="QA browser")
    service.repository.get_or_raise.return_value = inquiry

    await service.delete(inquiry.id, actor=STAFF)

    service.repository.soft_delete.assert_awaited_once_with(inquiry)
    old_values = service.activity.record.call_args.kwargs["old_values"]
    assert old_values["email"] == "jane@example.com"
    assert "message" not in old_values
    assert "user_agent" not in old_values
    service.session.commit.assert_awaited_once()


async def test_a_deleted_inquiry_is_restored(service) -> None:
    inquiry = make_inquiry()
    service.repository.get_or_raise.return_value = inquiry

    restored = await service.restore(inquiry.id, actor=STAFF)

    assert restored is inquiry
    assert service.repository.get_or_raise.call_args.kwargs == {"include_deleted": True}
    assert service.activity.record.call_args.args[0] == ActivityAction.RESTORE


# -- The settings it reads ----------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("7", 7), ("-1", -1), (None, 5), ("seven", 5), ("2.5", 5)],
)
async def test_an_integer_setting_falls_back_to_its_default(stored, expected) -> None:
    settings = SettingService(AsyncMock())
    settings.repository = AsyncMock()
    settings.repository.get_by_key.return_value = Setting(
        key="qa_limit", value=stored, value_type="integer"
    )

    assert await settings.integer("qa_limit", 5) == expected


async def test_a_missing_integer_setting_is_its_default() -> None:
    settings = SettingService(AsyncMock())
    settings.repository = AsyncMock()
    settings.repository.get_by_key.return_value = None

    assert await settings.integer("qa_missing", 15) == 15
