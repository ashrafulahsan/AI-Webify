"""The categories module's rules, with the repositories faked.

The tree's guards (no cycles, one type per tree, five levels at most), the
refusals that protect a branch, the tree builder, the label keys and the
schemas' own checks. What the SQL does is the integration tests' business.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.exceptions import BadRequestException, ConflictException
from app.core.i18n import Message, reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.categories.constants import (
    CATEGORY_SLUG_MAX_LENGTH,
    MAX_CATEGORY_DEPTH,
    category_label_key,
    category_type_label_key,
)
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.categories.schemas.category import (
    CategoryCreate,
    CategoryRead,
    CategoryReorder,
    CategoryUpdate,
)
from app.modules.categories.services.category import (
    IMAGE_TYPES,
    CategoryService,
    build_tree,
)
from app.modules.categories.services.category_type import CategoryTypeService
from app.modules.media.models.media_file import MediaFile
from app.modules.translations.constants import TRANSLATION_KEY_MAX_LENGTH
from tests.unit.helpers import raises_message

TYPE_ID = uuid.uuid4()


@contextmanager
def language_scope(language: Language) -> Iterator[None]:
    """Render as a request in `language` would."""
    token = set_current_language(language)
    try:
        yield
    finally:
        reset_language(token)


def make_type(**values) -> CategoryType:
    return CategoryType(
        id=values.pop("id", TYPE_ID),
        name=values.pop("name", "Blog Topics"),
        slug=values.pop("slug", "blog-topics"),
        status=values.pop("status", "active"),
        **values,
    )


def make_category(**values) -> Category:
    return Category(
        id=values.pop("id", uuid.uuid4()),
        name=values.pop("name", "Design"),
        slug=values.pop("slug", f"design-{uuid.uuid4().hex[:6]}"),
        category_type_id=values.pop("category_type_id", TYPE_ID),
        parent_category_id=values.pop("parent_category_id", None),
        sort_order=values.pop("sort_order", 0),
        status=values.pop("status", "active"),
        is_featured=values.pop("is_featured", False),
        custom_fields=values.pop("custom_fields", []),
        **values,
    )


@pytest.fixture
def service() -> CategoryService:
    service = CategoryService(AsyncMock())
    service.repository = AsyncMock()
    service.types = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), move_prefix=AsyncMock())
    service.picker = AsyncMock()
    service.menus = AsyncMock()
    service.list_items = AsyncMock()
    service.list_fields = AsyncMock()
    service.posts = AsyncMock()
    service.support_tickets = AsyncMock()
    service.repository.descendant_levels.return_value = []
    service.repository.ancestors_of.return_value = []
    service.repository.count_children.return_value = 0
    service.menus.count_in_category.return_value = 0
    service.list_items.count_in_category.return_value = 0
    service.list_fields.count_in_category.return_value = 0
    service.posts.count_in_category.return_value = 0
    service.support_tickets.count_in_category.return_value = 0
    return service


# -- Placing a category ----------------------------------------------------


async def test_a_parent_of_another_type_is_refused(service) -> None:
    service.types.get.return_value = make_type()
    service.repository.get.return_value = make_category(category_type_id=uuid.uuid4())

    with raises_message(BadRequestException, "categories.parent_other_type"):
        await service.create(
            CategoryCreate(
                name="Child", category_type_id=TYPE_ID, parent_category_id=uuid.uuid4()
            )
        )

    service.repository.create.assert_not_awaited()


async def test_an_unknown_type_is_refused(service) -> None:
    service.types.get.return_value = None

    with raises_message(BadRequestException, "categories.unknown_type"):
        await service.create(CategoryCreate(name="X", category_type_id=TYPE_ID))


async def test_a_category_cannot_be_its_own_parent(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category

    with raises_message(BadRequestException, "categories.own_parent"):
        await service.move(category.id, category.id)


async def test_a_category_cannot_move_under_its_own_branch(service) -> None:
    category = make_category()
    below = make_category(parent_category_id=category.id)
    service.repository.get_or_raise.return_value = category
    service.repository.get.return_value = below
    service.repository.descendant_levels.return_value = [{below.id}]

    with raises_message(BadRequestException, "categories.parent_is_descendant"):
        await service.move(category.id, below.id)

    service.repository.update.assert_not_awaited()


async def test_a_moved_branch_counts_its_own_depth(service) -> None:
    category = make_category()
    parent = make_category()
    service.repository.get_or_raise.return_value = category
    service.repository.get.return_value = parent
    # The parent sits at level 3, so the category would be at 4 and its two
    # levels of descendants at 5 and 6.
    service.repository.ancestors_of.return_value = [make_category(), make_category()]
    service.repository.descendant_levels.return_value = [{uuid.uuid4()}, {uuid.uuid4()}]

    with raises_message(BadRequestException, "categories.too_deep"):
        await service.move(category.id, parent.id)


async def test_a_branch_that_fits_is_moved_and_placed_last(service) -> None:
    category = make_category()
    parent = make_category()
    service.repository.get_or_raise.side_effect = [category, parent]
    service.repository.get.return_value = parent
    service.repository.ancestors_of.return_value = [make_category()] * (
        MAX_CATEGORY_DEPTH - 3
    )
    service.repository.descendant_levels.return_value = [{uuid.uuid4()}]
    service.repository.next_sort_order.return_value = 7
    service.repository.update.side_effect = lambda row, **values: row

    await service.move(category.id, parent.id)

    values = service.repository.update.await_args.kwargs
    assert values["parent_category_id"] == parent.id
    assert values["sort_order"] == 7
    assert service.activity.record.await_args.args[0] is ActivityAction.UPDATE
    service.session.commit.assert_awaited_once()


async def test_a_category_with_children_keeps_its_type(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type(id=uuid.uuid4())
    service.repository.count_children.return_value = 2

    with raises_message(BadRequestException, "categories.type_move_children"):
        await service.update(category.id, CategoryUpdate(category_type_id=uuid.uuid4()))


async def test_a_navigation_holding_menu_items_keeps_its_type(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type(id=uuid.uuid4())
    service.menus.count_in_category.return_value = 3

    with raises_message(BadRequestException, "categories.type_move_menu_items"):
        await service.update(category.id, CategoryUpdate(category_type_id=uuid.uuid4()))

    service.menus.count_in_category.assert_awaited_once_with(category.id)
    service.repository.update.assert_not_awaited()


@pytest.mark.parametrize("held", ["list_items", "list_fields"])
async def test_a_list_holding_entries_keeps_its_type(service, held) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type(id=uuid.uuid4())
    getattr(service, held).count_in_category.return_value = 1

    with raises_message(BadRequestException, "categories.type_move_list_entries"):
        await service.update(category.id, CategoryUpdate(category_type_id=uuid.uuid4()))

    service.repository.update.assert_not_awaited()


async def test_a_post_category_holding_posts_keeps_its_type(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type(id=uuid.uuid4())
    service.posts.count_in_category.return_value = 2

    with raises_message(BadRequestException, "categories.type_move_posts"):
        await service.update(category.id, CategoryUpdate(category_type_id=uuid.uuid4()))

    service.posts.count_in_category.assert_awaited_once_with(category.id)
    service.repository.update.assert_not_awaited()


async def test_an_explicit_null_leaves_required_fields_alone(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category

    result = await service.update(
        category.id, CategoryUpdate(name=None, status=None, is_featured=None)
    )

    assert result is category
    service.repository.update.assert_not_awaited()


# -- Reordering and deleting ------------------------------------------------


async def test_a_reorder_must_name_every_sibling(service) -> None:
    first, second = make_category(), make_category()
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    with raises_message(BadRequestException, "categories.reorder_mismatch"):
        await service.reorder(first.id, [first.id])


async def test_an_unchanged_order_writes_nothing(service) -> None:
    first = make_category(sort_order=0)
    second = make_category(sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    result = await service.reorder(first.id, [first.id, second.id])

    assert result == [first, second]
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_category_with_children_is_not_deleted(service) -> None:
    service.repository.get_or_raise.return_value = make_category()
    service.repository.count_children.return_value = 1

    with raises_message(ConflictException, "categories.has_children"):
        await service.delete(uuid.uuid4())

    service.repository.soft_delete.assert_not_awaited()


async def test_a_navigation_holding_menu_items_is_not_deleted(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.menus.count_in_category.return_value = 2

    with raises_message(ConflictException, "categories.has_menu_items"):
        await service.delete(category.id)

    service.menus.count_in_category.assert_awaited_once_with(category.id)
    service.repository.soft_delete.assert_not_awaited()


async def test_a_list_holding_items_is_not_deleted(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.list_items.count_in_category.return_value = 4

    with raises_message(ConflictException, "categories.has_list_items"):
        await service.delete(category.id)

    service.list_items.count_in_category.assert_awaited_once_with(category.id)
    service.repository.soft_delete.assert_not_awaited()


async def test_a_list_holding_fields_is_not_deleted(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.list_fields.count_in_category.return_value = 2

    with raises_message(ConflictException, "categories.has_list_fields"):
        await service.delete(category.id)

    service.list_fields.count_in_category.assert_awaited_once_with(category.id)
    service.repository.soft_delete.assert_not_awaited()


async def test_a_post_category_holding_posts_is_not_deleted(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.posts.count_in_category.return_value = 3

    with raises_message(ConflictException, "categories.has_posts"):
        await service.delete(category.id)

    service.posts.count_in_category.assert_awaited_once_with(category.id)
    service.repository.soft_delete.assert_not_awaited()


async def test_a_support_category_holding_tickets_is_not_deleted(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.support_tickets.count_in_category.return_value = 2

    with raises_message(ConflictException, "categories.has_support_tickets"):
        await service.delete(category.id)

    service.support_tickets.count_in_category.assert_awaited_once_with(category.id)
    service.repository.soft_delete.assert_not_awaited()


async def test_a_support_category_holding_tickets_keeps_its_type(service) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type(id=uuid.uuid4())
    service.support_tickets.count_in_category.return_value = 1

    with raises_message(BadRequestException, "categories.type_move_support_tickets"):
        await service.update(category.id, CategoryUpdate(category_type_id=uuid.uuid4()))

    service.repository.update.assert_not_awaited()


async def test_a_type_holding_categories_is_not_deleted() -> None:
    service = CategoryTypeService(AsyncMock())
    service.repository = AsyncMock()
    service.repository.get_or_raise.return_value = make_type()
    service.repository.count_categories.return_value = 3

    with raises_message(ConflictException, "category_types.still_in_use"):
        await service.delete(TYPE_ID)

    service.repository.soft_delete.assert_not_awaited()


async def test_a_category_waits_for_its_deleted_type(service) -> None:
    service.repository.get_or_raise.return_value = make_category()
    service.types.get.return_value = make_type(deleted_at="yesterday")

    with raises_message(ConflictException, "categories.restore_type_first"):
        await service.restore(uuid.uuid4())


async def test_a_category_waits_for_its_deleted_parent(service) -> None:
    service.repository.get_or_raise.return_value = make_category(
        parent_category_id=uuid.uuid4()
    )
    service.types.get.return_value = make_type()
    service.repository.get.return_value = make_category(deleted_at="yesterday")

    with raises_message(ConflictException, "categories.restore_parent_first"):
        await service.restore(uuid.uuid4())


# -- Images -----------------------------------------------------------------


async def test_a_new_categorys_image_is_picked_from_the_library(service) -> None:
    service.types.get.return_value = make_type()
    image_id, actor = uuid.uuid4(), object()
    service.picker.pick_one.side_effect = BadRequestException(
        Message("media.unknown", id=str(image_id))
    )

    with raises_message(BadRequestException, "media.unknown"):
        await service.create(
            CategoryCreate(name="X", category_type_id=TYPE_ID, image_media_id=image_id),
            actor=actor,
        )

    service.picker.pick_one.assert_awaited_once_with(
        image_id, actor=actor, accept=IMAGE_TYPES
    )
    service.repository.create.assert_not_awaited()


async def test_the_image_a_category_already_has_is_not_picked_again(service) -> None:
    image_id = uuid.uuid4()
    category = make_category(image_media_id=image_id)
    service.repository.get_or_raise.return_value = category
    service.repository.update.side_effect = lambda row, **values: row

    await service.update(category.id, CategoryUpdate(image_media_id=image_id))

    service.picker.pick_one.assert_not_awaited()
    service.activity.record.assert_not_awaited()


async def test_a_new_image_on_an_existing_category_is_picked(service) -> None:
    category = make_category(image_media_id=uuid.uuid4())
    service.repository.get_or_raise.return_value = category
    service.repository.update.side_effect = lambda row, **values: row
    image_id = uuid.uuid4()

    await service.update(category.id, CategoryUpdate(image_media_id=image_id))

    service.picker.pick_one.assert_awaited_once_with(
        image_id, actor=None, accept=IMAGE_TYPES
    )
    assert service.repository.update.await_args.kwargs["image_media_id"] == image_id


async def test_a_library_image_is_chosen_through_the_picker(service) -> None:
    category = make_category(image_media_id=uuid.uuid4())
    image = MediaFile(id=uuid.uuid4())
    service.repository.get_or_raise.return_value = category
    service.repository.update.side_effect = lambda row, **values: row
    service.picker.pick_one.return_value = image
    actor = MagicMock(id=uuid.uuid4())

    await service.choose_image(category.id, image.id, actor=actor)

    service.picker.pick_one.assert_awaited_once_with(
        image.id, actor=actor, accept=IMAGE_TYPES
    )
    assert service.repository.update.await_args.kwargs == {
        "image_media_id": image.id,
        "updated_by": actor.id,
    }
    assert service.activity.record.await_args.kwargs["new_values"] == {
        "image_media_id": str(image.id)
    }
    service.session.commit.assert_awaited_once()


async def test_choosing_the_image_a_category_has_writes_nothing(service) -> None:
    image_id = uuid.uuid4()
    category = make_category(image_media_id=image_id)
    service.repository.get_or_raise.return_value = category

    assert await service.choose_image(category.id, image_id) is category

    service.picker.pick_one.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_refused_choice_leaves_the_category_alone(service) -> None:
    service.repository.get_or_raise.return_value = make_category()
    service.picker.pick_one.side_effect = BadRequestException(
        Message("media.wrong_type", file="notes", type="Document", expected=["Image"])
    )

    with raises_message(BadRequestException, "media.wrong_type"):
        await service.choose_image(uuid.uuid4(), uuid.uuid4())

    service.repository.update.assert_not_awaited()


async def test_clearing_a_missing_image_writes_nothing(service) -> None:
    category = make_category(image_media_id=None)
    service.repository.get_or_raise.return_value = category

    assert await service.clear_image(category.id) is category

    service.repository.update.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_restored_category_lets_go_of_a_trashed_image(service) -> None:
    trashed = MediaFile(id=uuid.uuid4(), url="/media/x.png", deleted_at="yesterday")
    category = make_category(image_media_id=trashed.id, image_media=trashed)
    service.repository.get_or_raise.return_value = category
    service.types.get.return_value = make_type()
    service.repository.restore.side_effect = lambda row: row

    await service.restore(category.id)

    assert category.image_media_id is None


async def test_a_failed_image_upload_removes_the_stored_file(
    service, monkeypatch
) -> None:
    category = make_category()
    service.repository.get_or_raise.return_value = category
    service.repository.update.side_effect = RuntimeError("database down")
    media = MagicMock(
        add_upload=AsyncMock(return_value=MediaFile(id=uuid.uuid4())),
        discard_pending=AsyncMock(),
    )
    monkeypatch.setattr(
        "app.modules.categories.services.category.MediaService",
        lambda session, storage: media,
    )

    with pytest.raises(RuntimeError):
        await service.set_image(category.id, MagicMock(), MagicMock())

    media.discard_pending.assert_awaited_once()
    media.publish.assert_not_called()
    service.session.commit.assert_not_awaited()


# -- Tree -------------------------------------------------------------------


def test_the_tree_nests_rows_and_promotes_orphans() -> None:
    root = make_category(name="Root")
    child = make_category(name="Child", parent_category_id=root.id)
    orphan = make_category(name="Orphan", parent_category_id=uuid.uuid4())

    tree = build_tree([root, child, orphan])

    assert [node.id for node in tree] == [root.id, orphan.id]
    assert [node.id for node in tree[0].children] == [child.id]


def test_tree_nodes_read_in_the_request_language(translations) -> None:
    row = make_category(name="Design", slug="web-design")
    translations(category_label_key("web-design"), Language.BN, "ডিজাইন")

    with language_scope(Language.BN):
        (node,) = build_tree([row])

    assert node.name == "ডিজাইন"
    assert node.status_label == "সক্রিয়"


# -- Keys and schemas -------------------------------------------------------


def test_label_keys_use_underscores_and_fit_the_key_column() -> None:
    longest = "a" * CATEGORY_SLUG_MAX_LENGTH

    assert category_label_key("web-design") == "labels.category.web_design.name"
    assert (
        category_type_label_key("blog-topics", "description")
        == "labels.category_type.blog_topics.description"
    )
    assert len(category_type_label_key(longest, "description")) <= (
        TRANSLATION_KEY_MAX_LENGTH
    )


def test_a_reorder_cannot_repeat_an_id() -> None:
    same = uuid.uuid4()

    with pytest.raises(ValidationError) as caught:
        CategoryReorder(ids=[same, same])

    assert caught.value.errors()[0]["type"] == "ids_repeated"


def test_a_category_reads_in_the_request_language(translations) -> None:
    category = make_category(
        slug="web-design",
        description="Sites.",
        category_type=make_type(),
        created_by=None,
        updated_by=None,
        created_at="2026-12-16T00:00:00Z",
        updated_at="2026-12-16T00:00:00Z",
    )
    translations(category_label_key("web-design"), Language.BN, "ওয়েব ডিজাইন")
    translations(category_type_label_key("blog-topics"), Language.BN, "ব্লগ")

    with language_scope(Language.BN):
        read = CategoryRead.model_validate(category)

    assert read.name == "ওয়েব ডিজাইন"
    assert read.description == "Sites."
    assert read.category_type.name == "ব্লগ"
