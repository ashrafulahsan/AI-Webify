"""A setting's value is checked against its type on the way in, stored one
way, and typed on the way out to the website."""

import pytest

from app.core.exceptions import BadRequestException
from app.modules.settings.constants import SETTING_VALUE_MAX_LENGTH, SettingType
from app.modules.settings.values import (
    as_text,
    clean_value,
    normalize_decimal,
    typed_value,
)
from tests.unit.helpers import raises_message


@pytest.mark.parametrize(
    ("value_type", "raw", "stored"),
    [
        (SettingType.STRING, "  My Website ", "My Website"),
        (SettingType.TEXT, "Line one\nLine two\n", "Line one\nLine two"),
        (SettingType.HTML, "<script>gtag()</script>", "<script>gtag()</script>"),
        (SettingType.BOOLEAN, "YES", "true"),
        (SettingType.BOOLEAN, "0", "false"),
        (SettingType.INTEGER, "+007", "7"),
        (SettingType.INTEGER, "-3", "-3"),
        (SettingType.DECIMAL, "4.8", "4.80"),
        (SettingType.DECIMAL, "12", "12.00"),
        (SettingType.JSON, '{"a": [1, 2]}', '{"a": [1, 2]}'),
        (SettingType.URL, "/contact", "/contact"),
        (SettingType.URL, "https://x.com/me", "https://x.com/me"),
        (SettingType.EMAIL, "hello@example.com", "hello@example.com"),
        (SettingType.COLOR, "#ABC", "#abc"),
        (SettingType.COLOR, "#2563EBcc", "#2563ebcc"),
        (SettingType.MENU, " main-menu ", "main-menu"),
    ],
)
def test_a_value_is_stored_one_way(
    value_type: SettingType, raw: str, stored: str
) -> None:
    assert clean_value(value_type, "Field", raw) == stored


@pytest.mark.parametrize("raw", [None, "", "   "])
@pytest.mark.parametrize("value_type", list(SettingType))
def test_a_blank_value_is_none(value_type: SettingType, raw: str | None) -> None:
    assert clean_value(value_type, "Field", raw) is None


@pytest.mark.parametrize(
    ("value_type", "raw", "key"),
    [
        (SettingType.BOOLEAN, "maybe", "custom_fields.expects_boolean"),
        (SettingType.INTEGER, "1.5", "settings.expects_integer"),
        # Python reads `1_000`; a form should not.
        (SettingType.INTEGER, "1_000", "settings.expects_integer"),
        (SettingType.DECIMAL, "4.805", "settings.expects_decimal"),
        (SettingType.DECIMAL, "NaN", "settings.expects_decimal"),
        (SettingType.DECIMAL, "four", "settings.expects_decimal"),
        (SettingType.JSON, "{not json", "settings.expects_json"),
        (SettingType.URL, "javascript:alert(1)", "custom_fields.expects_url"),
        (SettingType.EMAIL, "not-an-address", "custom_fields.expects_email"),
        (SettingType.COLOR, "blue", "settings.expects_color"),
        (SettingType.COLOR, "#12345", "settings.expects_color"),
    ],
)
def test_a_value_of_the_wrong_shape_is_refused(
    value_type: SettingType, raw: str, key: str
) -> None:
    with raises_message(BadRequestException, key):
        clean_value(value_type, "Field", raw)


def test_a_value_has_a_length_limit() -> None:
    with raises_message(BadRequestException, "custom_fields.value_too_long"):
        clean_value(SettingType.TEXT, "Field", "x" * (SETTING_VALUE_MAX_LENGTH + 1))


def test_decimals_keep_two_places_and_refuse_more() -> None:
    assert normalize_decimal("1e2") == "100.00"
    assert normalize_decimal("Infinity") is None
    assert normalize_decimal("0.125") is None


@pytest.mark.parametrize(
    ("value_type", "stored", "typed"),
    [
        ("boolean", "true", True),
        ("boolean", "false", False),
        ("integer", "10", 10),
        ("integer", "ten", None),
        ("decimal", "4.80", 4.8),
        ("decimal", "4.805", None),
        ("json", '{"a": 1}', {"a": 1}),
        ("json", "{oops", None),
        ("color", "#2563eb", "#2563eb"),
        ("string", "Hello", "Hello"),
        ("integer", None, None),
    ],
)
def test_the_website_gets_typed_values(value_type: str, stored, typed) -> None:
    assert typed_value(value_type, stored) == typed


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, None),
        ("as is", "as is"),
        (True, "true"),
        (False, "false"),
        (12, "12"),
        (4.5, "4.5"),
        ({"a": "ব"}, '{"a": "ব"}'),
        ([1, 2], "[1, 2]"),
    ],
)
def test_a_submitted_value_becomes_text(value, text) -> None:
    assert as_text(value) == text
