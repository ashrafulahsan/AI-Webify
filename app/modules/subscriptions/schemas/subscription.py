"""Request and response schemas for the newsletter.

Shape rules live here: a well-formed address in lower case, text trimmed,
a blank box stored as null. FastAPI turns a failure into a 422 naming the
field. The service keeps the rules that need the database.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.constants import Language
from app.modules.subscriptions.constants import (
    SUBSCRIPTION_NAME_MAX_LENGTH,
    SUBSCRIPTION_REASON_MAX_LENGTH,
    SUBSCRIPTION_SOURCE_MAX_LENGTH,
    SubscriptionStatus,
    status_label,
)
from app.modules.users.constants import normalize_email
from app.shared.schemas.types import Email

#: Room for a confirmation token (43 characters) or an unsubscribe token (a
#: UUID, a dot and 64 hex digits), and little more.
TOKEN_MAX_LENGTH = 255


def blank_to_none(value: str | None) -> str | None:
    """An empty box is "nothing given", stored as null rather than ''."""
    if value is None:
        return None
    return value.strip() or None


# -- The website's requests -------------------------------------------------


class SubscribeRequest(BaseModel):
    """What the website's signup form sends."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "reader@example.com",
                "name": "Jane",
                "source": "footer",
            }
        }
    )

    email: Email = Field(description="Checked, then stored in lower case.")
    name: str | None = Field(default=None, max_length=SUBSCRIPTION_NAME_MAX_LENGTH)
    source: str | None = Field(
        default=None,
        max_length=SUBSCRIPTION_SOURCE_MAX_LENGTH,
        description="Where on the website the form was, for the site's own "
        "reporting: `footer`, `homepage-popup`. Free text; `website` when "
        "left out.",
    )
    language: Language | None = Field(
        default=None,
        description="The language to write to the address in. The request's "
        "language when left out.",
    )

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("name", "source")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class ConfirmRequest(BaseModel):
    """The token from a confirmation link."""

    token: str = Field(min_length=1, max_length=TOKEN_MAX_LENGTH)

    @field_validator("token")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


class UnsubscribeRequest(BaseModel):
    """The token from a message's footer, and optionally why."""

    token: str = Field(min_length=1, max_length=TOKEN_MAX_LENGTH)
    reason: str | None = Field(
        default=None,
        max_length=SUBSCRIPTION_REASON_MAX_LENGTH,
        description="Optional: offered, never required.",
    )

    @field_validator("token")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @field_validator("reason")
    @classmethod
    def _blank_reason(cls, value: str | None) -> str | None:
        return blank_to_none(value)


# -- The list's administration ----------------------------------------------


class SubscriptionCreate(BaseModel):
    """An address an administrator adds directly.

    No link is issued and nothing is sent: an administrator entering an
    address asserts that it asked to be here, which `confirmed_at` records,
    and the activity log records who asserted it.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "email": "reader@example.com",
                "name": "Jane",
                "source": "event-signup-sheet",
                "language": "bn",
            }
        }
    )

    email: Email
    name: str | None = Field(default=None, max_length=SUBSCRIPTION_NAME_MAX_LENGTH)
    source: str | None = Field(
        default=None,
        max_length=SUBSCRIPTION_SOURCE_MAX_LENGTH,
        description="`admin` when left out.",
    )
    language: Language | None = Field(
        default=None, description="The default language when left out."
    )

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("name", "source")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class SubscriptionUpdate(BaseModel):
    """Corrections an administrator can make.

    Only the fields sent change; the name and source can be cleared with
    null, while a null address or language is taken as "leave it alone".
    `status` is not here, as in bwin: joining and leaving have their own
    routes, so every move is attributable.
    """

    email: Email | None = None
    name: str | None = Field(default=None, max_length=SUBSCRIPTION_NAME_MAX_LENGTH)
    source: str | None = Field(default=None, max_length=SUBSCRIPTION_SOURCE_MAX_LENGTH)
    language: Language | None = None

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str | None) -> str | None:
        return normalize_email(value) if value is not None else None

    @field_validator("name", "source")
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)


class AdminUnsubscribe(BaseModel):
    """An administrator recording that somebody asked to be taken off."""

    reason: str | None = Field(default=None, max_length=SUBSCRIPTION_REASON_MAX_LENGTH)

    @field_validator("reason")
    @classmethod
    def _blank_reason(cls, value: str | None) -> str | None:
        return blank_to_none(value)


# -- Responses --------------------------------------------------------------


class NewsletterSubscription(BaseModel):
    """What the website shows the holder of a link: the address and where it
    stands, nothing an administrator wrote."""

    model_config = ConfigDict(from_attributes=True)

    email: str
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    confirmed_at: datetime | None
    unsubscribed_at: datetime | None

    @model_validator(mode="after")
    def _localize(self) -> "NewsletterSubscription":
        self.status_label = status_label(self.status).render()
        return self


class SubscriptionSummary(BaseModel):
    """One row of the list."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str | None
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    source: str | None
    language: str
    is_mailable: bool = Field(description="Whether a send would reach it now.")
    confirmed_at: datetime | None
    unsubscribed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _localize(self) -> "SubscriptionSummary":
        self.status_label = status_label(self.status).render()
        return self


class SubscriptionRead(SubscriptionSummary):
    """One subscription in full.

    No token appears here, in any form: the confirmation token exists only
    as a digest, the unsubscribe token is derived, and both are credentials
    an admin screen has no use for.
    """

    confirmation_sent_at: datetime | None
    confirmation_expires_at: datetime | None
    unsubscribe_reason: str | None
    signup_ip: str | None
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    deleted_at: datetime | None


class SubscriptionStatistics(BaseModel):
    """How big the list is and what it is made of, live rows only.

    `mailable` is the number that matters before a send: confirmed
    addresses, not every row.
    """

    total: int
    mailable: int
    pending: int
    subscribed: int
    unsubscribed: int
    bounced: int
    by_source: dict[str, int] = Field(
        default_factory=dict,
        description="Subscriptions from each source; one without a source is "
        "not counted here.",
    )

    @classmethod
    def from_counts(
        cls, by_status: dict[str, int], by_source: dict[str, int]
    ) -> "SubscriptionStatistics":
        counts = {
            status: by_status.get(status.value, 0) for status in SubscriptionStatus
        }
        return cls(
            total=sum(counts.values()),
            mailable=counts[SubscriptionStatus.SUBSCRIBED],
            pending=counts[SubscriptionStatus.PENDING],
            subscribed=counts[SubscriptionStatus.SUBSCRIBED],
            unsubscribed=counts[SubscriptionStatus.UNSUBSCRIBED],
            bounced=counts[SubscriptionStatus.BOUNCED],
            by_source=by_source,
        )
