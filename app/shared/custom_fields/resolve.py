"""Checking and normalizing a record's custom fields.

A record is saved with its whole set of fields at once, so this turns the set
an editor sent into the rows to store. Existing rows are kept and updated
when the input names them by `id` (or, failing that, by key), new rows are
built for the rest, and whatever is left over is dropped by the owning
relationship's delete-orphan cascade. Nothing here touches the session: the
owner's flush writes the result.

Every refusal is a `BadRequestException` carrying a `custom_fields.*`
message, which names the field by the name the editor gave it.
"""

import json
import re
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.exceptions import BadRequestException
from app.core.i18n import Message
from app.shared.custom_fields.constants import (
    CHOICE_TYPES,
    CUSTOM_FIELD_KEY_MAX_LENGTH,
    CUSTOM_FIELD_OPTION_MAX_LENGTH,
    CUSTOM_FIELD_VALUE_MAX_LENGTH,
    FALSE_VALUES,
    TRUE_VALUES,
    URL_PREFIXES,
    FieldType,
    field_type_label_key,
)
from app.shared.custom_fields.schemas import CustomFieldInput
from app.shared.utils.slug import slugify

#: Deliberately permissive: it rejects the typos a form catches, not the
#: addresses that turn out not to receive mail. Only delivery proves that.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")


def to_field_key(raw: str) -> str:
    """`"Hero subtitle"` -> `"hero_subtitle"`: safe as a template variable."""
    return slugify(raw, separator="_", max_length=CUSTOM_FIELD_KEY_MAX_LENGTH)


def normalize_value(field_type: FieldType, name: str, raw: str | None) -> str | None:
    """Check a single value against its type, and store it one way.

    Normalizing matters as much as checking: `"YES"`, `"1"` and `"true"` mean
    the same to whoever typed them, and they all come out of here as
    `"true"`. A blank value is `None` rather than `""`, so "not given" is one
    value in the database instead of two.
    """
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None

    match field_type:
        case FieldType.NUMBER:
            try:
                number = Decimal(value)
            except InvalidOperation:
                number = None
            # `NaN` and `Infinity` parse, but have no JSON form to send back.
            if number is None or not number.is_finite():
                raise BadRequestException(
                    Message("custom_fields.expects_number", field=name, value=value)
                )
            return value

        case FieldType.DATE:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise BadRequestException(
                    Message("custom_fields.expects_date", field=name, value=value)
                ) from None
            return value

        case FieldType.DATETIME:
            try:
                datetime.fromisoformat(value)
            except ValueError:
                raise BadRequestException(
                    Message("custom_fields.expects_datetime", field=name, value=value)
                ) from None
            return value

        case FieldType.BOOLEAN:
            lowered = value.lower()
            if lowered in TRUE_VALUES:
                return "true"
            if lowered in FALSE_VALUES:
                return "false"
            raise BadRequestException(
                Message("custom_fields.expects_boolean", field=name, value=value)
            )

        case FieldType.EMAIL:
            if not _EMAIL.match(value):
                raise BadRequestException(
                    Message("custom_fields.expects_email", field=name, value=value)
                )
            return value

        case FieldType.URL | FieldType.IMAGE:
            if not value.startswith(URL_PREFIXES):
                raise BadRequestException(
                    Message("custom_fields.expects_url", field=name)
                )
            return value

        case _:
            # Text and textarea: the length is checked by the caller.
            return value


def clean_options(
    field_type: FieldType, name: str, submitted: Iterable[str]
) -> list[str] | None:
    """A choice field's options, trimmed and without repeats; `None` otherwise.

    `name` is the field's name as the editor wrote it, for the refusals.
    """
    if field_type not in CHOICE_TYPES:
        return None

    options: list[str] = []
    for option in submitted:
        trimmed = option.strip()
        if len(trimmed) > CUSTOM_FIELD_OPTION_MAX_LENGTH:
            raise BadRequestException(
                Message(
                    "custom_fields.option_too_long",
                    field=name,
                    limit=CUSTOM_FIELD_OPTION_MAX_LENGTH,
                )
            )
        if trimmed and trimmed not in options:
            options.append(trimmed)

    if not options:
        raise BadRequestException(
            Message(
                "custom_fields.options_required",
                field=name,
                type=Message.label(field_type_label_key(field_type), field_type.value),
            )
        )
    return options


