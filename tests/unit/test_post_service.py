"""The rules of posts, with the repositories faked.

A post is written as a draft under an active post category, goes live only
through `publish` (bwin's workflow), keeps one featured video at a time, and
follows the category conventions for slugs, labels and the picture.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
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
from app.modules.posts.constants import (
    POST_CATEGORY_TYPE_ID,
    PostOrder,
    PostStatus,
    post_label_key,
    post_label_prefix,
)
from app.modules.posts.models.post import Post
from app.modules.posts.schemas.post import PostCreate, PostUpdate
from app.modules.posts.services.post import IMAGE_TYPES, VIDEO_TYPES, PostService
from app.shared.custom_fields import CustomFieldInput
from app.shared.seo import SEOInput
from tests.unit.factories import make_media, make_user
from tests.unit.helpers import raises_message

CATEGORY_ID = uuid.uuid4()
OTHER_CATEGORY_ID = uuid.uuid4()
VIDEO_LINK = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@contextmanager
def language_scope(language: Language) -> Iterator[None]:
    token = set_current_language(language)
    try:
        yield
    finally:
        reset_language(token)


def make_category(**values) -> Category:
    return Category(
        id=values.pop("id", CATEGORY_ID),
        name=values.pop("name", "News"),
        slug=values.pop("slug", "news"),
        category_type_id=POST_CATEGORY_TYPE_ID,
        parent_category_id=None,
        sort_order=0,
        status=values.pop("status", "active"),
        is_featured=False,
        **values,
    )


def make_post(**values) -> Post:
    category = values.pop("post_category", make_category())
    return Post(
        id=values.pop("id", uuid.uuid4()),
        title=values.pop("title", "Hello world"),
        slug=values.pop("slug", "hello-world"),
        excerpt=values.pop("excerpt", None),
        content=values.pop("content", "<p>Hi</p>"),
        post_category_id=category.id,
        post_category=category,
        sort_order=values.pop("sort_order", 0),
        status=values.pop("status", PostStatus.DRAFT.value),
        published_at=values.pop("published_at", None),
        is_featured=False,
        allow_comments=True,
        reading_minutes=1,
        meta_robots="index, follow",
        image_media_id=values.pop("image_media_id", None),
        image_media=values.pop("image_media", None),
        featured_video_url=values.pop("featured_video_url", None),
        featured_video_media_id=values.pop("featured_video_media_id", None),
        featured_video_media=values.pop("featured_video_media", None),
        og_image_media_id=values.pop("og_image_media_id", None),
        og_image_media=values.pop("og_image_media", None),
        custom_fields=values.pop("custom_fields", []),
        **values,
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def service() -> PostService:
    service = PostService(AsyncMock())
    service.repository = AsyncMock()
    service.comments = AsyncMock()
    service.reactions = AsyncMock()
    service.users = AsyncMock()
    service.taxonomy = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), move_prefix=AsyncMock())
    service.picker = AsyncMock()
    service.taxonomy.resolve.return_value = make_category()
    service.taxonomy.visible_category_ids.return_value = {CATEGORY_ID}
    service.repository.slug_exists.return_value = False
    service.repository.next_sort_order.return_value = 3
    service.repository.create.side_effect = lambda **values: Post(
        id=uuid.uuid4(), **values
    )
    service.repository.update.side_effect = _apply
    service.repository.restore.side_effect = lambda post: post
    service.repository.reload.side_effect = lambda post: post
    service.reactions.counts.return_value = {}
    service.comments.count_shown.return_value = {}
    return service


def recorded(service: PostService) -> str:
    """The message key of the activity entry the service wrote."""
    return service.activity.record.await_args.kwargs["description"].key


# -- Reads --------------------------------------------------------------------


async def test_an_unknown_slug_is_not_found(service) -> None:
    service.repository.get_by_slug.return_value = None

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.get_by_slug("nowhere")


async def test_a_categorys_posts_read_in_their_order(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_posts(
        MagicMock(),
        post_category_id=CATEGORY_ID,
        status=PostStatus.DRAFT,
        author_id=uuid.uuid4(),
        is_featured=True,
        sort_order=SortOrder.DESC,
    )

    call = service.repository.paginate.await_args
    assert (call.kwargs["sort_by"], call.kwargs["sort_order"]) == (
        "sort_order",
        SortOrder.ASC,
    )
    assert len(call.kwargs["filters"]) == 4


async def test_counts_are_attached_to_each_post(service) -> None:
    first, second = make_post(), make_post()
    service.reactions.counts.return_value = {first.id: {"like": 2}}
    service.comments.count_shown.return_value = {second.id: 4}

    await service.attach_engagement([first, second])

    assert (first.reaction_counts, first.comment_count) == ({"like": 2}, 0)
    assert (second.reaction_counts, second.comment_count) == ({}, 4)


# -- Writing ------------------------------------------------------------------


async def test_a_new_post_is_a_draft_that_goes_last(service) -> None:
    actor = make_user()

    created = await service.create(
        PostCreate(
            title="Hello world",
            excerpt="Short",
            content="<p>" + "word " * 250 + "</p>",
            post_category_id=CATEGORY_ID,
            seo=SEOInput(meta_title="Hello", canonical_url="/hello"),
            custom_fields=[CustomFieldInput(field_name="Source", value="Blog")],
        ),
        actor=actor,
    )

    assert (created.status, created.sort_order) == (PostStatus.DRAFT.value, 3)
    assert (created.author_id, created.created_by) == (actor.id, actor.id)
    assert created.reading_minutes == 2
    assert (created.meta_title, created.canonical_url) == ("Hello", "/hello")
    assert created.meta_robots == "index, follow"
    assert [field.field_key for field in created.custom_fields] == ["source"]
    service.labels.write.assert_awaited_once_with(
        Language.EN,
        {
            post_label_key("hello-world", "title"): "Hello world",
            post_label_key("hello-world", "excerpt"): "Short",
            post_label_key("hello-world", "content"): created.content,
            post_label_key("hello-world", "meta_title"): "Hello",
        },
    )
    new_values = service.activity.record.await_args.kwargs["new_values"]
    assert new_values["custom_fields"] == ["source"]
    service.session.commit.assert_awaited_once()


async def test_each_file_is_picked_as_its_kind(service) -> None:
    image, clip, preview = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    await service.create(
        PostCreate(
            title="Pictured",
            content="Words",
            post_category_id=CATEGORY_ID,
            image_media_id=image,
            featured_video_media_id=clip,
            seo=SEOInput(og_image_media_id=preview),
        )
    )

    picks = [
        (call.args[0], call.kwargs["accept"])
        for call in service.picker.pick_one.await_args_list
    ]
    assert picks == [(image, IMAGE_TYPES), (clip, VIDEO_TYPES), (preview, IMAGE_TYPES)]


async def test_an_unknown_author_is_refused(service) -> None:
    service.users.get.return_value = None

    with raises_message(BadRequestException, "posts.unknown_author"):
        await service.create(
            PostCreate(
                title="X",
                content="Words",
                post_category_id=CATEGORY_ID,
                author_id=uuid.uuid4(),
            )
        )


async def test_a_chosen_slug_is_kept(service) -> None:
    created = await service.create(
        PostCreate(
            title="X", content="Words", post_category_id=CATEGORY_ID, slug="My Slug"
        )
    )

    assert created.slug == "my-slug"


async def test_an_explicit_null_leaves_required_fields_alone(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    result = await service.update(
        post.id, PostUpdate(title=None, content=None, allow_comments=None)
    )

    assert result is post
    service.repository.update.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_youtube_link_takes_the_library_video_away(service) -> None:
    post = make_post(featured_video_media_id=uuid.uuid4())
    service.repository.get_or_raise.return_value = post

    await service.update(post.id, PostUpdate(featured_video_url=VIDEO_LINK))

    assert (post.featured_video_url, post.featured_video_media_id) == (VIDEO_LINK, None)
    service.picker.pick_one.assert_not_awaited()


async def test_a_library_video_takes_the_link_away(service) -> None:
    post = make_post(featured_video_url=VIDEO_LINK)
    service.repository.get_or_raise.return_value = post
    clip = uuid.uuid4()

    await service.update(post.id, PostUpdate(featured_video_media_id=clip))

    assert (post.featured_video_url, post.featured_video_media_id) == (None, clip)
    service.picker.pick_one.assert_awaited_once_with(
        clip, actor=None, accept=VIDEO_TYPES
    )


async def test_a_moved_post_goes_last_in_its_new_category(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post
    service.taxonomy.resolve.return_value = make_category(id=OTHER_CATEGORY_ID)

    await service.update(post.id, PostUpdate(post_category_id=OTHER_CATEGORY_ID))

    service.taxonomy.resolve.assert_awaited_once_with(OTHER_CATEGORY_ID)
    assert (post.post_category_id, post.sort_order) == (OTHER_CATEGORY_ID, 3)


async def test_another_languages_text_goes_to_the_labels_only(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    with language_scope(Language.BN):
        await service.update(
            post.id,
            PostUpdate(
                title="হ্যালো",
                content="<p>বাংলা</p>",
                seo=SEOInput(meta_description="বিবরণ"),
            ),
        )

    assert (post.title, post.content, post.meta_description) == (
        "Hello world",
        "<p>Hi</p>",
        None,
    )
    assert post.reading_minutes == 1
    service.labels.write.assert_awaited_once_with(
        Language.BN,
        {
            post_label_key("hello-world", "title"): "হ্যালো",
            post_label_key("hello-world", "content"): "<p>বাংলা</p>",
            post_label_key("hello-world", "meta_description"): "বিবরণ",
        },
    )
    assert service.activity.record.await_args.kwargs["new_values"]["title"] == "হ্যালো"


async def test_the_default_languages_content_sets_the_reading_time(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    await service.update(post.id, PostUpdate(content="<p>" + "word " * 401 + "</p>"))

    assert post.reading_minutes == 3


async def test_a_new_slug_moves_the_labels(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    await service.update(post.id, PostUpdate(slug="Fresh Start"))

    assert post.slug == "fresh-start"
    service.labels.move_prefix.assert_awaited_once_with(
        post_label_prefix("hello-world"), post_label_prefix("fresh-start")
    )


async def test_its_own_slug_sent_back_changes_nothing(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    await service.update(post.id, PostUpdate(slug="hello-world", is_featured=True))

    service.labels.move_prefix.assert_not_awaited()
    assert post.is_featured is True


async def test_robots_left_blank_go_back_to_the_default(service) -> None:
    post = make_post()
    post.meta_robots = "noindex"
    service.repository.get_or_raise.return_value = post

    await service.update(post.id, PostUpdate(seo=SEOInput(meta_robots=" ")))

    assert post.meta_robots == "index, follow"


# -- Publishing ---------------------------------------------------------------


async def test_a_draft_goes_live_now(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    published = await service.publish(post.id)

    assert published.status == PostStatus.PUBLISHED.value
    assert published.published_at is not None
    assert published.is_live
    assert service.activity.record.await_args.args[0] is ActivityAction.PUBLISH
    assert recorded(service) == "activity.posts.published"


async def test_a_future_date_schedules_the_post(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post
    later = datetime.now(UTC) + timedelta(days=2)

    published = await service.publish(post.id, later)

    assert published.is_scheduled
    assert recorded(service) == "activity.posts.scheduled"


async def test_a_naive_date_is_taken_as_utc(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    published = await service.publish(post.id, datetime(2026, 1, 2, 3, 4, 5))

    assert published.published_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


async def test_published_again_it_keeps_its_first_date(service) -> None:
    first = datetime(2026, 5, 1, tzinfo=UTC)
    post = make_post(status=PostStatus.ARCHIVED.value, published_at=first)
    service.repository.get_or_raise.return_value = post

    published = await service.publish(post.id)

    assert published.published_at == first


async def test_a_published_post_needs_a_new_date(service) -> None:
    post = make_post(status=PostStatus.PUBLISHED.value, published_at=datetime.now(UTC))
    service.repository.get_or_raise.return_value = post

    with raises_message(ConflictException, "posts.already_published"):
        await service.publish(post.id)


async def test_a_post_goes_live_only_under_an_active_category(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post
    service.taxonomy.resolve.side_effect = BadRequestException(
        MagicMock(key="posts.category_inactive")
    )

    with pytest.raises(BadRequestException):
        await service.publish(post.id)

    service.repository.update.assert_not_awaited()


async def test_unpublishing_keeps_the_date(service) -> None:
    moment = datetime.now(UTC)
    post = make_post(status=PostStatus.PUBLISHED.value, published_at=moment)
    service.repository.get_or_raise.return_value = post

    draft = await service.unpublish(post.id)

    assert (draft.status, draft.published_at) == (PostStatus.DRAFT.value, moment)
    assert service.activity.record.await_args.args[0] is ActivityAction.UNPUBLISH


async def test_only_a_published_post_is_unpublished(service) -> None:
    service.repository.get_or_raise.return_value = make_post()

    with raises_message(ConflictException, "posts.not_published"):
        await service.unpublish(uuid.uuid4())


async def test_a_post_is_archived_once(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    archived = await service.archive(post.id)
    assert archived.status == PostStatus.ARCHIVED.value
    assert service.activity.record.await_args.args[0] is ActivityAction.ARCHIVE

    with raises_message(ConflictException, "posts.already_archived"):
        await service.archive(post.id)


# -- Order, pictures, fields --------------------------------------------------


async def test_a_reorder_names_every_sibling(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post
    service.repository.siblings_of.return_value = [post, make_post()]

    with raises_message(BadRequestException, "posts.reorder_mismatch"):
        await service.reorder(post.id, [post.id])


async def test_a_reorder_moves_only_what_changed(service) -> None:
    first, second = make_post(sort_order=0), make_post(sort_order=1)
    service.repository.get_or_raise.return_value = first
    service.repository.siblings_of.return_value = [first, second]

    unchanged = await service.reorder(first.id, [first.id, second.id])
    assert unchanged == [first, second]
    service.session.commit.assert_not_awaited()

    reordered = await service.reorder(first.id, [second.id, first.id])
    assert [post.sort_order for post in reordered] == [0, 1]
    assert reordered == [second, first]
    service.session.commit.assert_awaited_once()


async def test_choosing_the_same_picture_changes_nothing(service) -> None:
    image = uuid.uuid4()
    post = make_post(image_media_id=image)
    service.repository.get_or_raise.return_value = post

    await service.choose_image(post.id, image)

    service.picker.pick_one.assert_not_awaited()
    service.repository.update.assert_not_awaited()


async def test_clearing_no_picture_changes_nothing(service) -> None:
    service.repository.get_or_raise.return_value = make_post()

    await service.clear_image(uuid.uuid4())

    service.repository.update.assert_not_awaited()


async def test_custom_fields_are_replaced_as_a_set(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    fields = await service.replace_custom_fields(
        post.id,
        [
            CustomFieldInput(field_name="Votes", field_type="number", value="3"),
            CustomFieldInput(field_name="Source", value="Blog"),
        ],
    )

    assert [(field.field_key, field.sort_order) for field in fields] == [
        ("votes", 0),
        ("source", 1),
    ]
    assert recorded(service) == "activity.posts.fields_updated"


# -- Deleting and restoring ---------------------------------------------------


async def test_a_restored_post_lets_go_of_trashed_files(service) -> None:
    trashed = make_media(deleted_at=datetime.now(UTC))
    kept = make_media()
    post = make_post(
        image_media_id=trashed.id,
        image_media=trashed,
        og_image_media_id=kept.id,
        og_image_media=kept,
        deleted_at=datetime.now(UTC),
    )
    service.repository.get_or_raise.return_value = post

    await service.restore(post.id)

    service.taxonomy.ensure_restorable.assert_awaited_once_with(CATEGORY_ID)
    assert (post.image_media_id, post.og_image_media_id) == (None, kept.id)
    assert recorded(service) == "activity.posts.restored"


async def test_a_deleted_post_keeps_everything(service) -> None:
    post = make_post()
    service.repository.get_or_raise.return_value = post

    await service.delete(post.id)

    service.repository.soft_delete.assert_awaited_once_with(post)
    assert recorded(service) == "activity.posts.deleted"


# -- The website --------------------------------------------------------------


async def test_the_website_sees_active_categories_only(service) -> None:
    service.repository.list_public.return_value = ([], 0)

    await service.list_public(MagicMock(), order=PostOrder.MANUAL)

    call = service.repository.list_public.await_args
    assert call.kwargs["category_ids"] == {CATEGORY_ID}
    assert call.kwargs["order"] is PostOrder.MANUAL


async def test_a_category_page_includes_its_subcategories(service) -> None:
    child, hidden = uuid.uuid4(), uuid.uuid4()
    service.taxonomy.public_category.return_value = make_category()
    service.taxonomy.categories = AsyncMock()
    service.taxonomy.categories.descendant_levels.return_value = [{child, hidden}]
    service.taxonomy.visible_category_ids.return_value = {
        CATEGORY_ID,
        child,
        OTHER_CATEGORY_ID,
    }
    service.repository.list_public.return_value = ([], 0)

    await service.list_public(MagicMock(), category_slug="news")

    call = service.repository.list_public.await_args
    assert call.kwargs["category_ids"] == {CATEGORY_ID, child}


async def test_an_unknown_category_page_is_not_found(service) -> None:
    service.taxonomy.public_category.return_value = None

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.list_public(MagicMock(), category_slug="nowhere")


async def test_a_post_of_a_hidden_category_is_not_found(service) -> None:
    service.repository.get_live_by_slug.return_value = make_post(
        post_category=make_category(id=OTHER_CATEGORY_ID)
    )

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.get_public("hello-world")


async def test_only_a_live_post_takes_comments_and_reactions(service) -> None:
    service.repository.get_live.return_value = None

    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.live_post(uuid.uuid4())

    visible = make_post()
    service.repository.get_live.return_value = visible
    assert await service.live_post(visible.id) is visible
