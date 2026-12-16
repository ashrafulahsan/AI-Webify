"""Request and response schemas for categories."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from app.core.i18n import lookup_or
from app.modules.categories.constants import (
    CATEGORY_NAME_MAX_LENGTH,
    CATEGORY_SLUG_MAX_LENGTH,
    MAX_CATEGORY_CUSTOM_FIELDS,
    CategoryStatus,
    category_label_key,
    status_label,
)
from app.modules.categories.schemas.category_type import (
    CategoryTypePublicSummary,
    CategoryTypeSummary,
)
from app.modules.categories.schemas.common import clean_name
from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.shared.custom_fields.schemas import (
    CustomFieldInput,
    CustomFieldRead,
    public_custom_fields,
)
from app.shared.schemas.pagination import Page

CUSTOM_FIELDS_DESCRIPTION = (
    "The category's whole set of custom fields, in form order. Sending it "
    "replaces the set: fields left out are removed, fields with an `id` are "
    "updated, the rest are added. Omit it to leave the fields alone."
)
IMAGE_DESCRIPTION = (
    "An image from the media library, by id: one you can see there with "
    "`media.view`. To upload a new picture in one step instead, use "
    "`POST /categories/{category_id}/image`."
)


class CategoryCreate(BaseModel):
    """A new category.

    `parent_category_id` is optional; leave it out for a top-level category.
    A parent must belong to the same type. `name` and `description` are
    stored as the request language's wording.
    """

    name: str = Field(
        min_length=1, max_length=CATEGORY_NAME_MAX_LENGTH, examples=["Web Design"]
    )
    description: str | None = None
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    category_type_id: uuid.UUID
    parent_category_id: uuid.UUID | None = None
    sort_order: int | None = Field(
        default=None,
        ge=0,
        description="Position among its siblings; after the last one when left out.",
    )
    status: CategoryStatus = CategoryStatus.ACTIVE
    is_featured: bool = False
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=CATEGORY_SLUG_MAX_LENGTH,
        description="Optional; generated from the name when left out.",
    )
    custom_fields: list[CustomFieldInput] | None = Field(
        default=None,
        max_length=MAX_CATEGORY_CUSTOM_FIELDS,
        description=CUSTOM_FIELDS_DESCRIPTION,
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return clean_name(value)


class CategoryUpdate(BaseModel):
    """Partial update; omitted fields are left alone.

    `parent_category_id: null` moves the category to the top level, and
    `image_media_id: null` removes its picture; leaving a field out keeps it
    as it is. `name` and `description` change the wording in the request language
    only.
    """

    name: str | None = Field(
        default=None, min_length=1, max_length=CATEGORY_NAME_MAX_LENGTH
    )
    description: str | None = None
    image_media_id: uuid.UUID | None = Field(
        default=None, description=IMAGE_DESCRIPTION
    )
    category_type_id: uuid.UUID | None = None
    parent_category_id: uuid.UUID | None = None
    sort_order: int | None = Field(default=None, ge=0)
    status: CategoryStatus | None = None
    is_featured: bool | None = None
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=CATEGORY_SLUG_MAX_LENGTH,
        description="A new address. Anything linking to the old one stops "
        "finding it.",
    )
    custom_fields: list[CustomFieldInput] | None = Field(
        default=None,
        max_length=MAX_CATEGORY_CUSTOM_FIELDS,
        description=CUSTOM_FIELDS_DESCRIPTION,
    )

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return clean_name(value) if value is not None else None


class _LocalizedCategory(BaseModel):
    """Swaps the stored name and description for the reader's language.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    name: str
    slug: str

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedCategory":
        self.name = lookup_or(category_label_key(self.slug), self.name) or self.name
        if hasattr(self, "description"):
            self.description = lookup_or(  # type: ignore[attr-defined]
                category_label_key(self.slug, "description"),
                self.description,  # type: ignore[attr-defined]
            )
        if hasattr(self, "status_label"):
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class CategoryRead(_LocalizedCategory):
    """A category as the admin panel edits it."""

    id: uuid.UUID
    description: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    image_media_id: uuid.UUID | None
    image_media: MediaBrief | None = Field(
        description="The picture's library file: title, alternative text, size."
    )
    category_type_id: uuid.UUID
    category_type: CategoryTypeSummary
    parent_category_id: uuid.UUID | None
    sort_order: int
    status: str
    status_label: str = Field(
        default="", description="The status, in the request language."
    )
    is_featured: bool
    is_root: bool
    custom_fields: list[CustomFieldRead] = Field(default_factory=list)
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CategorySummary(_LocalizedCategory):
    """Compact form, for children and breadcrumbs."""

    id: uuid.UUID
    image: str | None
    parent_category_id: uuid.UUID | None
    status: str
    status_label: str = ""
    is_featured: bool
    sort_order: int


class CategoryPublicRead(_LocalizedCategory):
    """A category, shaped for an anonymous website visitor.

    No status (the website only ever sees active categories) and none of the
    admin audit trail.
    """

    id: uuid.UUID
    description: str | None
    image: str | None = Field(description="The picture's URL, if it has one.")
    image_media: MediaPublicRead | None = Field(
        description="The picture with its alternative text and size."
    )
    parent_category_id: uuid.UUID | None
    sort_order: int
    is_featured: bool
    category_type: CategoryTypePublicSummary
    custom_fields: dict[str, Any] = Field(
        default_factory=dict,
        description="`{field_key: value}` in form order, each value typed: a "
        "number, a boolean, a list for a checkbox, otherwise text; null when "
        "blank.",
    )

    @field_validator("custom_fields", mode="before")
    @classmethod
    def _typed_fields(cls, value: Any) -> Any:
        return public_custom_fields(value)


class CategoryChildrenPage(Page[CategoryPublicRead]):
    """A page of one category's children, with that parent category itself.

    `parent` saves the website a second call for the branch's own name,
    image and custom fields - a section heading over its options, say.
    """

    parent: CategoryPublicRead = Field(
        description="The category named by the slug, with its custom fields."
    )


class CategoryNode(_LocalizedCategory):
    """One category with its descendants, for rendering a menu in one call."""

    id: uuid.UUID
    description: str | None
    image: str | None
    status: str
    status_label: str = ""
    is_featured: bool
    parent_category_id: uuid.UUID | None
    sort_order: int
    children: list["CategoryNode"] = Field(default_factory=list)


class CategoryImageChoice(BaseModel):
    """An image already in the media library, to be a category's picture."""

    media_id: uuid.UUID = Field(
        description="A live library image within the reach of your "
        "`media.view` grant: from `GET /media/picker?accept=image`."
    )


class CategoryMove(BaseModel):
    """Re-parent a category on its own, without touching anything else."""

    parent_category_id: uuid.UUID | None = Field(
        default=None, description="Null moves the category to the top level."
    )


class CategoryReorder(BaseModel):
    """Every sibling's id, in the order they should appear."""

    ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Every live sibling category's id, this one included, in "
        "the desired order.",
    )

    @field_validator("ids")
    @classmethod
    def _no_duplicates(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(ids)) != len(ids):
            # Translated through `validation.ids_repeated`.
            raise PydanticCustomError("ids_repeated", "An id is listed twice.")
        return ids


class CategoryCustomFieldsReplace(BaseModel):
    """The whole set of a category's custom fields, in form order."""

    custom_fields: list[CustomFieldInput] = Field(
        max_length=MAX_CATEGORY_CUSTOM_FIELDS,
        description="Replaces the set: fields left out are removed, fields "
        "with an `id` are updated, the rest are added. `[]` removes them all.",
    )


CategoryNode.model_rebuild()
