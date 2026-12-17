"""Request and response schemas for a list's fields."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.i18n import Message, lookup_or
from app.modules.categories.schemas.category import CategorySummary
from app.modules.lists.constants import (
    ListStatus,
    list_field_label_key,
    status_label,
)
from app.shared.custom_fields.constants import (
    CUSTOM_FIELD_KEY_MAX_LENGTH,
    CUSTOM_FIELD_NAME_MAX_LENGTH,
    MAX_CUSTOM_FIELD_OPTIONS,
    FieldType,
    field_type_label_key,
)

LIST_DESCRIPTION = (
    "The list the field belongs to: an active category of the List Category "
    "type, from `GET /lists`."
)
KEY_DESCRIPTION = (
    "What the website reads an answer by, unique among the list's fields. "
    "Derived from the name when left out: `Job title` becomes `job_title`."
)
OPTIONS_DESCRIPTION = (
    "The choices of a radio, select or checkbox field, in the order shown. "
    "Ignored for every other type."
)


def clean_field_name(value: str) -> str:
    """Collapse runs of whitespace; refuse a name that is only whitespace."""
    name = " ".join(value.split())
    if not name:
        # Translated through `validation.name_blank`.
        raise PydanticCustomError("name_blank", "The name cannot be blank.")
    return name


class ListFieldCreate(BaseModel):
    """A new field on a list's form.

    `field_requiredness` defaults to false: a question added to a list that
    already holds items should not make every one of them incomplete unless
    someone asks for that. `field_name` is stored as the request language's
    wording.
    """

    list_category_id: uuid.UUID = Field(description=LIST_DESCRIPTION)
    field_name: str = Field(
        min_length=1,
        max_length=CUSTOM_FIELD_NAME_MAX_LENGTH,
        examples=["Job title"],
    )
    field_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=CUSTOM_FIELD_KEY_MAX_LENGTH,
        description=KEY_DESCRIPTION,
    )
    field_type: FieldType = FieldType.TEXT
    field_requiredness: bool = Field(
        default=False, description="Whether an item must answer it."
    )
    options: list[str] = Field(
        default_factory=list,
        max_length=MAX_CUSTOM_FIELD_OPTIONS,
        description=OPTIONS_DESCRIPTION,
    )
    status: ListStatus = ListStatus.ACTIVE
    sort_order: int | None = Field(
        default=None,
        ge=0,
        description="Position on the form; after the last field when left out.",
    )

    @field_validator("field_name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return clean_field_name(value)


class ListFieldUpdate(BaseModel):
    """Partial update; omitted fields are left alone.

    Renaming, re-keying, reordering and switching a field between active and
    inactive are always allowed. Its type and its list cannot change once
    items have answered it, and an option cannot be removed while an answer
    picked it. `field_name` changes the wording in the request language only.
    """

    list_category_id: uuid.UUID | None = Field(
        default=None,
        description="Move the field to another list. Refused once answered.",
    )
    field_name: str | None = Field(
        default=None, min_length=1, max_length=CUSTOM_FIELD_NAME_MAX_LENGTH
    )
    field_key: str | None = Field(
        default=None, min_length=1, max_length=CUSTOM_FIELD_KEY_MAX_LENGTH
    )
    field_type: FieldType | None = None
    field_requiredness: bool | None = None
    options: list[str] | None = Field(
        default=None,
        max_length=MAX_CUSTOM_FIELD_OPTIONS,
        description=f"{OPTIONS_DESCRIPTION} Replaces the whole set.",
    )
    status: ListStatus | None = None
    sort_order: int | None = Field(default=None, ge=0)

    @field_validator("field_name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        return clean_field_name(value) if value is not None else None


class ListFieldReorder(BaseModel):
    """Every field of the list, in the order the form should ask them."""

    ids: list[uuid.UUID] = Field(
        min_length=1,
        description="Every live field's id of the same list, this one "
        "included, in the desired order.",
    )

    @field_validator("ids")
    @classmethod
    def _no_duplicates(cls, ids: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(set(ids)) != len(ids):
            # Translated through `validation.ids_repeated`.
            raise PydanticCustomError("ids_repeated", "An id is listed twice.")
        return ids


# -- Responses ------------------------------------------------------------


class _LocalizedField(BaseModel):
    """Swaps the stored name for the reader's language, and names the type.

    Precedence: the `translations` table in the request language, then in
    the default language, then the row's own column.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    field_name: str
    field_key: str
    field_type: str
    field_type_label: str = Field(
        default="", description="The input's type, in the request language."
    )
    field_requiredness: bool
    options: list[str] = Field(default_factory=list)
    sort_order: int

    @field_validator("options", mode="before")
    @classmethod
    def _no_options(cls, value: Any) -> Any:
        return [] if value is None else value

    @model_validator(mode="after")
    def _localize(self) -> "_LocalizedField":
        self.field_name = (
            lookup_or(list_field_label_key(self.id), self.field_name) or self.field_name
        )
        self.field_type_label = Message(field_type_label_key(self.field_type)).render()
        if "status_label" in type(self).model_fields:
            self.status_label = status_label(  # type: ignore[attr-defined]
                self.status  # type: ignore[attr-defined]
            ).render()
        return self


class ListFieldPublic(_LocalizedField):
    """A field as the website reads it: what an answer is called and how to
    show it. No status - the website only ever sees active fields."""


class ListFieldSummary(_LocalizedField):
    """What a form needs to render one input, and its state."""

    status: str
    status_label: str = ""


class ListFieldRead(ListFieldSummary):
    """A field as the admin panel edits it."""

    list_category_id: uuid.UUID
    list_category: CategorySummary = Field(description="The list it is on.")
    created_by: uuid.UUID | None
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
