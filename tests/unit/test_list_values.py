"""Checking a list item's answers, and the schemas' own checks.

`resolve_values` is the rule the lists module is built around: an item
answers only its own list's fields, once each, only active ones, every
required one, and each answer as its field's type. The per-type checks are
the shared custom-field rules (`clean_value`, `clean_options`), tested here
through the shape lists use them in.
"""

import uuid

import pytest
from pydantic import ValidationError

from app.core.exceptions import BadRequestException
from app.modules.lists.constants import (
    LIST_ITEM_SLUG_MAX_LENGTH,
    list_field_label_key,
    list_field_label_prefix,
    list_item_label_key,
    list_item_label_prefix,
)
from app.modules.lists.models.list_field import ListField
from app.modules.lists.schemas.list_field import ListFieldCreate, ListFieldReorder
from app.modules.lists.schemas.list_item import (
    ListItemCreate,
    ListItemReorder,
    ListItemValueInput,
)
from app.modules.lists.services.values import describe_answers, resolve_values
from app.modules.translations.constants import TRANSLATION_KEY_MAX_LENGTH
from app.shared.custom_fields import FieldType, clean_options, clean_value
from tests.unit.helpers import raises_message

LIST_ID = uuid.uuid4()


def make_field(**values) -> ListField:
    return ListField(
        id=values.pop("id", uuid.uuid4()),
        list_category_id=values.pop("list_category_id", LIST_ID),
        field_name=values.pop("field_name", "Question"),
        field_key=values.pop("field_key", "question"),
        field_type=values.pop("field_type", FieldType.TEXT.value),
        field_requiredness=values.pop("field_requiredness", False),
        options=values.pop("options", None),
        status=values.pop("status", "active"),
        sort_order=values.pop("sort_order", 0),
        **values,
    )


def answer(**values) -> ListItemValueInput:
    return ListItemValueInput(**values)


def resolve(fields, *answers):
    return resolve_values(fields, list(answers), list_name="FAQ")


# -- Naming the field -------------------------------------------------------


def test_an_answer_finds_its_field_by_id_or_key() -> None:
    question = make_field()
    reply = make_field(field_name="Answer", field_key="answer", sort_order=1)

    resolved = resolve(
        [question, reply],
        answer(field_id=question.id, value="Why?"),
        answer(field_key="answer", value="Because."),
    )

    assert resolved == [(question, "Why?"), (reply, "Because.")]


def test_the_id_wins_over_the_key() -> None:
    question = make_field()
    reply = make_field(field_name="Answer", field_key="answer")

    resolved = resolve(
        [question, reply], answer(field_id=reply.id, field_key="question", value="x")
    )

    assert resolved == [(reply, "x")]


@pytest.mark.parametrize(
    "named", [{"field_id": uuid.uuid4()}, {"field_key": "elsewhere"}]
)
def test_a_field_of_another_list_is_refused(named) -> None:
    with raises_message(BadRequestException, "lists.field_not_in_list"):
        resolve([make_field()], answer(**named, value="x"))


def test_a_field_is_answered_once() -> None:
    question = make_field()

    with raises_message(BadRequestException, "lists.field_repeated"):
        resolve(
            [question],
            answer(field_id=question.id, value="a"),
            answer(field_key="question", value="b"),
        )


def test_an_inactive_field_takes_no_answer() -> None:
    retired = make_field(status="inactive")

    with raises_message(BadRequestException, "lists.field_inactive"):
        resolve([retired], answer(field_id=retired.id, value="x"))


# -- Required fields and blanks ---------------------------------------------


def test_every_active_required_field_must_be_answered() -> None:
    required = make_field(field_requiredness=True)

    with raises_message(BadRequestException, "lists.field_required"):
        resolve([required])


def test_a_blank_answer_does_not_count_as_one() -> None:
    required = make_field(field_requiredness=True)

    with raises_message(BadRequestException, "lists.field_required"):
        resolve([required], answer(field_id=required.id, value="   "))


def test_an_inactive_required_field_is_not_asked() -> None:
    assert resolve([make_field(field_requiredness=True, status="inactive")]) == []


def test_a_blank_answer_is_left_out() -> None:
    """Stored as no row, so an emptied answer stops counting as one."""
    question = make_field()
    note = make_field(field_name="Note", field_key="note")

    resolved = resolve(
        [question, note],
        answer(field_id=question.id, value=""),
        answer(field_id=note.id, value=None),
    )

    assert resolved == []


# -- Types ------------------------------------------------------------------


def test_an_answer_is_checked_against_its_type() -> None:
    age = make_field(field_name="Age", field_key="age", field_type="number")

    with raises_message(BadRequestException, "custom_fields.expects_number"):
        resolve([age], answer(field_id=age.id, value="old"))


