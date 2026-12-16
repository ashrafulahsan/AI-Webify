"""Request and response schemas for custom fields, and how values read back."""

import json
import uuid
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.shared.custom_fields.constants import (
    CUSTOM_FIELD_KEY_MAX_LENGTH,
    CUSTOM_FIELD_NAME_MAX_LENGTH,
    MAX_CUSTOM_FIELD_OPTIONS,
    FieldType,
)


class CustomFieldInput(BaseModel):
    """One field in the set a record is saved with: its definition and value.

    `id` names an existing field to keep, so its row is updated rather than
    replaced; a field without one is new. `field_key` is derived from the name
    when left out. `value` is a list only for a checkbox field, where several
    options can be ticked; every other type takes text, checked and
    normalized against `field_type` - `"YES"` is stored as `"true"`.
    """

    id: uuid.UUID | None = None
    field_name: str = Field(
        min_length=1,
        max_length=CUSTOM_FIELD_NAME_MAX_LENGTH,
        description="The label on the admin form.",
        examples=["Icon colour"],
    )
    field_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=CUSTOM_FIELD_KEY_MAX_LENGTH,
        description="What the website reads the value by. Derived from the name "
        "when left out: `Icon colour` becomes `icon_colour`.",
    )
    field_type: FieldType = FieldType.TEXT
    field_requiredness: bool = Field(
        default=False, description="Whether a value must be given."
    )
    options: list[str] = Field(
        default_factory=list,
        max_length=MAX_CUSTOM_FIELD_OPTIONS,
        description="The choices of a radio, select or checkbox field. Ignored "
        "for every other type.",
    )
    value: str | list[str] | None = Field(
        default=None,
        description="Text, or a list of ticked options for a checkbox field. "
        "For an image field, the URL an upload returned.",
    )

    @field_validator("field_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        name = " ".join(value.split())
        if not name:
            # Translated through `validation.name_blank`.
            raise PydanticCustomError("name_blank", "The name cannot be blank.")
        return name


def _parse_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return [raw]
    return [str(item) for item in parsed] if isinstance(parsed, list) else [str(parsed)]


def stored_value(field: Any) -> str | list[str] | None:
    """The value as the admin form edits it: text, or a list for a checkbox."""
    if field.field_type == FieldType.CHECKBOX:
        return _parse_list(field.value)
    return field.value


def typed_value(field: Any) -> Any:
    """The value as the website uses it: a number, a boolean, a list or text."""
    if field.field_type == FieldType.CHECKBOX:
        return _parse_list(field.value)
    if field.value is None:
        return None
    if field.field_type == FieldType.BOOLEAN:
        return field.value == "true"
    if field.field_type == FieldType.NUMBER:
        number = Decimal(field.value)
        return int(number) if number == number.to_integral_value() else float(number)
    return field.value


class CustomFieldRead(BaseModel):
    """One field as the admin panel edits it."""

    id: uuid.UUID
    field_name: str
    field_key: str
    field_type: str
    field_requiredness: bool
    options: list[str]
    value: str | list[str] | None
    sort_order: int

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        # Built straight from a row wherever its record is validated
        # `from_attributes`: a checkbox's stored JSON becomes a list here, and
        # missing options an empty one.
        if isinstance(data, dict) or not hasattr(data, "field_key"):
            return data
        return {
            "id": data.id,
            "field_name": data.field_name,
            "field_key": data.field_key,
            "field_type": data.field_type,
            "field_requiredness": data.field_requiredness,
            "options": list(data.options or []),
            "value": stored_value(data),
            "sort_order": data.sort_order,
        }


def public_custom_fields(fields: Any) -> dict[str, Any]:
    """`{field_key: typed value}`, in form order: what the website reads.

    Accepts rows, or a dict already in that shape.
    """
    if isinstance(fields, dict):
        return fields
    return {field.field_key: typed_value(field) for field in fields or []}
