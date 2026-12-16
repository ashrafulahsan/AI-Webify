"""Custom fields: how values are checked, normalized and turned into rows."""

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.exceptions import BadRequestException
from app.shared.custom_fields import (
    CustomFieldInput,
    CustomFieldRead,
    FieldType,
    describe,
    image_urls,
    normalize_value,
    public_custom_fields,
    resolve_custom_fields,
    stored_value,
    to_field_key,
    typed_value,
)
from tests.unit.helpers import raises_message


def row(**values) -> SimpleNamespace:
    """A stored field, as the owning model's row would hold it."""
    defaults = {
        "id": uuid.uuid4(),
        "field_name": "Field",
        "field_key": "field",
        "field_type": "text",
        "field_requiredness": False,
        "options": None,
        "value": None,
        "sort_order": 0,
    }
    return SimpleNamespace(**{**defaults, **values})


def resolve(*inputs: dict, existing: list | None = None) -> list:
    return resolve_custom_fields(
        existing or [],
        [CustomFieldInput(**item) for item in inputs],
        factory=lambda: SimpleNamespace(id=None),
    )


# -- Keys -----------------------------------------------------------------


def test_a_key_is_derived_from_the_name() -> None:
    assert to_field_key("Hero subtitle") == "hero_subtitle"
    assert to_field_key("Café & Bar") == "cafe_and_bar"


# -- Values ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("field_type", "raw", "stored"),
    [
        (FieldType.TEXT, "  hello  ", "hello"),
        (FieldType.TEXT, "   ", None),
        (FieldType.TEXT, None, None),
        (FieldType.NUMBER, "12.50", "12.50"),
        (FieldType.DATE, "2026-12-16", "2026-12-16"),
        (FieldType.DATETIME, "2026-12-16T10:00:00+06:00", "2026-12-16T10:00:00+06:00"),
        (FieldType.BOOLEAN, "YES", "true"),
        (FieldType.BOOLEAN, "0", "false"),
        (FieldType.EMAIL, "a@b.example", "a@b.example"),
        (FieldType.URL, "https://example.com", "https://example.com"),
        (FieldType.IMAGE, "/media/categories/x.png", "/media/categories/x.png"),
    ],
)
def test_values_are_stored_one_way(
    field_type: FieldType, raw: str | None, stored: str | None
) -> None:
    assert normalize_value(field_type, "Field", raw) == stored


@pytest.mark.parametrize(
    ("field_type", "raw", "key"),
    [
        (FieldType.NUMBER, "twelve", "custom_fields.expects_number"),
        (FieldType.NUMBER, "NaN", "custom_fields.expects_number"),
        (FieldType.NUMBER, "Infinity", "custom_fields.expects_number"),
        (FieldType.DATE, "16/12/2026", "custom_fields.expects_date"),
        (FieldType.DATETIME, "tomorrow", "custom_fields.expects_datetime"),
        (FieldType.BOOLEAN, "maybe", "custom_fields.expects_boolean"),
        (FieldType.EMAIL, "nobody", "custom_fields.expects_email"),
        (FieldType.URL, "javascript:alert(1)", "custom_fields.expects_url"),
        (FieldType.IMAGE, "data:image/png;base64,xx", "custom_fields.expects_url"),
    ],
)
def test_a_value_of_the_wrong_kind_is_refused(
    field_type: FieldType, raw: str, key: str
) -> None:
    with raises_message(BadRequestException, key):
        normalize_value(field_type, "Field", raw)


# -- Sets of fields ---------------------------------------------------------


def test_new_fields_become_rows_in_form_order() -> None:
    rows = resolve(
        {"field_name": "Colour", "value": "teal"},
        {"field_name": "Count", "field_type": "number", "value": "3"},
    )

    assert [(r.field_key, r.value, r.sort_order) for r in rows] == [
        ("colour", "teal", 0),
        ("count", "3", 1),
    ]
    assert rows[0].options is None