def test_json_numbers_and_booleans_are_taken_as_text() -> None:
    age = make_field(field_name="Age", field_key="age", field_type="number")
    shown = make_field(field_name="Shown", field_key="shown", field_type="boolean")

    resolved = resolve(
        [age, shown],
        ListItemValueInput.model_validate({"field_id": age.id, "value": 42}),
        ListItemValueInput.model_validate({"field_id": shown.id, "value": True}),
    )

    assert resolved == [(age, "42"), (shown, "true")]


def test_a_checkbox_stores_its_ticks_in_the_options_order() -> None:
    tags = make_field(
        field_name="Tags",
        field_key="tags",
        field_type="checkbox",
        options=["red", "green", "blue"],
    )

    resolved = resolve([tags], answer(field_id=tags.id, value=["blue", "red"]))

    assert resolved == [(tags, '["red", "blue"]')]


def test_a_choice_must_be_one_of_the_options() -> None:
    size = make_field(
        field_name="Size", field_key="size", field_type="select", options=["S", "M"]
    )

    with raises_message(BadRequestException, "custom_fields.not_an_option"):
        resolve([size], answer(field_id=size.id, value="XL"))


def test_describe_answers_keys_them_by_field() -> None:
    question = make_field()

    assert describe_answers([(question, "Why?")]) == {"question": "Why?"}


# -- The shared helpers lists build on ---------------------------------------


def test_clean_options_trims_and_drops_repeats() -> None:
    assert clean_options(FieldType.RADIO, "Size", [" S ", "M", "S", ""]) == ["S", "M"]


def test_clean_options_ignores_options_of_a_plain_field() -> None:
    assert clean_options(FieldType.TEXT, "Name", ["a"]) is None


def test_a_choice_field_needs_an_option() -> None:
    with raises_message(BadRequestException, "custom_fields.options_required"):
        clean_options(FieldType.SELECT, "Size", ["  "])


def test_clean_value_trims_text() -> None:
    assert clean_value(FieldType.TEXT, "Name", "  Ada  ", None) == "Ada"


# -- Schemas ----------------------------------------------------------------


def _error_types(caught: pytest.ExceptionInfo[ValidationError]) -> set[str]:
    return {error["type"] for error in caught.value.errors()}


def test_an_answer_must_name_its_field() -> None:
    with pytest.raises(ValidationError) as caught:
        ListItemValueInput(value="x")

    assert _error_types(caught) == {"field_unnamed"}


def test_a_video_link_is_a_web_address() -> None:
    with pytest.raises(ValidationError) as caught:
        ListItemCreate(
            title="Intro", list_category_id=LIST_ID, video_link="/videos/intro"
        )

    assert _error_types(caught) == {"video_link_not_allowed"}


def test_an_item_link_refuses_script() -> None:
    with pytest.raises(ValidationError) as caught:
        ListItemCreate(
            title="Intro", list_category_id=LIST_ID, link="javascript:alert(1)"
        )

    assert _error_types(caught) == {"link_not_allowed"}


def test_blank_links_mean_none_and_titles_are_tidied() -> None:
    payload = ListItemCreate(
        title="  How   do I  ",
        list_category_id=LIST_ID,
        link="  ",
        video_link="",
    )

    assert (payload.title, payload.link, payload.video_link) == ("How do I", None, None)


def test_a_title_cannot_be_only_whitespace() -> None:
    with pytest.raises(ValidationError) as caught:
        ListItemCreate(title="   ", list_category_id=LIST_ID)

    assert _error_types(caught) == {"title_blank"}


def test_a_field_name_cannot_be_only_whitespace() -> None:
    with pytest.raises(ValidationError) as caught:
        ListFieldCreate(list_category_id=LIST_ID, field_name="  ")

    assert _error_types(caught) == {"name_blank"}


@pytest.mark.parametrize("schema", [ListItemReorder, ListFieldReorder])
def test_a_reorder_lists_each_id_once(schema) -> None:
    same = uuid.uuid4()

    with pytest.raises(ValidationError) as caught:
        schema(ids=[same, same])

    assert _error_types(caught) == {"ids_repeated"}


# -- Label keys -------------------------------------------------------------


def test_item_label_keys_follow_the_slug() -> None:
    assert list_item_label_prefix("how-to-pay") == "labels.list_item.how_to_pay."
    assert list_item_label_key("how-to-pay") == "labels.list_item.how_to_pay.title"
    assert (
        list_item_label_key("how-to-pay", "description")
        == "labels.list_item.how_to_pay.description"
    )


def test_field_label_keys_follow_the_id() -> None:
    field_id = uuid.uuid4()

    assert list_field_label_prefix(field_id) == f"labels.list_field.{field_id.hex}."
    assert list_field_label_key(field_id) == f"labels.list_field.{field_id.hex}.name"


def test_the_longest_item_label_key_fits() -> None:
    slug = "a" * LIST_ITEM_SLUG_MAX_LENGTH

    assert len(list_item_label_key(slug, "description")) <= TRANSLATION_KEY_MAX_LENGTH
