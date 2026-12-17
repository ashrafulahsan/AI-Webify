"""Request and response schemas for the media library."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.media.constants import (
    MEDIA_ALT_TEXT_MAX_LENGTH,
    MEDIA_TITLE_MAX_LENGTH,
    MediaType,
    MediaUsageKind,
    media_label_key,
    media_type_label,
    media_usage_label,
)


def clean_title(value: str) -> str:
    """Collapse runs of whitespace; refuse a title that is only whitespace."""
    title = " ".join(value.split())
    if not title:
        # Translated through `validation.title_blank`.
        raise PydanticCustomError("title_blank", "The title cannot be blank.")
    return title


def clean_optional(value: str | None) -> str | None:
    """Trimmed text, with blank meaning none."""
    if value is None:
        return None
    return value.strip() or None


class MediaFileUpdate(BaseModel):
    """Partial update of a file's description; the file itself is not changed.

    Each field changes the wording in the request language only. `null` or
    blank clears `alt_text` and `caption`; leaving a field out keeps it.
    """

    title: str | None = Field(
        default=None, min_length=1, max_length=MEDIA_TITLE_MAX_LENGTH
    )
    alt_text: str | None = Field(
        default=None,
        max_length=MEDIA_ALT_TEXT_MAX_LENGTH,
        description="What the image shows, for screen readers.",
    )
    caption: str | None = None

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str | None) -> str | None:
        return clean_title(value) if value is not None else None

    @field_validator("alt_text", "caption")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return clean_optional(value)


class _LocalizedMedia(BaseModel):
    """Swaps the stored title, alt text and caption for the reader's language.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    url: str
    media_type: MediaType

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedMedia":
        self.title = lookup_or(media_label_key(self.id), self.title) or self.title
        for field in ("alt_text", "caption"):
            if field in type(self).model_fields:
                setattr(
                    self,
                    field,
                    lookup_or(media_label_key(self.id, field), getattr(self, field)),
                )
        if "media_type_label" in type(self).model_fields:
            self.media_type_label = media_type_label(  # type: ignore[attr-defined]
                self.media_type
            ).render()
        return self


class MediaFileRead(_LocalizedMedia):
    """A library file as the admin panel manages it."""

    alt_text: str | None
    caption: str | None
    file_name: str = Field(description="The name it was uploaded with.")
    media_type_label: str = Field(
        default="", description="The kind of file, in the request language."
    )
    mime_type: str
    extension: str
    size_bytes: int
    width: int | None = Field(description="Images only, when the file says.")
    height: int | None
    created_by: uuid.UUID | None = Field(description="Who uploaded it.")
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = Field(
        description="When it was moved to the trash; null while in the library."
    )


class MediaBrief(_LocalizedMedia):
    """A file as another record shows it: a category's image, a gallery item."""

    alt_text: str | None
    mime_type: str
    width: int | None
    height: int | None


class MediaPublicRead(_LocalizedMedia):
    """A file as the website renders it: no uploader, no storage details."""

    alt_text: str | None
    caption: str | None
    mime_type: str
    size_bytes: int
    width: int | None
    height: int | None


class MediaPickerItem(_LocalizedMedia):
    """A file as the media picker's grid shows it, for choosing."""

    alt_text: str | None
    media_type_label: str = Field(
        default="", description="The kind of file, in the request language."
    )
    mime_type: str
    extension: str
    size_bytes: int
    width: int | None = Field(description="Images only, when the file says.")
    height: int | None
    created_at: datetime = Field(description="When it was uploaded.")


class MediaUseRead(BaseModel):
    """One live record using a file."""

    model_config = ConfigDict(from_attributes=True)

    kind: MediaUsageKind
    kind_label: str = Field(default="", description="How it is used, translated.")
    record_id: uuid.UUID = Field(
        description="The category's, gallery's or menu item's id."
    )
    name: str = Field(description="The record's name, in the request language.")
    slug: str | None = Field(
        description="The record's slug (a setting's key); null for a menu item."
    )

    @model_validator(mode="after")
    def _label(self) -> "MediaUseRead":
        self.kind_label = media_usage_label(self.kind).render()
        return self