def test_a_field_is_matched_by_id_then_by_key() -> None:
    by_id = row(field_key="old_key")
    by_key = row(field_key="tagline")

    rows = resolve(
        {"id": str(by_id.id), "field_name": "Renamed"},
        {"field_name": "Tagline", "value": "new"},
        existing=[by_id, by_key],
    )

    assert rows[0] is by_id
    assert rows[0].field_key == "renamed"
    assert rows[1] is by_key
    assert rows[1].value == "new"


def test_two_fields_cannot_share_a_key() -> None:
    with raises_message(BadRequestException, "custom_fields.duplicate_key"):
        resolve({"field_name": "Same"}, {"field_name": "same"})


def test_a_key_needs_letters_or_numbers() -> None:
    with raises_message(BadRequestException, "custom_fields.key_unusable"):
        resolve({"field_name": "★★★"})


def test_another_records_field_is_refused() -> None:
    with raises_message(BadRequestException, "custom_fields.not_owned"):
        resolve({"id": str(uuid.uuid4()), "field_name": "Stolen"})


def test_a_required_field_needs_a_value() -> None:
    with raises_message(BadRequestException, "custom_fields.required"):
        resolve({"field_name": "Tagline", "field_requiredness": True, "value": " "})


def test_a_checkbox_keeps_its_ticks_in_option_order() -> None:
    (field,) = resolve(
        {
            "field_name": "Tags",
            "field_type": "checkbox",
            "options": [" blue ", "red", "blue", "green"],
            "value": ["green", "blue"],
        }
    )

    assert field.options == ["blue", "red", "green"]
    assert field.value == '["blue", "green"]'
    assert stored_value(field) == ["blue", "green"]


@pytest.mark.parametrize(
    ("item", "key"),
    [
        ({"field_type": "select", "options": []}, "custom_fields.options_required"),
        (
            {"field_type": "select", "options": ["x" * 201]},
            "custom_fields.option_too_long",
        ),
        (
            {"field_type": "radio", "options": ["a"], "value": "b"},
            "custom_fields.not_an_option",
        ),
        (
            {"field_type": "checkbox", "options": ["a"], "value": ["b"]},
            "custom_fields.not_an_option",
        ),
        ({"value": ["a", "b"]}, "custom_fields.single_value"),
        ({"value": "x" * 20_001}, "custom_fields.value_too_long"),
    ],
)
def test_choice_and_length_rules(item: dict, key: str) -> None:
    with raises_message(BadRequestException, key):
        resolve({"field_name": "Field", **item})


def test_a_blank_name_is_a_validation_error() -> None:
    with pytest.raises(ValidationError) as caught:
        CustomFieldInput(field_name="   ")

    assert caught.value.errors()[0]["type"] == "name_blank"


# -- Reading back ---------------------------------------------------------


def test_values_are_typed_for_the_website() -> None:
    fields = [
        row(field_key="count", field_type="number", value="12"),
        row(field_key="price", field_type="number", value="9.5"),
        row(field_key="shown", field_type="boolean", value="true"),
        row(field_key="tags", field_type="checkbox", value='["a"]'),
        row(field_key="empty", field_type="number", value=None),
        row(field_key="note", value="hi"),
    ]

    assert public_custom_fields(fields) == {
        "count": 12,
        "price": 9.5,
        "shown": True,
        "tags": ["a"],
        "empty": None,
        "note": "hi",
    }
    assert typed_value(row(field_type="checkbox", value="not json")) == ["not json"]


def test_a_row_reads_as_the_admin_form_edits_it() -> None:
    field = row(field_type="checkbox", options=["a", "b"], value='["b"]')

    read = CustomFieldRead.model_validate(field)

    assert read.value == ["b"]
    assert read.options == ["a", "b"]


def test_the_log_and_the_image_sweep_see_keys_and_urls() -> None:
    fields = [
        row(field_key="banner", field_type="image", value="/media/categories/a.png"),
        row(field_key="logo", field_type="image", value=None),
        row(field_key="note", value="/media/categories/not-an-image-field"),
    ]

    assert describe(fields) == ["banner", "logo", "note"]
    assert image_urls(fields) == {"/media/categories/a.png"}
