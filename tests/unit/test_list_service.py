"""Which categories are lists, and what the overview and the website see.

`ListTaxonomy` is the rule a foreign key cannot state: a list is an active
category of the List Category type. `ListService` reads across lists: the
overview with its counts, an item form, and the website's tree, where only
active lists, fields and items appear and every item reads its answers by
field key.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.lists.constants import (
    LIST_CATEGORY_TYPE_ID,
    LIST_CATEGORY_TYPE_SLUG,
)
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.models.list_item_value import ListItemValue
from app.modules.lists.services.lists import ListService, public_item
from app.modules.lists.services.taxonomy import ListTaxonomy
from tests.unit.helpers import raises_message


def make_taxonomy(**values) -> CategoryType:
    return CategoryType(
        id=values.pop("id", LIST_CATEGORY_TYPE_ID),
        name="List Category",
        slug=LIST_CATEGORY_TYPE_SLUG,
        status=values.pop("status", "active"),
        **values,
    )


TAXONOMY = make_taxonomy()


def make_list(**values) -> Category:
    category_type = values.pop("category_type", TAXONOMY)
    return Category(
        id=values.pop("id", uuid.uuid4()),
        name=values.pop("name", "FAQ"),
        slug=values.pop("slug", "faq"),
        description=values.pop("description", None),
        category_type_id=category_type.id,
        category_type=category_type,
        parent_category_id=values.pop("parent_category_id", None),
        sort_order=values.pop("sort_order", 0),
        status=values.pop("status", "active"),
        is_featured=False,
        custom_fields=[],
        **values,
    )


def make_field(category: Category, **values) -> ListField:
    return ListField(
        id=values.pop("id", uuid.uuid4()),
        list_category_id=category.id,
        field_name=values.pop("field_name", "Answer"),
        field_key=values.pop("field_key", "answer"),
        field_type=values.pop("field_type", "text"),
        field_requiredness=False,
        options=values.pop("options", None),
        status=values.pop("status", "active"),
        sort_order=values.pop("sort_order", 0),
    )


def make_item(category: Category, *answers: tuple[ListField, str], **values):
    return ListItem(
        id=uuid.uuid4(),
        title=values.pop("title", "How do I pay?"),
        slug=values.pop("slug", "how-do-i-pay"),
        description=None,
        link=None,
        video_link=None,
        image_media_id=None,
        list_category_id=category.id,
        sort_order=values.pop("sort_order", 0),
        status="active",
        values=[
            ListItemValue(list_field_id=field.id, field=field, value=value)
            for field, value in answers
        ],
    )


# -- The taxonomy -----------------------------------------------------------


@pytest.fixture
def taxonomy() -> ListTaxonomy:
    taxonomy = ListTaxonomy(AsyncMock())
    taxonomy.types = AsyncMock()
    taxonomy.categories = AsyncMock()
    taxonomy.types.get.return_value = TAXONOMY
    return taxonomy


async def test_the_type_is_found_by_slug_when_its_id_differs(taxonomy) -> None:
    elsewhere = make_taxonomy(id=uuid.uuid4())
    taxonomy.types.get.return_value = None
    taxonomy.types.get_by_slug.return_value = elsewhere

    assert await taxonomy.require() is elsewhere
    taxonomy.types.get_by_slug.assert_awaited_once_with(LIST_CATEGORY_TYPE_SLUG)


async def test_a_missing_type_is_named(taxonomy) -> None:
    taxonomy.types.get.return_value = None
    taxonomy.types.get_by_slug.return_value = None

    with raises_message(ConflictException, "lists.taxonomy_missing"):
        await taxonomy.require()


async def test_an_unknown_category_is_no_list(taxonomy) -> None:
    taxonomy.categories.get.return_value = None

    with raises_message(BadRequestException, "lists.unknown_list"):
        await taxonomy.resolve(uuid.uuid4())


async def test_a_category_of_another_type_is_no_list(taxonomy) -> None:
    taxonomy.categories.get.return_value = make_list(
        category_type=make_taxonomy(id=uuid.uuid4())
    )

    with raises_message(BadRequestException, "lists.not_a_list"):
        await taxonomy.resolve(uuid.uuid4())


async def test_an_inactive_list_takes_nothing_new(taxonomy) -> None:
    retired = make_list(status="inactive")
    taxonomy.categories.get.return_value = retired

    with raises_message(BadRequestException, "lists.list_inactive"):
        await taxonomy.resolve(retired.id)

    assert await taxonomy.resolve(retired.id, active=False) is retired


async def test_nothing_comes_back_to_a_deleted_list(taxonomy) -> None:
    taxonomy.categories.get.return_value = make_list(deleted_at=datetime.now(UTC))

    with raises_message(ConflictException, "lists.restore_list_first"):
        await taxonomy.ensure_restorable(uuid.uuid4())


async def test_is_list_compares_the_type(taxonomy) -> None:
    assert await taxonomy.is_list(make_list())
    assert not await taxonomy.is_list(
        make_list(category_type=make_taxonomy(id=uuid.uuid4()))
    )


# -- The overview and the form ----------------------------------------------


@pytest.fixture
def service() -> ListService:
    service = ListService(AsyncMock())
    service.taxonomy = AsyncMock()
    service.categories = AsyncMock()
    service.fields = AsyncMock()
    service.items = AsyncMock()
    service.taxonomy.is_list.return_value = True
    return service


async def test_the_overview_counts_what_each_list_holds(service) -> None:
    faq, team = make_list(), make_list(slug="team")
    service.taxonomy.lists.return_value = [faq, team]
    service.fields.counts_by_category.return_value = {faq.id: 2}
    service.items.counts_by_category.return_value = {faq.id: 5, team.id: 1}

    assert await service.lists() == [(faq, 2, 5), (team, 0, 1)]


async def test_no_lists_means_no_counting(service) -> None:
    service.taxonomy.lists.return_value = []

    assert await service.lists(active_only=True) == []
    service.fields.counts_by_category.assert_not_awaited()


async def test_a_form_holds_the_active_fields(service) -> None:
    faq = make_list(status="inactive")
    service.taxonomy.resolve.return_value = faq

    await service.form(faq.id)

    service.taxonomy.resolve.assert_awaited_once_with(faq.id, active=False)
    service.fields.list_for_category.assert_awaited_once_with(faq.id, active_only=True)


# -- The website's tree -----------------------------------------------------


@pytest.mark.parametrize(
    "root",
    [
        None,
        make_list(status="inactive"),
        make_list(category_type=make_taxonomy(status="inactive")),
    ],
)
async def test_only_an_active_list_has_a_tree(service, root) -> None:
    service.categories.get_by_slug.return_value = root

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.public_tree("faq")


async def test_a_category_that_is_no_list_has_no_tree(service) -> None:
    service.categories.get_by_slug.return_value = make_list()
    service.taxonomy.is_list.return_value = False

    with pytest.raises(NotFoundException):
        await service.public_tree("faq")


async def test_the_tree_nests_sublists_with_their_fields_and_items(
    service,
) -> None:
    faq = make_list()
    billing = make_list(slug="billing", parent_category_id=faq.id)
    unrelated = make_list(slug="team")
    answer = make_field(billing)
    paid = make_item(billing, (answer, "By card."))
    service.categories.get_by_slug.return_value = faq
    service.categories.list_for_type.return_value = [faq, billing, unrelated]
    service.fields.list_for_categories.return_value = [answer]
    service.items.list_public.return_value = [paid]

    tree = await service.public_tree("faq", search="pay")

    assert tree.slug == "faq"
    assert (tree.fields, tree.items) == ([], [])
    assert [child.slug for child in tree.children] == ["billing"]
    branch = tree.children[0]
    assert [field.field_key for field in branch.fields] == ["answer"]
    assert [item.values for item in branch.items] == [{"answer": "By card."}]
    subtree = service.fields.list_for_categories.await_args.args[0]
    assert subtree == {faq.id, billing.id}
    service.items.list_public.assert_awaited_once_with(subtree, search="pay")


def test_an_item_reads_every_active_field_by_key_and_typed() -> None:
    faq = make_list()
    age = make_field(faq, field_key="age", field_type="number")
    shown = make_field(faq, field_key="shown", field_type="boolean")
    note = make_field(faq, field_key="note")
    retired = make_field(faq, field_key="old", status="inactive")
    item = make_item(faq, (age, "42"), (shown, "true"), (retired, "hidden"))

    node = public_item(item, [age, shown, note])

    assert node.values == {"age": 42, "shown": True, "note": None}
