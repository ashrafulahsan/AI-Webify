"""Request and response schemas for support tickets.

Responses say every enum twice: the value, for code, and its label in the
reader's language, for people. A timeline line and a system message in the
thread are rendered again from their stored key in the reader's language.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.i18n import Message
from app.modules.categories.labels import category_name
from app.modules.support.constants import (
    FEEDBACK_MAX_RATING,
    FEEDBACK_MIN_RATING,
    FEEDBACK_TEXT_MAX_LENGTH,
    TICKET_REASON_MAX_LENGTH,
    TICKET_REMARKS_MAX_LENGTH,
    TICKET_SUBJECT_MAX_LENGTH,
    TICKET_TEXT_MAX_LENGTH,
    TicketPriority,
    TicketSource,
    TicketStatus,
    activity_type_label,
    priority_label,
    source_label,
    status_label,
)


def blank_to_none(value: str | None) -> str | None:
    """An empty box is "nothing given", stored as null rather than ''."""
    if value is None:
        return None
    return value.strip() or None


def _trim(value: Any) -> Any:
    """Trim text before its length is checked, so blanks are too short."""
    return value.strip() if isinstance(value, str) else value


# -- Writes -------------------------------------------------------------------


class TicketCreate(BaseModel):
    """What someone sends to raise a ticket.

    Neither `status` nor `priority` is accepted, as in bwin: a ticket starts
    open, at medium. Letting the requester choose would make "urgent" a
    self-service label and the queue meaningless.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "subject": "My contact form stopped sending",
                "description": "Since this morning the form shows an error.",
                "source": "web",
            }
        }
    )

    subject: str = Field(min_length=1, max_length=TICKET_SUBJECT_MAX_LENGTH)
    description: str = Field(min_length=1, max_length=TICKET_TEXT_MAX_LENGTH)
    category_id: uuid.UUID | None = Field(
        default=None,
        description="A category of the Support Ticket type (`/support/categories`).",
    )
    source: TicketSource = Field(
        default=TicketSource.WEB, description="Where the ticket was raised from."
    )

    @field_validator("subject", "description", mode="before")
    @classmethod
    def _trim_text(cls, value: Any) -> Any:
        return _trim(value)


class AdminTicketCreate(TicketCreate):
    """The desk raising a ticket on someone's behalf.

    Adds what the requester's own form leaves out: an agent taking a call
    knows how urgent it is and who should work it.
    """

    requester_id: uuid.UUID = Field(description="Whom the ticket is for.")
    priority: TicketPriority = TicketPriority.MEDIUM
    assigned_to: uuid.UUID | None = Field(
        default=None, description="Who works it; unassigned when left out."
    )
    source: TicketSource = TicketSource.ADMIN


class TicketUpdate(BaseModel):
    """A ticket's own text. Status, priority and the rest have their own
    routes, which record each move."""

    subject: str | None = Field(
        default=None, min_length=1, max_length=TICKET_SUBJECT_MAX_LENGTH
    )
    description: str | None = Field(
        default=None, min_length=1, max_length=TICKET_TEXT_MAX_LENGTH
    )
    category_id: uuid.UUID | None = Field(
        default=None, description="Null files it under no category."
    )

    @field_validator("subject", "description", mode="before")
    @classmethod
    def _trim_text(cls, value: Any) -> Any:
        return _trim(value)


