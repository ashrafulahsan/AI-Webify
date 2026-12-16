"""The galleries module's rules, with the repository and picker faked.

Which files are checked against the caller's reach, how the order is kept,
what a restore lets go of, and which file a gallery shows as its cover.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError

from app.core.exceptions import BadRequestException, NotFoundException
from app.core.i18n import Message
from app.modules.galleries.constants import (
    GALLERY_SLUG_MAX_LENGTH,
    MAX_GALLERY_ITEMS,
    gallery_label_key,
)
from app.modules.galleries.models.gallery import Gallery
from app.modules.galleries.models.gallery_item import GalleryItem
from app.modules.galleries.schemas.gallery import (
    GalleryCreate,
    GalleryItemsAdd,
    GalleryUpdate,
)
from app.modules.galleries.services.gallery import COVER_TYPES, GalleryService
from app.modules.media.constants import MediaType
from app.modules.translations.constants import TRANSLATION_KEY_MAX_LENGTH
from tests.unit.factories import make_media
from tests.unit.helpers import raises_message


def make_gallery(*files, **values) -> Gallery:
    gallery = Gallery(
        id=values.pop("id", uuid.uuid4()),
        name=values.pop("name", "Summer"),
        slug=values.pop("slug", "summer"),
        status=values.pop("status", "active"),
        **values,
    )
    gallery.items = [
        GalleryItem(media_id=file.id, media=file, sort_order=position)
        for position, file in enumerate(files)
    ]
    return gallery


def ids_of(gallery: Gallery) -> list[uuid.UUID]:
    return [item.media_id or item.media.id for item in gallery.items]


@pytest.fixture
def service() -> GalleryService:
    service = GalleryService(AsyncMock())
    service.repository = AsyncMock()
    service.picker = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), move_prefix=AsyncMock())
    service.repository.update.side_effect = lambda row, **values: row
    return service


# -- Creating ---------------------------------------------------------------


async def test_a_new_gallerys_files_and_cover_are_picked(service) -> None:
    files, cover = [uuid.uuid4(), uuid.uuid4()], uuid.uuid4()
    actor = MagicMock()
    service.picker.pick_one.side_effect = BadRequestException(
        Message("media.wrong_type", file="x", type="document", expected=["image"])
    )

    with raises_message(BadRequestException, "media.wrong_type"):
        await service.create(
            GalleryCreate(name="Summer", media_ids=files, cover_media_id=cover),
            actor=actor,
        )

    service.picker.pick.assert_awaited_once_with(files, actor=actor)
    service.picker.pick_one.assert_awaited_once_with(
        cover, actor=actor, accept=COVER_TYPES
    )
    service.repository.create.assert_not_awaited()


def test_a_gallery_cannot_list_a_file_twice() -> None:
    same = uuid.uuid4()

    with pytest.raises(ValidationError) as caught:
        GalleryCreate(name="Summer", media_ids=[same, same])

    assert caught.value.errors()[0]["type"] == "ids_repeated"


def test_a_gallery_needs_a_name() -> None:
    with pytest.raises(ValidationError) as caught:
        GalleryCreate(name="   ")

    assert caught.value.errors()[0]["type"] == "name_blank"


def test_adding_takes_at_least_one_file() -> None:
    with pytest.raises(ValidationError):
        GalleryItemsAdd(media_ids=[])


def test_label_keys_fit_the_key_column() -> None:
    assert gallery_label_key("summer-2026") == "labels.gallery.summer_2026.name"
    longest = gallery_label_key("a" * GALLERY_SLUG_MAX_LENGTH, "description")

    assert len(longest) <= TRANSLATION_KEY_MAX_LENGTH


# -- Changing the files -----------------------------------------------------


async def test_adding_files_already_there_changes_nothing(service) -> None:
    first = make_media()
    gallery = make_gallery(first)
    service.repository.get_or_raise.return_value = gallery

    assert await service.add_items(gallery.id, [first.id]) is gallery

    service.picker.pick.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_added_files_go_at_the_end(service) -> None:
    first, second, third = make_media(), make_media(), make_media()
    gallery = make_gallery(first)
    service.repository.get_or_raise.return_value = gallery
    service.picker.pick.return_value = [second, third]

    await service.add_items(gallery.id, [first.id, second.id, third.id])

    service.picker.pick.assert_awaited_once_with([second.id, third.id], actor=None)
    assert ids_of(gallery) == [first.id, second.id, third.id]
    assert [item.sort_order for item in gallery.items] == [0, 1, 2]
    service.session.commit.assert_awaited_once()


async def test_a_gallery_holds_a_limited_number_of_files(service) -> None:
    gallery = make_gallery(*[make_media() for _ in range(MAX_GALLERY_ITEMS)])
    service.repository.get_or_raise.return_value = gallery

    with raises_message(BadRequestException, "galleries.too_many"):
        await service.add_items(gallery.id, [uuid.uuid4()])

    service.picker.pick.assert_not_awaited()


async def test_resending_the_same_order_writes_nothing(service) -> None:
    first, second = make_media(), make_media()
    gallery = make_gallery(first, second)
    service.repository.get_or_raise.return_value = gallery

    await service.replace_items(gallery.id, [first.id, second.id])

    service.picker.pick.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_replacing_picks_only_the_new_files(service) -> None:
    """Files already in the gallery stay, whoever uploaded them."""
    kept, dropped, new = make_media(), make_media(), make_media()
    gallery = make_gallery(kept, dropped)
    kept_item = gallery.items[0]
    service.repository.get_or_raise.return_value = gallery
    service.picker.pick.return_value = [new]

    await service.replace_items(gallery.id, [new.id, kept.id])

    service.picker.pick.assert_awaited_once_with([new.id], actor=None)
    assert ids_of(gallery) == [new.id, kept.id]
    assert gallery.items[1] is kept_item
    assert [item.sort_order for item in gallery.items] == [0, 1]


async def test_removing_a_file_not_in_the_gallery_is_not_found(service) -> None:
    service.repository.get_or_raise.return_value = make_gallery(make_media())

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.remove_item(uuid.uuid4(), uuid.uuid4())


async def test_the_files_after_a_removed_one_move_up(service) -> None:
    first, second, third = make_media(), make_media(), make_media()
    gallery = make_gallery(first, second, third)
    service.repository.get_or_raise.return_value = gallery

    await service.remove_item(gallery.id, second.id)

    assert ids_of(gallery) == [first.id, third.id]
    assert [item.sort_order for item in gallery.items] == [0, 1]


# -- Updating and restoring -------------------------------------------------


async def test_an_unchanged_cover_is_not_picked_again(service) -> None:
    cover = make_media()
    gallery = make_gallery(cover, cover_media_id=cover.id)
    service.repository.get_or_raise.return_value = gallery

    await service.update(gallery.id, GalleryUpdate(cover_media_id=cover.id))

    service.picker.pick_one.assert_not_awaited()


async def test_a_restored_gallery_lets_go_of_trashed_files(service) -> None:
    live = make_media()
    trashed = make_media(deleted_at="yesterday")
    gallery = make_gallery(
        trashed,
        live,
        cover_media_id=trashed.id,
        cover_media=trashed,
        deleted_at="yesterday",
    )
    service.repository.get_or_raise.return_value = gallery
    service.repository.restore.side_effect = lambda row: row

    await service.restore(gallery.id)

    assert ids_of(gallery) == [live.id]
    assert gallery.items[0].sort_order == 0
    assert gallery.cover_media_id is None
    new_values = service.activity.record.await_args.kwargs["new_values"]
    assert new_values["dropped_media_ids"] == [str(trashed.id)]


# -- What a gallery shows ---------------------------------------------------


def test_the_chosen_cover_is_shown() -> None:
    first, chosen = make_media(), make_media()
    gallery = make_gallery(first, cover_media=chosen)

    assert gallery.cover is chosen


def test_without_a_cover_the_first_image_is_shown() -> None:
    document = make_media(media_type=MediaType.DOCUMENT.value)
    trashed = make_media(deleted_at="yesterday")
    image = make_media()
    gallery = make_gallery(document, trashed, image, cover_media=None)

    assert gallery.cover is image


def test_a_trashed_cover_gives_way_to_the_first_image() -> None:
    image = make_media()
    gallery = make_gallery(image, cover_media=make_media(deleted_at="yesterday"))

    assert gallery.cover is image


def test_a_gallery_of_documents_has_no_cover() -> None:
    gallery = make_gallery(make_media(media_type=MediaType.DOCUMENT.value))

    assert gallery.cover is None


def test_the_website_counts_only_live_files() -> None:
    gallery = make_gallery(make_media(), make_media(deleted_at="yesterday"))

    assert gallery.item_count == 2
    assert gallery.live_item_count == 1
