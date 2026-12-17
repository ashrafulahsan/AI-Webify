"""Request and response schemas for announcements.

Text is written in the request language and read in the reader's: the
response schemas swap in each field's label. The rules that compare fields
with each other or with the stored row - the audience, the button's two
halves, what an active announcement must show - are the service's, so a
partial update is checked as the announcement would be after it.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.announcements.constants import (
    ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH,
    ANNOUNCEMENT_CONTENT_MAX_LENGTH,
    ANNOUNCEMENT_LINK_MAX_LENGTH,
    ANNOUNCEMENT_TITLE_MAX_LENGTH,
    LABEL_FIELDS,
    MAX_ANNOUNCEMENT_ROLES,
    AnnouncementContentType,
    AnnouncementPlacement,
    announcement_label_key,
    content_type_label,
    placement_label,
)
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.modules.menus.schemas.menu import clean_link
from app.modules.roles.schemas.role import RoleSummary

IMAGE_DESCRIPTION = (
    "For `image`: a library image, by id, from "
    "`GET /media/picker?accept=image`. To upload one in the same step, use "
    "`POST /announcements/{announcement_id}/image` instead."
)

# -- Cleaning ---------------------------------------------------------------


def clean_title(value: str) -> str:
    """Collapse runs of whitespace; refuse a title that is only whitespace."""
    title = " ".join(value.split())
    if not title:
        # Translated through `validation.title_blank`.
        raise PydanticCustomError("title_blank", "The title cannot be blank.")
    return title


def blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


def unique_roles(value: Any) -> Any:
    """Drop repeated ids, keeping the order given."""
    if isinstance(value, list):
        return list(dict.fromkeys(value))
    return value


class _AnnouncementFields(BaseModel):
    """Validators shared by the create and update payloads."""

    @field_validator("title", check_fields=False)
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None

    @field_validator("content", "button_text", check_fields=False)
    @classmethod
    def _blank_text(cls, value: str | None) -> str | None:
        return blank_to_none(value)

    @field_validator("image_link", "button_link", check_fields=False)
    @classmethod
    def _check_link(cls, value: str | None) -> str | None:
        return clean_link(value)

    @field_validator("role_ids", mode="before", check_fields=False)
    @classmethod
    def _unique_roles(cls, value: Any) -> Any:
        return unique_roles(value)


# -- Requests ---------------------------------------------------------------


class AnnouncementCreate(_AnnouncementFields):
    """A new announcement, written in the request language.

    Saved switched off unless `is_active` says otherwise; switching it on
    runs the same checks as `POST /announcements/{id}/activate`.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Our new portfolio is live",
                "placement": "header",
                "content_type": "text",
                "content": "Have a look at the projects we finished this year.",
                "button_text": "See the work",
                "button_link": "/portfolio",
                "is_dismissible": True,
                "for_guests": True,
                "role_ids": [],
                "is_active": True,
            }
        }
    )

    title: str = Field(min_length=1, max_length=ANNOUNCEMENT_TITLE_MAX_LENGTH)
    placement: AnnouncementPlacement
    content_type: AnnouncementContentType = AnnouncementContentType.TEXT
    content: str | None = Field(
        default=None,
        max_length=ANNOUNCEMENT_CONTENT_MAX_LENGTH,
        description="For `text`: what the announcement says.",
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    image_link: str | None = Field(
        default=None,
        max_length=ANNOUNCEMENT_LINK_MAX_LENGTH,
        description="For `image`: where clicking the image goes - an internal "
        "path (`/offers`) or a full URL. Optional.",
    )
    button_text: str | None = Field(
        default=None,
        max_length=ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH,
        description="Optional button. Needs `button_link` as well.",
    )
    button_link: str | None = Field(
        default=None,
        max_length=ANNOUNCEMENT_LINK_MAX_LENGTH,
        description="An internal path or a full URL.",
    )
    is_dismissible: bool = Field(
        default=True, description="Whether a visitor may close it."
    )
    for_guests: bool = Field(
        default=False, description="Show to visitors who are not signed in."
    )
    role_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=MAX_ANNOUNCEMENT_ROLES,
        description="Roles to show it to, from `GET /roles`.",
    )
    is_active: bool = Field(default=False, description="Activate on save.")


class AnnouncementUpdate(_AnnouncementFields):
    """Changing an announcement; only the fields sent change.

    `role_ids`, when sent, replaces the whole list. Null leaves the title,
    placement, content type and switches as they are, and empties the
    others. Text is written in the request language.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=ANNOUNCEMENT_TITLE_MAX_LENGTH
    )
    placement: AnnouncementPlacement | None = None
    content_type: AnnouncementContentType | None = None
    content: str | None = Field(
        default=None, max_length=ANNOUNCEMENT_CONTENT_MAX_LENGTH
    )
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    image_link: str | None = Field(
        default=None, max_length=ANNOUNCEMENT_LINK_MAX_LENGTH
    )
    button_text: str | None = Field(
        default=None, max_length=ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH
    )
    button_link: str | None = Field(
        default=None, max_length=ANNOUNCEMENT_LINK_MAX_LENGTH
    )
    is_dismissible: bool | None = None
    for_guests: bool | None = None
    role_ids: list[uuid.UUID] | None = Field(
        default=None, max_length=MAX_ANNOUNCEMENT_ROLES
    )
    is_active: bool | None = None


class AnnouncementImageChoice(BaseModel):
    """An image already in the media library, to be what an announcement
    shows."""

    media_id: uuid.UUID = Field(
        description="A live library image within the reach of your "
        "`media.view` grant: from `GET /media/picker?accept=image`."
    )


# -- Responses -------------------------------------------------------------


class _LocalizedAnnouncement(BaseModel):
    """Swaps the stored text for the reader's language, and names the enums.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    placement: str
    placement_label: str = Field(
        default="", description="The placement, in the request language."
    )
    content_type: str
    content_type_label: str = Field(
        default="", description="The content type, in the request language."
    )
    content: str | None
    image_link: str | None
    button_text: str | None
    button_link: str | None
    is_dismissible: bool
    updated_at: datetime

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedAnnouncement":
        for field in LABEL_FIELDS:
            stored = getattr(self, field)
            if stored is None:
                # Emptied: no language shows it.
                continue
            key = announcement_label_key(self.id, field)
            setattr(self, field, lookup_or(key, stored) or stored)
        self.placement_label = placement_label(self.placement).render()
        self.content_type_label = content_type_label(self.content_type).render()
        return self


class AnnouncementRead(_LocalizedAnnouncement):
    """An announcement as the admin panel edits it."""

    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The image's library file: title, alternative text, size."
    )
    for_guests: bool
    roles: list[RoleSummary] = Field(
        description="The roles it is shown to, highest first."
    )
    is_active: bool
    activated_at: datetime | None
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    deleted_at: datetime | None


class AnnouncementPublicRead(_LocalizedAnnouncement):
    """An announcement, shaped for the website.

    Active by construction, so there is no `is_active`, and the audience and
    the admin audit trail are left off. `updated_at` is there so a browser
    that remembers a dismissal can show the announcement again once it has
    been edited.
    """

    image: MediaPublicRead | None = Field(
        default=None,
        validation_alias="image_media",
        description="The image, for an `image` announcement.",
    )


class ActiveAnnouncements(BaseModel):
    """What the caller should see right now: one per placement, or null."""

    popup: AnnouncementPublicRead | None = None
    header: AnnouncementPublicRead | None = None
    footer: AnnouncementPublicRead | None = None
