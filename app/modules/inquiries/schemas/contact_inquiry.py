"""Request and response schemas for contact inquiries.

Shape rules live here, as in bwin: a well-formed email, one of the form's
options, a form name that is a slug. FastAPI turns a failure into a 422
naming the field, and each error type has its `validation.*` key. The
service keeps the rules that need the database.
"""

import re
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.inquiries.constants import (
    DEFAULT_INQUIRY_TYPE,
    INQUIRY_MESSAGE_MAX_LENGTH,
    INQUIRY_NAME_MAX_LENGTH,
    INQUIRY_NOTES_MAX_LENGTH,
    INQUIRY_PHONE_MAX_LENGTH,
    INQUIRY_TYPE_MAX_LENGTH,
    INQUIRY_TYPE_PATTERN,
    InquiryStatus,
    InterestedIn,
    interest_label,
    status_label,
)
from app.modules.users.constants import normalize_email, normalize_phone
from app.shared.schemas.types import Email

# -- Cleaning ---------------------------------------------------------------


def form_type_from_url(value: Any) -> Any:
    """Reduce what the client sent to the form's slug.

    The type is the last segment of the page's URL, so a client may send the
    slug (`hire-me`), a path (`/hire-me/`) or the whole address
    (`https://example.com/hire-me?ref=x`); all three name the same form.
    Anything else is left for the pattern check to refuse.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    path = urlsplit(text).path if "://" in text else text
    path = path.split("?", 1)[0].split("#", 1)[0]
    segments = [segment for segment in path.split("/") if segment]
    return segments[-1].lower() if segments else ""


def check_form_type(value: str) -> str:
    if not re.fullmatch(INQUIRY_TYPE_PATTERN, value):
        # Translated through `validation.inquiry_type_invalid`.
        raise PydanticCustomError(
            "inquiry_type_invalid",
            "Name the form by its page's address, for example 'contact-us'.",
        )
    return value


def interests_as_list(value: Any) -> Any:
    """Take one option as well as a list, so a single-select form works,
    and drop repeats, keeping the order picked."""
    if isinstance(value, str):
        value = [value]
    if isinstance(value, list | tuple):
        unique: list[Any] = []
        for item in value:
            if item not in unique:
                unique.append(item)
        return unique
    return value


def clean_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise PydanticCustomError("name_blank", "The name cannot be blank.")
    return name


def blank_to_none(value: str | None) -> str | None:
    """An empty box is "nothing written", stored as null rather than ''."""
    if value is None:
        return None
    return value.strip() or None


#: Every interest list: at least one option, no more than there are.
INTERESTS_FIELD: dict[str, Any] = {"min_length": 1, "max_length": len(InterestedIn)}


# -- Requests ---------------------------------------------------------------


class InquiryCreate(BaseModel):
    """What a contact form posts.

    `status`, `notes`, `ip_address` and `is_read` are absent on purpose: they
    are ours to set. Accepting them would let anyone file an inquiry already
    marked converted, or write an internal note.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "full_name": "Jane Doe",
                "email": "jane@example.com",
                "phone": "+8801712345678",
                "type": "contact-us",
                "interested_in": ["work", "collaboration"],
                "message": "I would like to talk about a project.",
            }
        }
    )

    full_name: str = Field(min_length=1, max_length=INQUIRY_NAME_MAX_LENGTH)
    email: Email = Field(description="Checked, then stored in lower case.")
    phone: str = Field(
        min_length=1,
        max_length=INQUIRY_PHONE_MAX_LENGTH,
        description="Stored as E.164: a local `01712-345678` becomes "
        "`+8801712345678`.",
    )
    type: str = Field(
        default=DEFAULT_INQUIRY_TYPE,
        max_length=INQUIRY_TYPE_MAX_LENGTH,
        description="Which form: the last segment of its page's URL, e.g. "
        "`contact-us`. A path or a full URL is reduced to that segment.",
    )
    interested_in: list[InterestedIn] = Field(
        **INTERESTS_FIELD,
        description="One or more of the form's options; a single value is "
        "taken as a list of one, and repeats are dropped.",
    )
    message: str | None = Field(
        default=None,
        max_length=INQUIRY_MESSAGE_MAX_LENGTH,
        description="Optional; blank is stored as null.",
    )

    @field_validator("full_name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, value: str) -> str:
        return normalize_phone(value)

    @field_validator("type", mode="before")
    @classmethod
    def _type_from_url(cls, value: Any) -> Any:
        return form_type_from_url(value)

    @field_validator("type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        return check_form_type(value)

    @field_validator("interested_in", mode="before")
    @classmethod
    def _interests_as_list(cls, value: Any) -> Any:
        return interests_as_list(value)

    @field_validator("message")
    @classmethod
    def _blank_message(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class InquiryStatusUpdate(BaseModel):
    """Moving an inquiry along."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"status": "contacted", "notes": "Called back on Monday."}
        }
    )

    status: InquiryStatus = Field(description="The new handling state.")
    notes: str | None = Field(
        default=None,
        max_length=INQUIRY_NOTES_MAX_LENGTH,
        description="The internal note, replacing what is there. Leave the "
        "field out to keep the note; send null to clear it.",
    )

    @field_validator("notes")
    @classmethod
    def _blank_notes(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class InquiryUpdate(BaseModel):
    """Correcting an inquiry's details, say after a phone call.

    Only the fields sent change. The name, email, phone and options cannot
    be emptied; the message and notes can, with null.
    """

    full_name: str | None = Field(
        default=None, min_length=1, max_length=INQUIRY_NAME_MAX_LENGTH
    )
    email: Email | None = None
    phone: str | None = Field(
        default=None, min_length=1, max_length=INQUIRY_PHONE_MAX_LENGTH
    )
    interested_in: list[InterestedIn] | None = Field(default=None, **INTERESTS_FIELD)
    message: str | None = Field(default=None, max_length=INQUIRY_MESSAGE_MAX_LENGTH)
    notes: str | None = Field(default=None, max_length=INQUIRY_NOTES_MAX_LENGTH)

    @field_validator("full_name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return clean_name(value) if value is not None else None

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str | None) -> str | None:
        return normalize_email(value) if value is not None else None

    @field_validator("phone")
    @classmethod
    def _check_phone(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None else None

    @field_validator("interested_in", mode="before")
    @classmethod
    def _interests_as_list(cls, value: Any) -> Any:
        return interests_as_list(value)

    @field_validator("message", "notes")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)

    @model_validator(mode="after")
    def _required_stay(self) -> "InquiryUpdate":
        """A required detail sent as null would empty a NOT NULL column."""
        for name in ("full_name", "email", "phone", "interested_in"):
            if name in self.model_fields_set and getattr(self, name) is None:
                # Translated through `validation.inquiry_field_required`.
                raise PydanticCustomError(
                    "inquiry_field_required",
                    "'{field}' cannot be emptied.",
                    {"field": name},
                )
        return self


# -- Responses --------------------------------------------------------------


class InterestOption(BaseModel):
    """One of the form's options, named in the request language."""

    value: str
    label: str


def interest_options(values: list[str]) -> list[InterestOption]:
    return [
        InterestOption(value=value, label=interest_label(value).render())
        for value in values
    ]


class InquirySummary(BaseModel):
    """One row of the inbox.

    `notes` is not here: a listing is the screen most likely to be on a
    shared display, and an internal note about a named person does not
    belong on one.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str
    phone: str
    type: str
    interested_in: list[str]
    interests: list[InterestOption] = Field(
        default_factory=list,
        description="`interested_in` in the order picked, each with its name "
        "in the request language.",
    )
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    is_read: bool
    read_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _localize(self) -> "InquirySummary":
        self.interests = interest_options(self.interested_in)
        self.status_label = status_label(self.status).render()
        return self


class InquiryRead(InquirySummary):
    """One inquiry, opened on its own page."""

    message: str | None
    notes: str | None
    ip_address: str | None
    user_agent: str | None
    read_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    deleted_at: datetime | None


class InquiryStatistics(BaseModel):
    """Counts for the inbox's dashboard, of live inquiries."""

    total: int
    unread: int
    open: int = Field(description="Not converted, closed or spam.")
    by_status: dict[str, int] = Field(
        default_factory=dict, description="Every status, zero included."
    )
    by_interest: dict[str, int] = Field(
        default_factory=dict,
        description="Inquiries that picked each option. One can pick several, "
        "so these can add up to more than `total`.",
    )
    by_type: dict[str, int] = Field(
        default_factory=dict, description="Inquiries from each form."
    )


class ContactFormRead(BaseModel):
    """What the website needs to draw a contact form."""

    interests: list[InterestOption] = Field(
        description="The options of `interested_in`, named in the request " "language."
    )
    default_type: str = Field(
        default=DEFAULT_INQUIRY_TYPE,
        description="The form a submission without `type` is filed under.",
    )
