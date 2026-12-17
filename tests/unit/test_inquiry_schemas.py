"""What a contact form may send, and how an inquiry reads, with no database.

The form's fields are cleaned and checked in the schemas, as in bwin: the
form named by its page, the options as a list without repeats, blank text
as null, the phone number as E.164. Responses name statuses and options in
the reader's language.
"""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.inquiries.constants import (
    InquiryStatus,
    InterestedIn,
    interest_label,
    status_label,
)
from app.modules.inquiries.models.contact_inquiry import ContactInquiry
from app.modules.inquiries.schemas.contact_inquiry import (
    InquiryCreate,
    InquiryRead,
    InquiryStatusUpdate,
    InquirySummary,
    InquiryUpdate,
    form_type_from_url,
    interests_as_list,
)


def payload(**values) -> dict:
    return {
        "full_name": "Jane Doe",
        "email": "jane@example.com",
        "phone": "+8801712345678",
        "interested_in": ["work"],
        **values,
    }


def error_types(error: ValidationError) -> dict[str, str]:
    return {".".join(map(str, e["loc"])): e["type"] for e in error.errors()}


# -- Cleaning ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "form"),
    [
        ("contact-us", "contact-us"),
        ("/hire-me/", "hire-me"),
        ("https://example.com/en/Hire-Me?ref=home#top", "hire-me"),
        ("about/contact?x=1", "contact"),
        ("  Contact-Us  ", "contact-us"),
        ("/", ""),
    ],
)
def test_a_form_is_named_by_the_last_segment_of_its_page(sent, form) -> None:
    assert form_type_from_url(sent) == form


def test_a_form_name_that_is_not_text_is_left_for_validation() -> None:
    assert form_type_from_url(7) == 7


def test_options_are_a_list_without_repeats_in_the_order_picked() -> None:
    assert interests_as_list("work") == ["work"]
    assert interests_as_list(("work", "collaboration", "work")) == [
        "work",
        "collaboration",
    ]
    assert interests_as_list(None) is None


# -- The form -------------------------------------------------------------------


def test_the_form_is_cleaned_on_the_way_in() -> None:
    form = InquiryCreate.model_validate(
        payload(
            full_name="  Jane Doe ",
            email="Jane@Example.COM",
            phone="01712-345678",
            type="/hire-me/",
            interested_in="collaboration",
            message="  \n ",
        )
    )

    assert form.full_name == "Jane Doe"
    assert form.email == "jane@example.com"
    assert form.phone == "+8801712345678"
    assert form.type == "hire-me"
    assert form.interested_in == [InterestedIn.COLLABORATION]
    assert form.message is None


def test_the_form_defaults_to_contact_us_and_keeps_a_message() -> None:
    form = InquiryCreate.model_validate(payload(message=" Hello "))

    assert form.type == "contact-us"
    assert form.message == "Hello"


@pytest.mark.parametrize(
    ("change", "field", "error_type"),
    [
        ({"full_name": "   "}, "full_name", "name_blank"),
        ({"full_name": ""}, "full_name", "string_too_short"),
        ({"email": "jane"}, "email", "email_invalid"),
        ({"phone": "   "}, "phone", "phone_blank"),
        ({"type": "Contact Us"}, "type", "inquiry_type_invalid"),
        ({"type": "https://example.com/"}, "type", "inquiry_type_invalid"),
        ({"interested_in": []}, "interested_in", "too_short"),
        ({"interested_in": ["astrology"]}, "interested_in.0", "enum"),
        ({"message": "x" * 5001}, "message", "string_too_long"),
    ],
)
def test_the_form_refuses_bad_fields(change, field, error_type) -> None:
    with pytest.raises(ValidationError) as caught:
        InquiryCreate.model_validate(payload(**change))

    assert error_types(caught.value)[field] == error_type


def test_the_form_sets_nothing_the_inbox_owns() -> None:
    form = InquiryCreate.model_validate(
        payload(status="converted", notes="VIP", is_read=True)
    )

    assert not {"status", "notes", "is_read"} & set(form.model_dump())


