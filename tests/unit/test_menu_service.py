"""The menus module's rules, with the repositories faked.

The taxonomy rule (an item's navigation is a category of the Menu Category
type), the tree's guards (no cycles, one navigation per tree, five levels at
most), the refusals that protect a branch, the website's view of a tree, the
label keys and the schemas' own checks. What the SQL does is the integration
tests' business.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from app.core.constants import Language, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.core.i18n import Message, reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.media.models.media_file import MediaFile
from app.modules.menus.constants import (
    MAX_MENU_DEPTH,
    MENU_CATEGORY_TYPE_ID,
    MENU_CATEGORY_TYPE_SLUG,
    menu_label_key,
    menu_label_prefix,
)
from app.modules.menus.models.menu import Menu
from app.modules.menus.schemas.menu import (
    MenuCreate,
    MenuNode,
    MenuPublicNode,
    MenuRead,
    MenuReorder,
    MenuUpdate,
)
from app.modules.menus.services.menu import (
    IMAGE_TYPES,
    MenuService,
    build_tree,
    visible_rows,
)
from app.modules.translations.constants import TRANSLATION_KEY_MAX_LENGTH
from tests.unit.helpers import raises_message

NAVIGATION_ID = uuid.uuid4()


@contextmanager
def language_scope(language: Language) -> Iterator[None]:
    """Render as a request in `language` would."""
    token = set_current_language(language)
    try:
        yield
    finally:
        reset_language(token)


def make_taxonomy(**values) -> CategoryType:
    return CategoryType(
        id=values.pop("id", MENU_CATEGORY_TYPE_ID),
        name=values.pop("name", "Menu Category"),
        slug=values.pop("slug", MENU_CATEGORY_TYPE_SLUG),
        status=values.pop("status", "active"),
        **values,
    )


def make_navigation(**values) -> Category:
    """A category of the Menu Category type: one navigation."""
    return Category(
        id=values.pop("id", NAVIGATION_ID),
        name=values.pop("name", "Main menu"),
        slug=values.pop("slug", "main-menu"),
        category_type_id=values.pop("category_type_id", MENU_CATEGORY_TYPE_ID),
        parent_category_id=None,
        sort_order=0,
        status=values.pop("status", "active"),
        is_featured=False,
        **values,
    )


def make_menu(**values) -> Menu:
    return Menu(
        id=values.pop("id", uuid.uuid4()),
        title=values.pop("title", "About"),
        menu_category_id=values.pop("menu_category_id", NAVIGATION_ID),
        parent_id=values.pop("parent_id", None),
        sort_order=values.pop("sort_order", 0),
        status=values.pop("status", "active"),
        **values,
    )


@pytest.fixture
def service() -> MenuService:
    service = MenuService(AsyncMock())
    service.repository = AsyncMock()
    service.categories = AsyncMock()
    service.types = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock())
    service.picker = AsyncMock()
    service.types.get.return_value = make_taxonomy()
    service.categories.get.return_value = make_navigation()
    service.repository.descendant_levels.return_value = []
    service.repository.ancestors_of.return_value = []
    service.repository.count_children.return_value = 0
    service.repository.update.side_effect = lambda row, **values: row
    return service


# -- The navigation an item belongs to ---------------------------------------


async def test_a_category_of_another_type_is_not_a_menu(service) -> None:
    service.categories.get.return_value = make_navigation(category_type_id=uuid.uuid4())

    with raises_message(BadRequestException, "menus.not_a_menu_category"):
        await service.create(MenuCreate(title="X", menu_category_id=NAVIGATION_ID))

    service.repository.create.assert_not_awaited()


async def test_an_inactive_navigation_takes_no_new_items(service) -> None:
    service.categories.get.return_value = make_navigation(status="inactive")

    with raises_message(BadRequestException, "menus.category_inactive"):
        await service.create(MenuCreate(title="X", menu_category_id=NAVIGATION_ID))


async def test_an_unknown_navigation_is_refused(service) -> None:
    service.categories.get.return_value = None

    with raises_message(BadRequestException, "menus.unknown_category"):
        await service.create(MenuCreate(title="X", menu_category_id=NAVIGATION_ID))


async def test_a_missing_taxonomy_is_named(service) -> None:
    service.types.get.return_value = None
    service.types.get_by_slug.return_value = None

    with raises_message(ConflictException, "menus.taxonomy_missing"):
        await service.menu_categories()


async def test_the_taxonomy_is_found_by_slug_when_its_id_differs(service) -> None:
    other_id = uuid.uuid4()
    service.types.get.return_value = None
    service.types.get_by_slug.return_value = make_taxonomy(id=other_id)
    service.categories.list_for_type.return_value = []

    await service.menu_categories(active_only=True)

    service.types.get_by_slug.assert_awaited_once_with(MENU_CATEGORY_TYPE_SLUG)
    service.categories.list_for_type.assert_awaited_once_with(
        other_id, active_only=True
    )


async def test_the_admin_tree_reaches_an_inactive_navigation(service) -> None:
    service.categories.get.return_value = make_navigation(status="inactive")
    service.repository.list_for_category.return_value = [make_menu()]

    tree = await service.tree(NAVIGATION_ID)

    assert len(tree) == 1


# -- Placing an item -----------------------------------------------------------


async def test_a_new_item_goes_last_and_is_recorded(service) -> None:
    service.repository.next_sort_order.return_value = 4
    service.repository.create.side_effect = lambda **values: Menu(
        id=uuid.uuid4(), **values
    )
    actor = MagicMock(id=uuid.uuid4())

    created = await service.create(
        MenuCreate(
            title="  About   us ",
            description="Who we are.",
            link="/about",
            menu_category_id=NAVIGATION_ID,
        ),
        actor=actor,
    )

    service.repository.next_sort_order.assert_awaited_once_with(NAVIGATION_ID, None)
    values = service.repository.create.await_args.kwargs
    assert values["title"] == "About us"
    assert values["sort_order"] == 4
    assert values["created_by"] == actor.id
    language, labels = service.labels.write.await_args.args
    assert language is Language.EN
    assert labels == {
        menu_label_key(created.id, "title"): "About us",
        menu_label_key(created.id, "description"): "Who we are.",
    }
    assert service.activity.record.await_args.args[0] is ActivityAction.CREATE
    service.session.commit.assert_awaited_once()
    service.labels.publish.assert_called_once()


async def test_a_parent_of_another_navigation_is_refused(service) -> None:
    service.repository.get.return_value = make_menu(menu_category_id=uuid.uuid4())

    with raises_message(BadRequestException, "menus.parent_other_menu"):
        await service.create(
            MenuCreate(
                title="Child", menu_category_id=NAVIGATION_ID, parent_id=uuid.uuid4()
            )
        )

    service.repository.create.assert_not_awaited()


async def test_an_unknown_parent_is_refused(service) -> None:
    service.repository.get.return_value = None

    with raises_message(BadRequestException, "menus.unknown_parent"):
        await service.create(
            MenuCreate(
                title="X", menu_category_id=NAVIGATION_ID, parent_id=uuid.uuid4()
            )
        )


async def test_a_new_item_may_not_nest_too_deep(service) -> None:
    service.repository.get.return_value = make_menu()
    service.repository.ancestors_of.return_value = [make_menu()] * (MAX_MENU_DEPTH - 1)

    with raises_message(BadRequestException, "menus.too_deep"):
        await service.create(
            MenuCreate(
                title="X", menu_category_id=NAVIGATION_ID, parent_id=uuid.uuid4()
            )
        )


async def test_an_item_cannot_be_its_own_parent(service) -> None:
    menu = make_menu()
    service.repository.get_or_raise.return_value = menu

    with raises_message(BadRequestException, "menus.own_parent"):
        await service.move(menu.id, menu.id)


async def test_an_item_cannot_move_under_its_own_branch(service) -> None:
    menu = make_menu()
    below = make_menu(parent_id=menu.id)
    service.repository.get_or_raise.return_value = menu
    service.repository.get.return_value = below
    service.repository.descendant_levels.return_value = [{below.id}]

    with raises_message(BadRequestException, "menus.parent_is_descendant"):
        await service.move(menu.id, below.id)

    service.repository.update.assert_not_awaited()


async def test_a_moved_branch_counts_its_own_depth(service) -> None:
    menu, parent = make_menu(), make_menu()
    service.repository.get_or_raise.return_value = menu
    service.repository.get.return_value = parent
    # The parent sits at level 3, so the item would be at 4 and its two
    # levels of descendants at 5 and 6.
    service.repository.ancestors_of.return_value = [make_menu(), make_menu()]
    service.repository.descendant_levels.return_value = [{uuid.uuid4()}, {uuid.uuid4()}]

    with raises_message(BadRequestException, "menus.too_deep"):
        await service.move(menu.id, parent.id)


async def test_a_branch_that_fits_is_moved_and_placed_last(service) -> None:
    menu, parent = make_menu(), make_menu()
    service.repository.get_or_raise.side_effect = [menu, parent]
    service.repository.get.return_value = parent
    service.repository.ancestors_of.return_value = [make_menu()] * (MAX_MENU_DEPTH - 3)
    service.repository.descendant_levels.return_value = [{uuid.uuid4()}]
    service.repository.next_sort_order.return_value = 7

    await service.move(menu.id, parent.id)

    values = service.repository.update.await_args.kwargs
    assert values["parent_id"] == parent.id
    assert values["sort_order"] == 7
    description = service.activity.record.await_args.kwargs["description"]
    assert description.key == "activity.menus.moved"
    service.session.commit.assert_awaited_once()


async def test_moving_to_where_it_is_writes_nothing(service) -> None:
    menu = make_menu(parent_id=None)
    service.repository.get_or_raise.return_value = menu

    assert await service.move(menu.id, None) is menu

    service.repository.update.assert_not_awaited()


async def test_an_item_with_children_keeps_its_navigation(service) -> None:
    menu = make_menu()
    service.repository.get_or_raise.return_value = menu
    service.categories.get.return_value = make_navigation(id=uuid.uuid4())
    service.repository.count_children.return_value = 2

    with raises_message(BadRequestException, "menus.category_move_children"):
        await service.update(menu.id, MenuUpdate(menu_category_id=uuid.uuid4()))


async def test_a_new_navigation_places_the_item_last(service) -> None:
    menu = make_menu()
    other = uuid.uuid4()
    service.repository.get_or_raise.return_value = menu
    service.categories.get.return_value = make_navigation(id=other)
    service.repository.next_sort_order.return_value = 3

    await service.update(menu.id, MenuUpdate(menu_category_id=other))

    service.repository.next_sort_order.assert_awaited_once_with(other, None)
    values = service.repository.update.await_args.kwargs
    assert values["menu_category_id"] == other
    assert values["sort_order"] == 3


async def test_an_explicit_null_leaves_required_fields_alone(service) -> None:
    menu = make_menu()
    service.repository.get_or_raise.return_value = menu

    result = await service.update(
        menu.id, MenuUpdate(title=None, status=None, sort_order=None)
    )

    assert result is menu
    service.repository.update.assert_not_awaited()


async def test_another_languages_title_goes_to_the_translations_only(
    service,
) -> None:
    menu = make_menu(title="About")
    service.repository.get_or_raise.return_value = menu

    with language_scope(Language.BN):
        await service.update(menu.id, MenuUpdate(title="আমাদের সম্পর্কে"))

    assert "title" not in service.repository.update.await_args.kwargs
    language, labels = service.labels.write.await_args.args
    assert language is Language.BN
    assert labels == {menu_label_key(menu.id): "আমাদের সম্পর্কে"}


async def test_the_list_reads_in_sibling_order_by_default(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_menus(MagicMock(), sort_order=SortOrder.DESC)
    assert service.repository.paginate.await_args.kwargs["sort_order"] is SortOrder.ASC

    await service.list_menus(MagicMock(), sort_by="title", sort_order=SortOrder.DESC)
    assert service.repository.paginate.await_args.kwargs["sort_order"] is (
        SortOrder.DESC
    )


# -- Reordering, deleting and restoring ----------------------------------------


async def test_a_reorder_must_name_every_sibling(service) -> None:
    first, second = make_menu(), make_menu()
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    with raises_message(BadRequestException, "menus.reorder_mismatch"):
        await service.reorder(first.id, [first.id])


async def test_a_reorder_numbers_the_siblings_from_zero(service) -> None:
    first = make_menu(sort_order=0)
    second = make_menu(sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    result = await service.reorder(first.id, [second.id, first.id])

    assert result == [second, first]
    assert (second.sort_order, first.sort_order) == (0, 1)
    service.session.commit.assert_awaited_once()


async def test_an_unchanged_order_writes_nothing(service) -> None:
    first = make_menu(sort_order=0)
    second = make_menu(sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    result = await service.reorder(first.id, [first.id, second.id])

    assert result == [first, second]
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_an_item_with_children_is_not_deleted(service) -> None:
    service.repository.get_or_raise.return_value = make_menu()
    service.repository.count_children.return_value = 1

    with raises_message(ConflictException, "menus.has_children"):
        await service.delete(uuid.uuid4())

    service.repository.soft_delete.assert_not_awaited()


async def test_an_item_waits_for_its_deleted_navigation(service) -> None:
    service.repository.get_or_raise.return_value = make_menu()
    service.categories.get.return_value = make_navigation(deleted_at="yesterday")

    with raises_message(ConflictException, "menus.restore_category_first"):
        await service.restore(uuid.uuid4())


async def test_an_item_waits_for_its_deleted_parent(service) -> None:
    service.repository.get_or_raise.return_value = make_menu(parent_id=uuid.uuid4())
    service.repository.get.return_value = make_menu(deleted_at="yesterday")

    with raises_message(ConflictException, "menus.restore_parent_first"):
        await service.restore(uuid.uuid4())


async def test_an_item_whose_category_left_the_menus_stays_deleted(service) -> None:
    service.repository.get_or_raise.return_value = make_menu()
    service.categories.get.return_value = make_navigation(category_type_id=uuid.uuid4())

    with raises_message(BadRequestException, "menus.not_a_menu_category"):
        await service.restore(uuid.uuid4())

    service.repository.restore.assert_not_awaited()


async def test_a_restored_item_lets_go_of_a_trashed_image(service) -> None:
    trashed = MediaFile(id=uuid.uuid4(), url="/media/x.png", deleted_at="yesterday")
    menu = make_menu(image_media_id=trashed.id, image_media=trashed)
    service.repository.get_or_raise.return_value = menu
    service.repository.restore.side_effect = lambda row: row

    await service.restore(menu.id)

    assert menu.image_media_id is None
    assert service.activity.record.await_args.args[0] is ActivityAction.RESTORE


# -- Images ------------------------------------------------------------------


async def test_a_new_items_image_is_picked_from_the_library(service) -> None:
    image_id, actor = uuid.uuid4(), object()
    service.picker.pick_one.side_effect = BadRequestException(
        Message("media.unknown", id=str(image_id))
    )

    with raises_message(BadRequestException, "media.unknown"):
        await service.create(
            MenuCreate(
                title="X", menu_category_id=NAVIGATION_ID, image_media_id=image_id
            ),
            actor=actor,
        )

    service.picker.pick_one.assert_awaited_once_with(
        image_id, actor=actor, accept=IMAGE_TYPES
    )
    service.repository.create.assert_not_awaited()


async def test_a_library_image_is_chosen_through_the_picker(service) -> None:
    menu = make_menu(image_media_id=uuid.uuid4())
    image = MediaFile(id=uuid.uuid4())
    service.repository.get_or_raise.return_value = menu
    service.picker.pick_one.return_value = image
    actor = MagicMock(id=uuid.uuid4())

    await service.choose_image(menu.id, image.id, actor=actor)

    service.picker.pick_one.assert_awaited_once_with(
        image.id, actor=actor, accept=IMAGE_TYPES
    )
    assert service.repository.update.await_args.kwargs == {
        "image_media_id": image.id,
        "updated_by": actor.id,
    }
    service.session.commit.assert_awaited_once()


async def test_choosing_the_image_an_item_has_writes_nothing(service) -> None:
    image_id = uuid.uuid4()
    menu = make_menu(image_media_id=image_id)
    service.repository.get_or_raise.return_value = menu

    assert await service.choose_image(menu.id, image_id) is menu

    service.picker.pick_one.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_clearing_a_missing_image_writes_nothing(service) -> None:
    menu = make_menu(image_media_id=None)
    service.repository.get_or_raise.return_value = menu

    assert await service.clear_image(menu.id) is menu

    service.repository.update.assert_not_awaited()


async def test_a_failed_image_upload_removes_the_stored_file(
    service, monkeypatch
) -> None:
    menu = make_menu()
    service.repository.get_or_raise.return_value = menu
    service.repository.update.side_effect = RuntimeError("database down")
    media = MagicMock(
        add_upload=AsyncMock(return_value=MediaFile(id=uuid.uuid4())),
        discard_pending=AsyncMock(),
    )
    monkeypatch.setattr(
        "app.modules.menus.services.menu.MediaService",
        lambda session, storage: media,
    )

    with pytest.raises(RuntimeError):
        await service.set_image(menu.id, MagicMock(), MagicMock())

    media.discard_pending.assert_awaited_once()
    media.publish.assert_not_called()
    service.session.commit.assert_not_awaited()


# -- The website's tree --------------------------------------------------------


@pytest.mark.parametrize(
    "navigation",
    [
        make_navigation(status="inactive", category_type=make_taxonomy()),
        make_navigation(category_type=make_taxonomy(status="inactive")),
        make_navigation(
            category_type_id=uuid.uuid4(), category_type=make_taxonomy(id=uuid.uuid4())
        ),
    ],
    ids=["inactive-navigation", "inactive-taxonomy", "not-a-menu"],
)
async def test_the_website_sees_only_active_navigations(service, navigation) -> None:
    service.categories.get_by_slug.return_value = navigation

    with pytest.raises(NotFoundException):
        await service.public_tree("main-menu")

    service.repository.list_for_category.assert_not_awaited()


async def test_the_website_tree_leaves_hidden_branches_out(service) -> None:
    service.categories.get_by_slug.return_value = make_navigation(
        category_type=make_taxonomy()
    )
    shown = make_menu(title="Shown")
    hidden = make_menu(title="Hidden", status="inactive")
    under_hidden = make_menu(title="Under hidden", parent_id=hidden.id)
    service.repository.list_for_category.return_value = [shown, hidden, under_hidden]

    tree = await service.public_tree("main-menu")

    assert [node.title for node in tree] == ["Shown"]


def test_the_tree_nests_rows_and_promotes_orphans() -> None:
    root = make_menu(title="Root")
    child = make_menu(title="Child", parent_id=root.id)
    orphan = make_menu(title="Orphan", parent_id=uuid.uuid4())

    tree = build_tree([root, child, orphan], MenuNode)

    assert [node.id for node in tree] == [root.id, orphan.id]
    assert [node.id for node in tree[0].children] == [child.id]


def test_an_inactive_item_hides_its_whole_branch() -> None:
    top = make_menu(status="inactive")
    middle = make_menu(parent_id=top.id)
    bottom = make_menu(parent_id=middle.id)
    other = make_menu()

    assert visible_rows([bottom, middle, top, other]) == [other]


def test_tree_nodes_read_in_the_request_language(translations) -> None:
    row = make_menu(title="About", description="Who we are.")
    translations(menu_label_key(row.id), Language.BN, "আমাদের সম্পর্কে")

    with language_scope(Language.BN):
        (node,) = build_tree([row], MenuNode)
        (public,) = build_tree([row], MenuPublicNode)

    assert node.title == public.title == "আমাদের সম্পর্কে"
    assert node.description == "Who we are."
    assert node.status_label == "সক্রিয়"
    assert "status" not in public.model_dump()


# -- Keys and schemas --------------------------------------------------------


def test_label_keys_are_keyed_by_id_and_fit_the_key_column() -> None:
    menu_id = uuid.uuid4()

    assert menu_label_key(menu_id) == f"labels.menu.{menu_id.hex}.title"
    assert menu_label_key(menu_id, "description").startswith(menu_label_prefix(menu_id))
    assert len(menu_label_key(menu_id, "description")) <= TRANSLATION_KEY_MAX_LENGTH


@pytest.mark.parametrize(
    "link",
    [
        "https://example.com/a?b=c",
        "HTTP://example.com",
        "/about",
        "#contact",
        "mailto:hello@example.com",
        "tel:+8801700000000",
    ],
)
def test_safe_links_are_accepted(link: str) -> None:
    payload = MenuCreate(title="X", menu_category_id=NAVIGATION_ID, link=f" {link} ")

    assert payload.link == link


@pytest.mark.parametrize(
    "link",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "data:text/html,<p>x</p>",
        "ftp://example.com",
        "example.com",
    ],
)
def test_unsafe_links_are_refused(link: str) -> None:
    with pytest.raises(ValidationError) as caught:
        MenuUpdate(link=link)

    assert caught.value.errors()[0]["type"] == "link_not_allowed"


def test_blank_links_and_icons_read_as_none() -> None:
    payload = MenuUpdate(link="   ", icon="  ")

    assert payload.link is None
    assert payload.icon is None
    assert MenuUpdate(icon=" home ").icon == "home"


def test_a_title_cannot_be_blank() -> None:
    with pytest.raises(ValidationError) as caught:
        MenuCreate(title="   ", menu_category_id=NAVIGATION_ID)

    assert caught.value.errors()[0]["type"] == "title_blank"


def test_a_reorder_cannot_repeat_an_id() -> None:
    same = uuid.uuid4()

    with pytest.raises(ValidationError) as caught:
        MenuReorder(ids=[same, same])

    assert caught.value.errors()[0]["type"] == "ids_repeated"


def test_an_item_reads_in_the_request_language(translations) -> None:
    menu = make_menu(
        title="About",
        description="Who we are.",
        icon="info",
        link="/about",
        image_media_id=None,
        image_media=None,
        menu_category=make_navigation(),
        created_by=None,
        updated_by=None,
        created_at="2026-12-16T00:00:00Z",
        updated_at="2026-12-16T00:00:00Z",
    )
    translations(menu_label_key(menu.id, "description"), Language.BN, "আমরা কারা।")

    with language_scope(Language.BN):
        read = MenuRead.model_validate(menu)

    assert read.title == "About"
    assert read.description == "আমরা কারা।"
    assert read.status_label == "সক্রিয়"
    assert read.is_root is True
    assert read.menu_category.name == "Main menu"
