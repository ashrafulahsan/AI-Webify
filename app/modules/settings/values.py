"""Checking a setting's value on the way in, and typing it on the way out.

Values arrive as text from a form. `clean_value` checks one against its
type and stores it one way - `"YES"` and `"1"` both become `"true"`, a blank
becomes `None` - so the website never meets two spellings of one value.
`typed_value` turns the stored text into what the website uses: a boolean,
a number, a parsed JSON document.

Images and navigations are not checked here: they refer to rows of other
modules, which the service looks up.
"""

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.exceptions import BadRequestException
from app.core.i18n import Message
from app.modules.settings.constants import (
    DECIMAL_PLACES,
    SETTING_VALUE_MAX_LENGTH,
    SettingType,
)
from app.shared.custom_fields.constants import FieldType
from app.shared.custom_fields.resolve import normalize_value

_INTEGER = re.compile(r"^[+-]?\d+$")
_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_DECIMAL_STEP = Decimal(1).scaleb(-DECIMAL_PLACES)

#: Types checked exactly as the custom field of the same kind is.
_AS_CUSTOM_FIELD: dict[SettingType, FieldType] = {
    SettingType.BOOLEAN: FieldType.BOOLEAN,
    SettingType.EMAIL: FieldType.EMAIL,
    SettingType.URL: FieldType.URL,
}


def as_text(value: Any) -> str | None:
    """A submitted value as the text it is stored as.

    Forms send text, but a client may send `true`, `12` or, for a JSON
    setting, an object; each means what it says.
    """
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def normalize_decimal(value: str) -> str | None:
    """`value` with exactly two decimal places (`"4.8"` -> `"4.80"`).

    None when it is not a finite number, or has more than two places: those
    are refused rather than silently rounded.
    """
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    if not number.is_finite() or number != number.quantize(_DECIMAL_STEP):
        return None
    return str(number.quantize(_DECIMAL_STEP))


def clean_value(value_type: SettingType, name: str, raw: str | None) -> str | None:
    """Check `raw` against `value_type` and return it as it is stored.

    `name` is the setting's label, for the messages. Every refusal is a
    `BadRequestException`.
    """
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if len(value) > SETTING_VALUE_MAX_LENGTH:
        raise BadRequestException(
            Message(
                "custom_fields.value_too_long",
                field=name,
                limit=SETTING_VALUE_MAX_LENGTH,
            )
        )

    if value_type in _AS_CUSTOM_FIELD:
        return normalize_value(_AS_CUSTOM_FIELD[value_type], name, value)

    match value_type:
        case SettingType.INTEGER:
            if not _INTEGER.match(value):
                raise BadRequestException(
                    Message("settings.expects_integer", field=name, value=value)
                )
            return str(int(value))

        case SettingType.DECIMAL:
            normalized = normalize_decimal(value)
            if normalized is None:
                raise BadRequestException(
                    Message("settings.expects_decimal", field=name, value=value)
                )
            return normalized

        case SettingType.JSON:
            try:
                json.loads(value)
            except ValueError:
                raise BadRequestException(
                    Message("settings.expects_json", field=name)
                ) from None
            return value

        case SettingType.COLOR:
            if not _COLOR.match(value):
                raise BadRequestException(
                    Message("settings.expects_color", field=name, value=value)
                )
            return value.lower()

        case _:
            # Text of every kind, and a navigation's slug: the service checks
            # that the slug names one.
            return value


def typed_value(value_type: str, value: str | None) -> Any:
    """The stored text as the website uses it.

    A value that no longer reads as its type - edited by hand in the
    database - comes out as None rather than failing the whole page.
    """
    if value is None:
        return None
    match value_type:
        case SettingType.BOOLEAN:
            return value == "true"
        case SettingType.INTEGER:
            return int(value) if _INTEGER.match(value) else None
        case SettingType.DECIMAL:
            normalized = normalize_decimal(value)
            return float(normalized) if normalized is not None else None
        case SettingType.JSON:
            try:
                return json.loads(value)
            except ValueError:
                return None
        case _:
            return value