# -- The inbox's writes ---------------------------------------------------------


def test_a_status_change_tells_a_missing_note_from_a_cleared_one() -> None:
    kept = InquiryStatusUpdate.model_validate({"status": "contacted"})
    cleared = InquiryStatusUpdate.model_validate({"status": "closed", "notes": " "})

    assert "notes" not in kept.model_fields_set
    assert "notes" in cleared.model_fields_set
    assert cleared.notes is None


def test_a_correction_cleans_what_it_sends() -> None:
    update = InquiryUpdate.model_validate(
        {
            "full_name": " Jane ",
            "email": "JANE@example.com",
            "phone": "01812 000111",
            "interested_in": "work",
            "message": "",
        }
    )

    assert update.model_dump(exclude_unset=True) == {
        "full_name": "Jane",
        "email": "jane@example.com",
        "phone": "+8801812000111",
        "interested_in": [InterestedIn.WORK],
        "message": None,
    }


@pytest.mark.parametrize("field", ["full_name", "email", "phone", "interested_in"])
def test_a_correction_cannot_empty_a_required_detail(field) -> None:
    with pytest.raises(ValidationError) as caught:
        InquiryUpdate.model_validate({field: None})

    error = caught.value.errors()[0]
    assert error["type"] == "inquiry_field_required"
    assert error["ctx"] == {"field": field}


def test_a_correction_may_clear_the_message_and_note() -> None:
    update = InquiryUpdate.model_validate({"message": None, "notes": None})

    assert update.model_dump(exclude_unset=True) == {"message": None, "notes": None}


def test_a_blank_name_is_refused_in_a_correction() -> None:
    with pytest.raises(ValidationError) as caught:
        InquiryUpdate.model_validate({"full_name": "  "})

    assert error_types(caught.value)["full_name"] == "name_blank"


# -- Reading ----------------------------------------------------------------


def make_inquiry(**values) -> ContactInquiry:
    now = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    return ContactInquiry(
        id=uuid.uuid4(),
        full_name="Jane Doe",
        email="jane@example.com",
        phone="+8801712345678",
        type="contact-us",
        interested_in=values.pop("interested_in", ["work"]),
        message="Hello",
        status=values.pop("status", InquiryStatus.NEW.value),
        notes="Internal",
        ip_address="203.0.113.7",
        user_agent="QA",
        is_read=False,
        read_at=None,
        read_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
        deleted_at=None,
        **values,
    )


def test_a_listing_names_the_status_and_options() -> None:
    inquiry = make_inquiry(status="contacted", interested_in=["work", "retired_one"])

    token = set_current_language(Language.BN)
    try:
        row = InquirySummary.model_validate(inquiry)
    finally:
        reset_language(token)

    assert row.status_label == "যোগাযোগ করা হয়েছে"
    assert [(i.value, i.label) for i in row.interests] == [
        ("work", "কাজ বা নিয়োগ"),
        # An option since removed still reads as words.
        ("retired_one", "Retired one"),
    ]
    assert "notes" not in row.model_dump()


def test_one_inquiry_shows_its_note_and_provenance() -> None:
    read = InquiryRead.model_validate(make_inquiry())

    assert (read.notes, read.ip_address, read.user_agent) == (
        "Internal",
        "203.0.113.7",
        "QA",
    )


def test_labels_fall_back_to_words() -> None:
    assert status_label("in_progress").fallback == "In progress"
    assert interest_label("not_sure_yet").key == "labels.inquiry_interest.not_sure_yet"


@pytest.mark.parametrize(
    ("status", "is_open"),
    [
        ("new", True),
        ("contacted", True),
        ("in_progress", True),
        ("converted", False),
        ("closed", False),
        ("spam", False),
    ],
)
def test_converted_closed_and_spam_are_no_longer_open(status, is_open) -> None:
    assert make_inquiry(status=status).is_open is is_open