class _WithReason(BaseModel):
    reason: str | None = Field(default=None, max_length=TICKET_REASON_MAX_LENGTH)

    @field_validator("reason")
    @classmethod
    def _blank_reason(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class TicketAssign(_WithReason):
    assigned_to: uuid.UUID | None = Field(
        description="The new owner, who must work tickets, or null to return "
        "the ticket to the unassigned queue."
    )


class TicketPriorityChange(_WithReason):
    priority: TicketPriority


class TicketCategoryChange(_WithReason):
    category_id: uuid.UUID | None = Field(description="Null: no category.")


class TicketMerge(_WithReason):
    """Fold this ticket into another, which carries on."""

    target_ticket_id: uuid.UUID = Field(
        description="The ticket that takes this one's thread and files."
    )


class TicketReopen(_WithReason):
    pass


class TicketStatusChange(BaseModel):
    status: TicketStatus
    remarks: str | None = Field(default=None, max_length=TICKET_REMARKS_MAX_LENGTH)

    @field_validator("remarks")
    @classmethod
    def _blank_remarks(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class TicketClose(BaseModel):
    remarks: str | None = Field(default=None, max_length=TICKET_REMARKS_MAX_LENGTH)

    @field_validator("remarks")
    @classmethod
    def _blank_remarks(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class TicketEscalate(BaseModel):
    reason: str = Field(
        min_length=1,
        max_length=TICKET_REASON_MAX_LENGTH,
        description="Why this needs attention above whoever works it.",
    )
    assigned_to: uuid.UUID | None = Field(
        default=None, description="Optionally hand it to someone at once."
    )

    @field_validator("reason", mode="before")
    @classmethod
    def _trim_reason(cls, value: Any) -> Any:
        return _trim(value)


class FeedbackCreate(BaseModel):
    rating: int = Field(ge=FEEDBACK_MIN_RATING, le=FEEDBACK_MAX_RATING)
    feedback: str | None = Field(default=None, max_length=FEEDBACK_TEXT_MAX_LENGTH)

    @field_validator("feedback")
    @classmethod
    def _blank_feedback(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class MessageCreate(BaseModel):
    """A reply, from the requester or the desk."""

    message: str = Field(min_length=1, max_length=TICKET_TEXT_MAX_LENGTH)

    @field_validator("message", mode="before")
    @classmethod
    def _trim_message(cls, value: Any) -> Any:
        return _trim(value)


class InternalNoteCreate(MessageCreate):
    """A note the desk keeps from the requester.

    Its own schema and route rather than a flag on the reply, as in bwin:
    whether the requester reads a text must not hang on a boolean a client
    might get wrong. The private route carries its own permission.
    """


# -- Pieces of a response -----------------------------------------------------


class TicketPerson(BaseModel):
    """Who someone is, enough to show them in a row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    avatar_url: str | None = None


class TicketRequester(TicketPerson):
    """The requester, with the address the desk answers."""

    email: str | None = None


class TicketCategoryBrief(BaseModel):
    """The category a ticket is filed under, named in the reader's language."""

    id: uuid.UUID
    name: str
    slug: str

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if isinstance(data, dict) or not hasattr(data, "category_type_id"):
            return data
        return {"id": data.id, "name": category_name(data), "slug": data.slug}


# -- Reads --------------------------------------------------------------------


class TicketSummary(BaseModel):
    """One row of a queue."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_no: str
    subject: str
    category_id: uuid.UUID | None
    requester_id: uuid.UUID
    assigned_to: uuid.UUID | None
    priority: str
    priority_label: str = ""
    status: str
    status_label: str = ""
    source: str
    source_label: str = ""
    is_escalated: bool
    total_replies: int
    attachment_count: int
    satisfaction_rating: int | None
    last_reply_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    # `selectin` on the model, so naming them costs no query per row.
    category: TicketCategoryBrief | None = None
    requester: TicketRequester | None = None
    assignee: TicketPerson | None = None

    @model_validator(mode="after")
    def _labels(self) -> "TicketSummary":
        self.priority_label = priority_label(self.priority).render()
        self.status_label = status_label(self.status).render()
        self.source_label = source_label(self.source).render()
        return self


class TicketRead(TicketSummary):
    """A ticket on its own page."""

    description: str
    first_response_at: datetime | None
    escalated_at: datetime | None
    escalated_by: uuid.UUID | None
    escalation_reason: str | None
    satisfaction_comment: str | None
    merged_into_id: uuid.UUID | None
    merged_at: datetime | None
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None


class MessageRead(BaseModel):
    """A message in the thread; a system line in the reader's language."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    user_id: uuid.UUID | None
    message: str
    is_internal_note: bool
    is_system_message: bool
    created_at: datetime
    updated_at: datetime
    author: TicketPerson | None = None
    message_key: str | None = Field(default=None, exclude=True)
    message_params: dict[str, Any] | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _localize(self) -> "MessageRead":
        if self.message_key:
            self.message = Message.from_stored(
                self.message_key, self.message_params
            ).render()
        return self


class AttachmentRead(BaseModel):
    """An attached file. Where it is stored is not said: the download route
    is the only way to it."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    message_id: uuid.UUID | None
    original_name: str
    file_size: int
    mime_type: str | None
    uploaded_by: uuid.UUID | None
    created_at: datetime
    uploader: TicketPerson | None = None


class AssignmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    assigned_from: uuid.UUID | None
    assigned_to: uuid.UUID | None
    reason: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    assignee: TicketPerson | None = None


class StatusHistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    old_status: str | None
    old_status_label: str | None = None
    new_status: str
    new_status_label: str = ""
    changed_by: uuid.UUID | None
    remarks: str | None
    created_at: datetime

    @model_validator(mode="after")
    def _labels(self) -> "StatusHistoryRead":
        if self.old_status is not None:
            self.old_status_label = status_label(self.old_status).render()
        self.new_status_label = status_label(self.new_status).render()
        return self


class ActivityRead(BaseModel):
    """A line of the timeline, in the reader's language."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    user_id: uuid.UUID | None
    activity_type: str
    activity_type_label: str = ""
    activity_description: str
    metadata: dict[str, Any] | None = Field(
        default=None, validation_alias="activity_metadata"
    )
    created_at: datetime
    actor: TicketPerson | None = None
    description_key: str | None = Field(default=None, exclude=True)
    description_params: dict[str, Any] | None = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def _localize(self) -> "ActivityRead":
        self.activity_type_label = activity_type_label(self.activity_type).render()
        if self.description_key:
            self.activity_description = Message.from_stored(
                self.description_key, self.description_params
            ).render()
        return self


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    rating: int
    feedback: str | None
    submitted_by: uuid.UUID | None
    created_at: datetime


class TicketDetail(BaseModel):
    """Everything one ticket's page shows, in one response.

    Put together on the server: the alternative is several requests for one
    screen, and the internal-note filter has to be applied to the thread and
    the timeline alike.
    """

    ticket: TicketRead
    messages: list[MessageRead] = Field(default_factory=list)
    attachments: list[AttachmentRead] = Field(default_factory=list)
    activities: list[ActivityRead] = Field(default_factory=list)
    status_history: list[StatusHistoryRead] = Field(default_factory=list)
    assignments: list[AssignmentRead] = Field(
        default_factory=list, description="Empty unless the caller is staff."
    )
    feedback: FeedbackRead | None = None


class TicketRules(BaseModel):
    """What a ticket allows, from the settings table, so a form can say so
    before a refusal does."""

    reopen_days: int = Field(
        description="Days after closing a ticket may be reopened: 0 never, "
        "negative without a limit."
    )
    max_upload_mb: int
    max_attachments_per_ticket: int
    allowed_extensions: list[str] = Field(
        description="Lower case, with the dot: `.pdf`."
    )
