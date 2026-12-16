"""Request and response schemas for category types."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.i18n import lookup_or
from app.modules.categories.constants import (
    CATEGORY_NAME_MAX_LENGTH,
    CATEGORY_SLUG_MAX_LENGTH,
    CategoryStatus,
    category_type_label_key,
    status_label,
)
from app.modules.categories.schemas.common import clean_name


class CategoryTypeCreate(BaseModel):
    """A new taxonomy. `slug` is derived from the name when left out.

    `name` and `description` are taken to be in the request language and
    stored as that language's wording.
    """

    name: str = Field(
        min_length=1,
        max_length=CATEGORY_NAME_MAX_LENGTH,
        examples=["Blog Topics"],
    )
    description: str | None = None
    status: CategoryStatus = CategoryStatus.ACTIVE
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=CATEGORY_SLUG_MAX_LENGTH,
        description="Optional; generated from the name when left out.",
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return clean_name(value)


class CategoryTypeUpdate(BaseModel):
    """Partial update; omitted fields are left alone.

    `name` and `description` change the wording in the request language only.
    """

    name: str | None = Field(
        default=None, min_length=1, max_length=CATEGORY_NAME_MAX_LENGTH
    )
    description: str | None = None
    status: CategoryStatus | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=CATEGORY_SLUG_MAX_LENGTH,
        description="A new address. Anything linking to the old one stops "
        "finding it.",
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return clean_name(value) if value is not None else None


class _LocalizedCategoryType(BaseModel):
    """Swaps the stored name and description for the reader's language."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    slug: str

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedCategoryType":
        self.name = lookup_or(category_type_label_key(self.slug), self.name) or (
            self.name
        )
        if hasattr(self, "description"):
            self.description = lookup_or(  # type: ignore[attr-defined]
                category_type_label_key(self.slug, "description"),
                self.description,  # type: ignore[attr-defined]
            )
        if hasattr(self, "status_label"):
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class CategoryTypeRead(_LocalizedCategoryType):
    """A category type as the admin panel sees it."""

    id: uuid.UUID
    description: str | None
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CategoryTypeSummary(_LocalizedCategoryType):
    """Compact form, embedded in a category."""

    id: uuid.UUID
    status: str
    status_label: str = ""


class CategoryTypePublicRead(_LocalizedCategoryType):
    """A category type, shaped for an anonymous website visitor."""

    id: uuid.UUID
    description: str | None


class CategoryTypePublicSummary(_LocalizedCategoryType):
    """The type a public category belongs to."""

    id: uuid.UUID