def clean_value(
    field_type: FieldType,
    name: str,
    raw: str | list[str] | None,
    options: Sequence[str] | None,
) -> str | None:
    """Check one value against its field's type and options; store it one way.

    For any record whose field definition and value are kept apart, such as
    a list's fields and its items' answers. `raw` is a list only for a
    checkbox; the result is what goes in the `value` column.
    """
    if field_type == FieldType.CHECKBOX:
        picked = [raw] if isinstance(raw, str) else list(raw or [])
        chosen = [v.strip() for v in picked if v and v.strip()]
        unknown = [v for v in chosen if v not in (options or [])]
        if unknown:
            raise BadRequestException(
                Message("custom_fields.not_an_option", field=name, value=unknown[0])
            )
        # Kept in the options' own order, so the same ticks always store the
        # same text.
        ordered = [option for option in options or [] if option in chosen]
        return json.dumps(ordered, ensure_ascii=False) if ordered else None

    if isinstance(raw, list):
        raise BadRequestException(Message("custom_fields.single_value", field=name))

    if raw is not None and len(raw) > CUSTOM_FIELD_VALUE_MAX_LENGTH:
        raise BadRequestException(
            Message(
                "custom_fields.value_too_long",
                field=name,
                limit=CUSTOM_FIELD_VALUE_MAX_LENGTH,
            )
        )

    if field_type in CHOICE_TYPES:
        value = raw.strip() if raw else None
        if value and value not in (options or []):
            raise BadRequestException(
                Message("custom_fields.not_an_option", field=name, value=value)
            )
        return value or None

    return normalize_value(field_type, name, raw)


def _clean_options(item: CustomFieldInput) -> list[str] | None:
    return clean_options(item.field_type, item.field_name, item.options)


def _clean_value(item: CustomFieldInput, options: list[str] | None) -> str | None:
    return clean_value(item.field_type, item.field_name, item.value, options)


def resolve_custom_fields(
    existing: Sequence[Any],
    inputs: Sequence[CustomFieldInput],
    *,
    factory: Callable[[], Any],
) -> list[Any]:
    """The rows a record holds after being saved with `inputs`.

    `existing` is the record's current rows and `factory` builds a new row of
    the owner's own model. The result is in form order, with `sort_order`
    set to match.
    """
    by_id = {field.id: field for field in existing}
    by_key = {field.field_key: field for field in existing}
    claimed: set[int] = set()
    keys: set[str] = set()
    resolved: list[Any] = []

    for position, item in enumerate(inputs):
        source = item.field_key or item.field_name
        key = to_field_key(source)
        if not key:
            raise BadRequestException(
                Message("custom_fields.key_unusable", value=source)
            )
        if key in keys:
            raise BadRequestException(Message("custom_fields.duplicate_key", key=key))
        keys.add(key)

        if item.id is not None and item.id not in by_id:
            raise BadRequestException(
                Message("custom_fields.not_owned", id=str(item.id))
            )

        options = _clean_options(item)
        value = _clean_value(item, options)
        if item.field_requiredness and value is None:
            raise BadRequestException(
                Message("custom_fields.required", field=item.field_name)
            )

        # Matched by id first; a field sent without one, under a key the
        # record already has, takes that row over rather than adding a second.
        row = by_id.get(item.id) if item.id is not None else by_key.get(key)
        if row is None or id(row) in claimed:
            row = factory()
        claimed.add(id(row))

        row.field_name = item.field_name
        row.field_key = key
        row.field_type = item.field_type.value
        row.field_requiredness = item.field_requiredness
        row.options = options
        row.value = value
        row.sort_order = position
        resolved.append(row)

    return resolved


def describe(fields: Iterable[Any]) -> list[str]:
    """What the activity log records about a set: its keys, not its values."""
    return [field.field_key for field in fields]


def image_urls(fields: Iterable[Any]) -> set[str]:
    """The images a set of fields points at."""
    return {
        field.value
        for field in fields
        if field.field_type == FieldType.IMAGE and field.value
    }
