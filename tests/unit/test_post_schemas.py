"""What a post, comment or reaction payload may hold, and how a post reads."""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.posts.constants import post_label_key
from app.modules.posts.models.post_custom_field import PostCustomField
from app.modules.posts.schemas.comment import CommentCreate, CommentEdit
from app.modules.posts.schemas.post import (
    PostCreate,
    PostPublicRead,
    PostRead,
    PostReorder,
    PostUpdate,
    featured_video,
    reaction_totals,
)
from app.modules.posts.schemas.reaction import ReactionSummary
from tests.unit.factories import make_media, make_user
from tests.unit.test_post_service import CATEGORY_ID, make_post

VIDEO_ID = "dQw4w9WgXcQ"
BASE = {"title": "Hello", "content": "<p>Words</p>", "post_category_id": CATEGORY_ID}


def error_type(caught: pytest.ExceptionInfo[ValidationError]) -> str:
    return caught.value.errors()[0]["type"]


def test_a_payload_is_tidied() -> None:
    payload = PostCreate(
        **{
            **BASE,
            "title": "  Hello   there ",
            "excerpt": "   ",
            "featured_video_url": f"https://youtu.be/{VIDEO_ID}",
        }
    )

    assert payload.title == "Hello there"
    assert payload.excerpt is None
    assert payload.featured_video_url == f"https://www.youtube.com/watch?v={VIDEO_ID}"


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"title": "   "}, "title_blank"),
        ({"content": "<p> &nbsp; </p>"}, "content_blank"),
        ({"featured_video_url": "https://vimeo.com/1"}, "youtube_link_invalid"),
        (
            {
                "featured_video_url": f"https://youtu.be/{VIDEO_ID}",
                "featured_video_media_id": str(uuid.uuid4()),
            },
            "featured_video_twice",
        ),
    ],
)
def test_a_new_post_is_checked(changes: dict, expected: str) -> None:
    with pytest.raises(ValidationError) as caught:
        PostCreate(**{**BASE, **changes})

    assert error_type(caught) == expected


def test_a_picture_alone_is_content() -> None:
    payload = PostCreate(**{**BASE, "content": '<img src="/media/a.png">'})

    assert payload.content.startswith("<img")


def test_an_update_is_checked_the_same_way() -> None:
    assert PostUpdate(featured_video_url="  ").featured_video_url is None
    assert PostUpdate(title=None).title is None
    with pytest.raises(ValidationError) as caught:
        PostUpdate(
            featured_video_url=f"https://youtu.be/{VIDEO_ID}",
            featured_video_media_id=uuid.uuid4(),
        )
    assert error_type(caught) == "featured_video_twice"
    with pytest.raises(ValidationError) as caught:
        PostUpdate(content="<br>")
    assert error_type(caught) == "content_blank"


def test_a_reorder_lists_each_id_once() -> None:
    same = uuid.uuid4()

    with pytest.raises(ValidationError) as caught:
        PostReorder(ids=[same, same])

    assert error_type(caught) == "ids_repeated"


def test_a_comment_is_trimmed_and_never_blank() -> None:
    assert CommentCreate(post_id=uuid.uuid4(), body="  Hi  ").body == "Hi"
    with pytest.raises(ValidationError) as caught:
        CommentEdit(body="   ")
    assert error_type(caught) == "comment_blank"


def test_every_reaction_type_is_counted() -> None:
    totals = reaction_totals({"like": 2})

    assert totals == {"like": 2, "love": 0, "haha": 0, "wow": 0, "sad": 0, "angry": 0}
    assert sum(reaction_totals(None).values()) == 0


def test_a_summary_names_the_reaction() -> None:
    summary = ReactionSummary(
        post_id=uuid.uuid4(), reaction="like", reactions={}, reaction_total=0
    )
    empty = ReactionSummary(
        post_id=uuid.uuid4(), reaction=None, reactions={}, reaction_total=0
    )

    assert summary.reaction_label == "Like"
    assert empty.reaction_label is None


# -- How a post reads ---------------------------------------------------------


def test_a_featured_video_comes_from_its_source() -> None:
    clip = make_media(
        media_type="video", mime_type="video/mp4", created_at=datetime.now(UTC)
    )

    youtube = featured_video(
        make_post(featured_video_url=f"https://www.youtube.com/watch?v={VIDEO_ID}")
    )
    library = featured_video(make_post(featured_video_media=clip))

    assert youtube is not None and youtube.source == "youtube"
    assert youtube.youtube_id == VIDEO_ID
    assert library is not None and library.source == "library"
    assert (library.url, library.embed_url) == (clip.url, None)
    assert featured_video(make_post()) is None


def test_a_post_reads_in_the_readers_language(translations) -> None:
    post = make_post(
        excerpt=None,
        content="<p>" + "Plain words. " * 30 + "</p>",
        published_at=datetime.now(UTC),
        author=make_user(),
        custom_fields=[
            PostCustomField(
                id=uuid.uuid4(),
                field_name="Votes",
                field_key="votes",
                field_type="number",
                field_requiredness=False,
                value="3",
                sort_order=0,
            )
        ],
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    translations(post_label_key(post.slug), Language.BN, "হ্যালো বিশ্ব")
    post.reaction_counts = {"love": 1}

    token = set_current_language(Language.BN)
    try:
        admin = PostRead.model_validate(post)
        website = PostPublicRead.model_validate(post)
    finally:
        reset_language(token)

    assert (admin.title, admin.status_label) == ("হ্যালো বিশ্ব", "খসড়া")
    assert admin.seo.meta_title is None
    assert admin.seo_resolved.meta_title == "হ্যালো বিশ্ব"
    # No excerpt: the description comes from the content, shortened.
    assert admin.seo_resolved.meta_description.startswith("Plain words.")
    assert len(admin.seo_resolved.meta_description) <= 160
    assert (admin.reactions["love"], admin.reaction_total, admin.comment_count) == (
        1,
        1,
        0,
    )
    assert [field.field_key for field in admin.custom_fields] == ["votes"]
    assert website.seo.meta_title == "হ্যালো বিশ্ব"
    assert website.custom_fields == {"votes": 3}
    assert website.post_category.name == "News"
