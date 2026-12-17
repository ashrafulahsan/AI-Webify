"""The rules of a list's fields, with the repositories faked.

A field is the schema of a list, so its rules protect the answers already
given: no move, type change or delete while any exist, and no option taken
away while an answer picked it. Keys are unique within a list, a list holds
at most `MAX_LIST_FIELDS`, and a name is translated like any label.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.constants import Language, SortOrder
from app.core.exceptions import BadRequestException, ConflictException
from app.core.i18n import reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.categories.models.category import Category
from app.modules.lists.constants import (
    LIST_CATEGORY_TYPE_ID,
    MAX_LIST_FIELDS,
    ListStatus,
    list_field_label_key,
)
from app.modules.lists.models.list_field import ListField
from app.modules.lists.schemas.list_field import (
    ListFieldCreate,
    ListFieldRead,
    ListFieldUpdate,
)
from app.modules.lists.services.list_field import ListFieldService
from app.shared.custom_fields import FieldType
from tests.unit.helpers import raises_message

LIST_ID = uuid.uuid4()
OTHER_LIST_ID = uuid.uuid4()


@contextmanager
def language_scope(language: Language) -> Iterator[None]:
    token = set_current_language(language)
    try:
        yield
    finally:
        reset_language(token)


def make_list(**values) -> Category:
    """A category of the List Category type: one list."""
    return Category(
        id=values.pop("id", LIST_ID),
        name=values.pop("name", "FAQ"),
        slug=values.pop("slug", "faq"),
        category_type_id=LIST_CATEGORY_TYPE_ID,
        parent_category_id=None,
        sort_order=0,
        status=values.pop("status", "active"),
        is_featured=False,
        **values,
    )


def make_field(**values) -> ListField:
    category = values.pop("list_category", make_list())
    return ListField(
        id=values.pop("id", uuid.uuid4()),
        list_category_id=category.id,
        list_category=category,
        field_name=values.pop("field_name", "Question"),
        field_key=values.pop("field_key", "question"),
        field_type=values.pop("field_type", FieldType.TEXT.value),
        field_requiredness=values.pop("field_requiredness", False),
        options=values.pop("options", None),
        status=values.pop("status", "active"),
        sort_order=values.pop("sort_order", 0),
        **values,
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def service() -> ListFieldService:
    service = ListFieldService(AsyncMock())
    service.repository = AsyncMock()
    service.taxonomy = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock())
    service.taxonomy.resolve.return_value = make_list()
    service.repository.count_in_category.return_value = 0
    service.repository.key_taken.return_value = False
    service.repository.next_sort_order.return_value = 3
    service.repository.count_answers.return_value = 0
    service.repository.count_answers_with.return_value = 0
    service.repository.create.side_effect = lambda **values: ListField(
        id=uuid.uuid4(), **values
    )
    service.repository.update.side_effect = _apply
    return service


# -- Reads ------------------------------------------------------------------


async def test_a_form_reads_in_its_own_order_by_default(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_fields(
        MagicMock(),
        list_category_id=LIST_ID,
        field_type=FieldType.SELECT,
        status=ListStatus.ACTIVE,
        required_only=True,
        sort_order=SortOrder.DESC,
    )

    call = service.repository.paginate.await_args
    assert call.kwargs["sort_order"] is SortOrder.ASC
    assert len(call.kwargs["filters"]) == 4


async def test_naming_a_column_hands_over_the_direction(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_fields(
        MagicMock(), sort_by="field_name", sort_order=SortOrder.DESC
    )

    assert service.repository.paginate.await_args.kwargs["sort_order"] is (
        SortOrder.DESC
    )


# -- Creating ---------------------------------------------------------------


async def test_a_new_field_takes_its_key_from_its_name_and_goes_last(
    service,
) -> None:
    created = await service.create(
        ListFieldCreate(list_category_id=LIST_ID, field_name="Full Name")
    )

    assert created.field_key == "full_name"
    assert created.sort_order == 3
    assert created.options is None
    service.labels.write.assert_awaited_once_with(
        Language.EN, {list_field_label_key(created.id): "Full Name"}
    )
    assert service.activity.record.await_args.args[0] is ActivityAction.CREATE
    service.session.commit.assert_awaited_once()
    service.labels.publish.assert_called_once()


async def test_a_choice_field_keeps_its_options_tidied(service) -> None:
    created = await service.create(
        ListFieldCreate(
            list_category_id=LIST_ID,
            field_name="Size",
            field_key="size",
            field_type=FieldType.SELECT,
            options=[" S ", "M", "S"],
            sort_order=0,
        )
    )

    assert created.options == ["S", "M"]
    assert created.sort_order == 0
    service.repository.next_sort_order.assert_not_awaited()


async def test_a_choice_field_needs_options(service) -> None:
    with raises_message(BadRequestException, "custom_fields.options_required"):
        await service.create(
            ListFieldCreate(
                list_category_id=LIST_ID, field_name="Size", field_type="radio"
            )
        )


async def test_a_key_is_unique_within_its_list(service) -> None:
    service.repository.key_taken.return_value = True

    with raises_message(ConflictException, "lists.field_key_taken"):
        await service.create(ListFieldCreate(list_category_id=LIST_ID, field_name="Q"))

    service.repository.create.assert_not_awaited()


async def test_a_key_needs_a_letter_or_digit(service) -> None:
    with raises_message(BadRequestException, "custom_fields.key_unusable"):
        await service.create(
            ListFieldCreate(list_category_id=LIST_ID, field_name="Q", field_key="!!!")
        )


async def test_a_list_holds_a_limited_number_of_fields(service) -> None:
    service.repository.count_in_category.return_value = MAX_LIST_FIELDS

    with raises_message(BadRequestException, "lists.too_many_fields"):
        await service.create(ListFieldCreate(list_category_id=LIST_ID, field_name="Q"))


# -- Updating ---------------------------------------------------------------


async def test_an_explicit_null_changes_nothing(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field

    result = await service.update(
        field.id, ListFieldUpdate(field_name=None, status=None)
    )

    assert result is field
    service.repository.update.assert_not_awaited()


async def test_an_answered_field_stays_on_its_list(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field
    service.taxonomy.resolve.return_value = make_list(id=OTHER_LIST_ID, slug="team")
    service.repository.count_answers.return_value = 4

    with raises_message(ConflictException, "lists.field_answered_move"):
        await service.update(field.id, ListFieldUpdate(list_category_id=OTHER_LIST_ID))

    service.repository.update.assert_not_awaited()


async def test_an_unanswered_field_moves_to_the_end_of_another_list(
    service,
) -> None:
    field = make_field()
    other = make_list(id=OTHER_LIST_ID, slug="team")
    service.repository.get_or_raise.return_value = field
    service.taxonomy.resolve.return_value = other

    await service.update(field.id, ListFieldUpdate(list_category_id=OTHER_LIST_ID))

    assert field.list_category_id == OTHER_LIST_ID
    assert field.sort_order == 3
    # The key must be free on the list it moves to.
    service.repository.key_taken.assert_awaited_once_with(
        "question", OTHER_LIST_ID, exclude_id=field.id
    )


async def test_an_answered_field_keeps_its_type(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field
    service.repository.count_answers.return_value = 1

    with raises_message(ConflictException, "lists.field_answered_type"):
        await service.update(field.id, ListFieldUpdate(field_type=FieldType.NUMBER))


async def test_an_unanswered_field_changes_type(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field

    await service.update(
        field.id, ListFieldUpdate(field_type=FieldType.RADIO, options=["Yes", "No"])
    )

    assert (field.field_type, field.options) == ("radio", ["Yes", "No"])


async def test_an_option_in_use_cannot_be_taken_away(service) -> None:
    field = make_field(field_type="select", options=["S", "M", "L"])
    service.repository.get_or_raise.return_value = field
    service.repository.count_answers_with.return_value = 2

    with raises_message(ConflictException, "lists.option_in_use"):
        await service.update(field.id, ListFieldUpdate(options=["S", "M"]))

    service.repository.count_answers_with.assert_awaited_once_with(field, "L")


async def test_options_can_be_added_while_answers_exist(service) -> None:
    field = make_field(field_type="select", options=["S", "M"])
    service.repository.get_or_raise.return_value = field

    await service.update(field.id, ListFieldUpdate(options=["S", "M", "XL"]))

    assert field.options == ["S", "M", "XL"]
    service.repository.count_answers_with.assert_not_awaited()


async def test_a_new_key_is_checked_but_the_same_one_is_not(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field

    await service.update(field.id, ListFieldUpdate(field_key="Question"))
    service.repository.key_taken.assert_not_awaited()

    service.repository.key_taken.return_value = True
    with raises_message(ConflictException, "lists.field_key_taken"):
        await service.update(field.id, ListFieldUpdate(field_key="answer"))


async def test_a_name_in_another_language_goes_to_the_labels_only(
    service,
) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field

    with language_scope(Language.BN):
        await service.update(field.id, ListFieldUpdate(field_name="প্রশ্ন"))

    assert field.field_name == "Question"
    service.labels.write.assert_awaited_once_with(
        Language.BN, {list_field_label_key(field.id): "প্রশ্ন"}
    )
    new_values = service.activity.record.await_args.kwargs["new_values"]
    assert new_values == {"field_name": "প্রশ্ন"}


# -- Reordering, deleting, restoring -----------------------------------------


async def test_a_reorder_must_name_every_field_of_the_list(service) -> None:
    first, second = make_field(), make_field(field_key="answer", sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    with raises_message(BadRequestException, "lists.field_reorder_mismatch"):
        await service.reorder(first.id, [first.id])


async def test_a_reorder_numbers_the_fields_from_zero(service) -> None:
    first, second = make_field(), make_field(field_key="answer", sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    result = await service.reorder(first.id, [second.id, first.id])

    assert result == [second, first]
    assert (second.sort_order, first.sort_order) == (0, 1)
    service.session.commit.assert_awaited_once()


async def test_an_unchanged_order_writes_nothing(service) -> None:
    first, second = make_field(), make_field(field_key="answer", sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    await service.reorder(first.id, [first.id, second.id])

    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_an_answered_field_is_not_deleted(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field
    service.repository.count_answers.return_value = 7

    with raises_message(ConflictException, "lists.field_answered_delete"):
        await service.delete(field.id)

    service.repository.soft_delete.assert_not_awaited()


async def test_an_unanswered_field_is_soft_deleted(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field

    await service.delete(field.id)

    service.repository.soft_delete.assert_awaited_once_with(field)
    assert service.activity.record.await_args.args[0] is ActivityAction.DELETE
    service.session.commit.assert_awaited_once()


async def test_a_field_whose_key_was_taken_meanwhile_stays_deleted(
    service,
) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field
    service.taxonomy.ensure_restorable.return_value = field.list_category
    service.repository.key_taken.return_value = True

    with raises_message(ConflictException, "lists.field_key_taken"):
        await service.restore(field.id)

    service.repository.restore.assert_not_awaited()


async def test_a_restored_field_is_logged(service) -> None:
    field = make_field()
    service.repository.get_or_raise.return_value = field
    service.taxonomy.ensure_restorable.return_value = field.list_category
    service.repository.restore.side_effect = lambda row: row

    assert await service.restore(field.id) is field
    assert service.activity.record.await_args.args[0] is ActivityAction.RESTORE


# -- Reading a field --------------------------------------------------------


def test_a_field_reads_in_the_request_language(translations) -> None:
    field = make_field(field_type="select", options=["S"])
    field.created_by = field.updated_by = None
    field.created_at = field.updated_at = datetime.now(UTC)
    translations(list_field_label_key(field.id), Language.BN, "আকার")

    with language_scope(Language.BN):
        read = ListFieldRead.model_validate(field)

    assert read.field_name == "আকার"
    assert read.options == ["S"]
    assert read.list_category.slug == "faq"
