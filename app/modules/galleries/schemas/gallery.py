"""Request and response schemas for galleries."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.galleries.constants import (
    GALLERY_NAME_MAX_LENGTH,
    GALLERY_SLUG_MAX_LENGTH,
    MAX_GALLERY_ITEMS,
    GalleryStatus,
    gallery_label_key,
    status_label,
)
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead

MEDIA_IDS_DESCRIPTION = (
    "Library file ids, in display order: images, documents or videos. Each "
    "must be a live file within the reach of your `media.view` grant."
)


def _clean_name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        # Translated through `validation.name_blank`.
        raise PydanticCustomError("name_blank", "The name cannot be blank.")
    return name


def _unique(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    if len(set(ids)) != len(ids):
        # Translated through `validation.ids_repeated`.
        raise PydanticCustomError("ids_repeated", "An id is listed twice.")
    return ids


class GalleryCreate(BaseModel):
    """A new gallery, optionally with its files.

    `name` and `description` are stored as the request language's wording.
    """

    name: str = Field(
        min_length=1, max_length=GALLERY_NAME_MAX_LENGTH, examples=["Summer 2026"]
    )
    description: str | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=GALLERY_SLUG_MAX_LENGTH,
        description="Optional; generated from the name when left out.",
    )
    status: GalleryStatus = GalleryStatus.ACTIVE
    cover_media_id: uuid.UUID | None = Field(
        default=None,
        description="An image from the library to show for the gallery; its "
        "first image when left out.",
    )
    media_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=MAX_GALLERY_ITEMS,
        description=MEDIA_IDS_DESCRIPTION,
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("media_ids")
    @classmethod
    def _check_ids(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        return _unique(ids)


class GalleryUpdate(BaseModel):
    """Partial update; omitted fields are left alone.

    `cover_media_id: null` goes back to the first image. `name` and
    `description` change the wording in the request language only. The files
    are changed through `/galleries/{gallery_id}/items`.
    """

    name: str | None = Field(
        default=None, min_length=1, max_length=GALLERY_NAME_MAX_LENGTH
    )
    description: str | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=GALLERY_SLUG_MAX_LENGTH,
        description="A new address. Anything linking to the old one stops "
        "finding it.",
    )
    status: GalleryStatus | None = None
    cover_media_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return _clean_name(value) if value is not None else None


class GalleryItemsReplace(BaseModel):
    """A gallery's whole set of files, in display order."""

    media_ids: list[uuid.UUID] = Field(
        max_length=MAX_GALLERY_ITEMS,
        description=f"{MEDIA_IDS_DESCRIPTION} Files left out are taken out of "
        "the gallery (they stay in the library); `[]` empties it.",
    )

    @field_validator("media_ids")
    @classmethod
    def _check_ids(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        return _unique(ids)


class GalleryItemsAdd(BaseModel):
    """Files to add at the end of a gallery."""

    media_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_GALLERY_ITEMS,
        description=f"{MEDIA_IDS_DESCRIPTION} Files already in the gallery "
        "are left where they are.",
    )

    @field_validator("media_ids")
    @classmethod
    def _check_ids(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        return _unique(ids)


class _LocalizedGallery(BaseModel):
    """Swaps the stored name and description for the reader's language."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedGallery":
        self.name = lookup_or(gallery_label_key(self.slug), self.name) or self.name
        self.description = lookup_or(
            gallery_label_key(self.slug, "description"), self.description
        )
        if "status_label" in type(self).model_fields:
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class GalleryItemRead(BaseModel):
    """One file of a gallery, where it stands."""

    model_config = ConfigDict(from_attributes=True)

    media_id: uuid.UUID
    sort_order: int
    media: MediaBrief


class GallerySummary(_LocalizedGallery):
    """A gallery in a list: its cover and size, not its files."""

    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    cover_media_id: uuid.UUID | None = Field(
        description="The chosen cover; null when the first image stands in."
    )
    cover: MediaBrief | None = Field(description="The cover to show, if any.")
    item_count: int
    created_at: datetime
    updated_at: datetime


class GalleryRead(GallerySummary):
    """A gallery as the admin panel edits it, with its files in order."""

    items: list[GalleryItemRead] = Field(default_factory=list)
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None


class GalleryPublicSummary(_LocalizedGallery):
    """A gallery in the website's list: no status, no audit trail."""

    cover: MediaPublicRead | None
    item_count: int = Field(validation_alias="live_item_count")


class GalleryPublicRead(GalleryPublicSummary):
    """A gallery as the website shows it: its files, in order."""

    items: list[MediaPublicRead] = Field(
        default_factory=list, validation_alias="live_media"
    )
