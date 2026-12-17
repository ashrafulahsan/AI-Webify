"""The rules of list items and their answers, with the repositories faked.

An item answers its own list's fields (`resolve_values`, tested on its own
in `test_list_values.py`); here is what the service does around that: a
submission replaces the answers but keeps those of inactive fields, a move
to another list needs that list's answers, slugs and labels follow the
category conventions, and the picture comes from the media library.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.constants import Language, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.core.i18n import reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.categories.models.category import Category
from app.modules.lists.constants import (
    LIST_CATEGORY_TYPE_ID,
    list_item_label_key,
    list_item_label_prefix,
)
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.models.list_item_value import ListItemValue
from app.modules.lists.repositories.list_item import ListItemRepository
from app.modules.lists.schemas.list_item import (
    ListItemCreate,
    ListItemUpdate,
    ListItemValueInput,
)
from app.modules.lists.services import list_item as list_item_module
from app.modules.lists.services.list_item import IMAGE_TYPES, ListItemService
from tests.unit.factories import make_media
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
    return ListField(
        id=values.pop("id", uuid.uuid4()),
        list_category_id=values.pop("list_category_id", LIST_ID),
        field_name=values.pop("field_name", "Answer"),
        field_key=values.pop("field_key", "answer"),
        field_type=values.pop("field_type", "text"),
        field_requiredness=values.pop("field_requiredness", False),
        options=values.pop("options", None),
        status=values.pop("status", "active"),
        sort_order=values.pop("sort_order", 0),
        **values,
    )


def make_value(field: ListField, value: str) -> ListItemValue:
    return ListItemValue(
        id=uuid.uuid4(), list_field_id=field.id, field=field, value=value
    )


def make_item(**values) -> ListItem:
    category = values.pop("list_category", make_list())
    return ListItem(
        id=values.pop("id", uuid.uuid4()),
        title=values.pop("title", "How do I pay?"),
        slug=values.pop("slug", "how-do-i-pay"),
        description=values.pop("description", None),
        link=None,
        video_link=None,
        image_media_id=values.pop("image_media_id", None),
        list_category_id=category.id,
        list_category=category,
        sort_order=values.pop("sort_order", 0),
        status=values.pop("status", "active"),
        values=values.pop("values", []),
        **values,
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


ANSWER = make_field()


@pytest.fixture
def service() -> ListItemService:
    service = ListItemService(AsyncMock())
    service.repository = AsyncMock()
    service.fields = AsyncMock()
    service.taxonomy = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), move_prefix=AsyncMock())
    service.picker = AsyncMock()
    service.taxonomy.resolve.return_value = make_list()
    service.fields.list_for_category.return_value = [ANSWER]
    service.repository.slug_exists.return_value = False
    service.repository.next_sort_order.return_value = 2
    service.repository.create.side_effect = lambda **values: ListItem(
        id=uuid.uuid4(), **values
    )
    service.repository.update.side_effect = _apply
    service.repository.reload.side_effect = lambda item: item
    # The real thing: it only edits the loaded collection, then flushes.
    service.repository.set_values.side_effect = ListItemRepository(
        AsyncMock()
    ).set_values
    return service


def answer(value, field: ListField = ANSWER) -> ListItemValueInput:
    return ListItemValueInput(field_id=field.id, value=value)


# -- Reads ------------------------------------------------------------------


async def test_an_unknown_slug_is_not_found(service) -> None:
    service.repository.get_by_slug.return_value = None

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.get_by_slug("nowhere")


async def test_items_read_in_list_order_by_default(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_items(
        MagicMock(), list_category_id=LIST_ID, sort_order=SortOrder.DESC
    )

    call = service.repository.paginate.await_args
    assert call.kwargs["sort_order"] is SortOrder.ASC
    assert len(call.kwargs["filters"]) == 1


# -- Creating ---------------------------------------------------------------


async def test_a_new_item_answers_its_list_and_goes_last(service) -> None:
    created = await service.create(
        ListItemCreate(
            title="How do I pay?",
            description="Billing",
            list_category_id=LIST_ID,
            values=[answer("By card.")],
        )
    )

    assert created.slug == "how-do-i-pay"
    assert created.sort_order == 2
    assert [(row.field, row.value) for row in created.values] == [(ANSWER, "By card.")]
    service.labels.write.assert_awaited_once_with(
        Language.EN,
        {
            list_item_label_key("how-do-i-pay", "title"): "How do I pay?",
            list_item_label_key("how-do-i-pay", "description"): "Billing",
        },
    )
    new_values = service.activity.record.await_args.kwargs["new_values"]
    assert new_values["values"] == {"answer": "By card."}
    service.session.commit.assert_awaited_once()
    service.repository.reload.assert_awaited_once_with(created)


async def test_a_missing_required_answer_creates_nothing(service) -> None:
    service.fields.list_for_category.return_value = [
        make_field(field_requiredness=True)
    ]

    with raises_message(BadRequestException, "lists.field_required"):
        await service.create(ListItemCreate(title="Q", list_category_id=LIST_ID))

    service.repository.create.assert_not_awaited()


async def test_a_picture_comes_from_the_library(service) -> None:
    media_id = uuid.uuid4()

    await service.create(
        ListItemCreate(title="Q", list_category_id=LIST_ID, image_media_id=media_id)
    )

    service.picker.pick_one.assert_awaited_once_with(
        media_id, actor=None, accept=IMAGE_TYPES
    )


async def test_a_chosen_slug_must_be_free(service) -> None:
    service.repository.slug_exists.return_value = True

    with raises_message(ConflictException, "errors.slug_taken"):
        await service.create(
            ListItemCreate(title="Q", list_category_id=LIST_ID, slug="taken")
        )


# -- Updating ---------------------------------------------------------------


async def test_nothing_sent_changes_nothing(service) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item

    assert await service.update(item.id, ListItemUpdate(title=None)) is item
    service.repository.update.assert_not_awaited()


async def test_a_submission_replaces_the_answers_in_place(service) -> None:
    note = make_field(field_name="Note", field_key="note")
    service.fields.list_for_category.return_value = [ANSWER, note]
    stored = make_value(ANSWER, "Old")
    item = make_item(values=[stored, make_value(note, "Remove me")])
    service.repository.get_or_raise.return_value = item

    await service.update(item.id, ListItemUpdate(values=[answer("New")]))

    assert item.values == [stored]
    assert stored.value == "New"
    record = service.activity.record.await_args.kwargs
    assert record["old_values"]["values"] == {"answer": "Old", "note": "Remove me"}
    assert record["new_values"]["values"] == {"answer": "New"}


async def test_answers_to_inactive_fields_are_kept(service) -> None:
    retired = make_field(field_name="Old", field_key="old", status="inactive")
    service.fields.list_for_category.return_value = [ANSWER, retired]
    kept = make_value(retired, "Still here")
    item = make_item(values=[kept])
    service.repository.get_or_raise.return_value = item

    await service.update(item.id, ListItemUpdate(values=[answer("Yes")]))

    assert kept in item.values
    assert {row.value for row in item.values} == {"Still here", "Yes"}


async def test_the_same_answers_again_log_nothing(service) -> None:
    item = make_item(values=[make_value(ANSWER, "Same")])
    service.repository.get_or_raise.return_value = item

    await service.update(item.id, ListItemUpdate(values=[answer("Same")]))

    service.activity.record.assert_not_awaited()
    service.session.commit.assert_awaited_once()


async def test_a_move_needs_the_new_lists_answers(service) -> None:
    item = make_item(values=[make_value(ANSWER, "By card.")])
    service.repository.get_or_raise.return_value = item
    service.taxonomy.resolve.return_value = make_list(id=OTHER_LIST_ID, slug="team")

    with raises_message(BadRequestException, "lists.move_needs_values"):
        await service.update(item.id, ListItemUpdate(list_category_id=OTHER_LIST_ID))

    service.repository.update.assert_not_awaited()


async def test_a_move_replaces_every_answer_and_goes_last(service) -> None:
    role = make_field(list_category_id=OTHER_LIST_ID, field_key="role")
    retired = make_field(field_key="old", status="inactive")
    item = make_item(
        values=[make_value(ANSWER, "By card."), make_value(retired, "Gone")]
    )
    service.repository.get_or_raise.return_value = item
    service.taxonomy.resolve.return_value = make_list(id=OTHER_LIST_ID, slug="team")
    service.fields.list_for_category.return_value = [role]

    await service.update(
        item.id,
        ListItemUpdate(list_category_id=OTHER_LIST_ID, values=[answer("CEO", role)]),
    )

    assert item.list_category_id == OTHER_LIST_ID
    assert item.sort_order == 2
    assert [(row.field, row.value) for row in item.values] == [(role, "CEO")]
    service.fields.list_for_category.assert_awaited_once_with(OTHER_LIST_ID)


async def test_an_item_without_answers_moves_without_any(service) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item
    service.taxonomy.resolve.return_value = make_list(id=OTHER_LIST_ID, slug="team")
    service.fields.list_for_category.return_value = []

    await service.update(item.id, ListItemUpdate(list_category_id=OTHER_LIST_ID))

    assert item.list_category_id == OTHER_LIST_ID


async def test_a_new_slug_moves_the_labels(service) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item

    await service.update(item.id, ListItemUpdate(slug="Paying"))

    assert item.slug == "paying"
    service.labels.move_prefix.assert_awaited_once_with(
        list_item_label_prefix("how-do-i-pay"), list_item_label_prefix("paying")
    )


async def test_its_own_slug_sent_back_changes_nothing(service) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item

    await service.update(item.id, ListItemUpdate(slug="how-do-i-pay"))

    service.labels.move_prefix.assert_not_awaited()
    service.repository.slug_exists.assert_not_awaited()


async def test_a_title_in_another_language_goes_to_the_labels_only(
    service,
) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item

    with language_scope(Language.BN):
        await service.update(item.id, ListItemUpdate(title="কীভাবে পরিশোধ করব?"))

    assert item.title == "How do I pay?"
    service.labels.write.assert_awaited_once_with(
        Language.BN,
        {list_item_label_key("how-do-i-pay", "title"): "কীভাবে পরিশোধ করব?"},
    )


# -- Reordering -------------------------------------------------------------


async def test_a_reorder_must_name_every_item_of_the_list(service) -> None:
    first, second = make_item(), make_item(slug="second", sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    with raises_message(BadRequestException, "lists.reorder_mismatch"):
        await service.reorder(first.id, [second.id])


async def test_a_reorder_numbers_the_items_from_zero(service) -> None:
    first, second = make_item(), make_item(slug="second", sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    assert await service.reorder(first.id, [second.id, first.id]) == [second, first]
    assert (second.sort_order, first.sort_order) == (0, 1)
    assert service.activity.record.await_args.kwargs["new_values"] == {
        "item_order": [str(second.id), str(first.id)]
    }


# -- The picture ------------------------------------------------------------


async def test_choosing_the_same_picture_changes_nothing(service) -> None:
    media_id = uuid.uuid4()
    item = make_item(image_media_id=media_id)
    service.repository.get_or_raise.return_value = item

    assert await service.choose_image(item.id, media_id) is item
    service.picker.pick_one.assert_not_awaited()


async def test_choosing_a_picture_is_logged(service) -> None:
    item = make_item()
    image = make_media()
    service.repository.get_or_raise.return_value = item
    service.picker.pick_one.return_value = image

    await service.choose_image(item.id, image.id)

    assert item.image_media_id == image.id
    assert service.activity.record.await_args.kwargs["new_values"] == {
        "image_media_id": str(image.id)
    }


async def test_clearing_no_picture_changes_nothing(service) -> None:
    item = make_item()
    service.repository.get_or_raise.return_value = item

    assert await service.clear_image(item.id) is item
    service.activity.record.assert_not_awaited()


async def test_clearing_a_picture_keeps_the_file(service) -> None:
    media_id = uuid.uuid4()
    item = make_item(image_media_id=media_id)
    service.repository.get_or_raise.return_value = item

    await service.clear_image(item.id)

    assert item.image_media_id is None
    assert service.activity.record.await_args.kwargs["old_values"] == {
        "image_media_id": str(media_id)
    }


async def test_a_failed_upload_leaves_no_file_behind(service, monkeypatch) -> None:
    media = MagicMock(
        add_upload=AsyncMock(side_effect=BadRequestException()),
        discard_pending=AsyncMock(),
    )
    monkeypatch.setattr(list_item_module, "MediaService", lambda *args: media)
    service.repository.get_or_raise.return_value = make_item()

    with pytest.raises(BadRequestException):
        await service.set_image(uuid.uuid4(), MagicMock(), MagicMock())

    media.discard_pending.assert_awaited_once()
    service.session.commit.assert_not_awaited()


async def test_an_uploaded_picture_is_published_after_the_commit(
    service, monkeypatch
) -> None:
    image = make_media()
    media = MagicMock(add_upload=AsyncMock(return_value=image))
    monkeypatch.setattr(list_item_module, "MediaService", lambda *args: media)
    item = make_item()
    service.repository.get_or_raise.return_value = item

    await service.set_image(item.id, MagicMock(), MagicMock())

    assert item.image_media_id == image.id
    service.session.commit.assert_awaited_once()
    media.publish.assert_called_once()


# -- Deleting and restoring --------------------------------------------------


async def test_a_deleted_item_keeps_its_answers(service) -> None:
    item = make_item(values=[make_value(ANSWER, "Kept")])
    service.repository.get_or_raise.return_value = item

    await service.delete(item.id)

    service.repository.soft_delete.assert_awaited_once_with(item)
    assert len(item.values) == 1
    assert service.activity.record.await_args.args[0] is ActivityAction.DELETE


async def test_a_restored_item_lets_go_of_a_trashed_picture(service) -> None:
    image = make_media()
    image.deleted_at = datetime.now(UTC)
    item = make_item(image_media_id=image.id)
    item.image_media = image
    service.repository.get_or_raise.return_value = item
    service.repository.restore.side_effect = lambda row: row

    await service.restore(item.id)

    assert item.image_media_id is None
    service.taxonomy.ensure_restorable.assert_awaited_once_with(LIST_ID)
    assert service.activity.record.await_args.args[0] is ActivityAction.RESTORE
