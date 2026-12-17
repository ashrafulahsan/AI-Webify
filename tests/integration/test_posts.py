"""Posts: writing, publishing, ordering, comments, reactions and the website.

A post is filed under a category of the seeded Post Category type, so the
tests make theirs as `qa-cat-` categories; the cleanup removes the posts
filed under them - with their custom fields, comments, reactions and labels -
first.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.posts.constants import POST_CATEGORY_TYPE_ID
from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    qa_file,
    remove_test_categories,
    remove_test_media,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

POST_TYPE = str(POST_CATEGORY_TYPE_ID)
PDF = b"%PDF-1.7\n%test\n"
MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32
VIDEO_ID = "dQw4w9WgXcQ"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the posts, categories, types and files this module made."""
    yield
    await remove_test_categories(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def make_category(client: TestClient, headers: dict, **extra) -> dict:
    """A category of the Post Category type."""
    payload = {"name": f"QA Cat {tag()}", "category_type_id": POST_TYPE, **extra}
    response = client.post(f"{API}/categories", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def make_post(client: TestClient, headers: dict, category_id: str, **extra) -> dict:
    payload = {
        "title": f"QA Post {tag()}",
        "content": "<p>Some words worth reading.</p>",
        "post_category_id": category_id,
        **extra,
    }
    response = client.post(f"{API}/posts", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def publish(client: TestClient, headers: dict, post_id: str, **body) -> dict:
    response = client.post(f"{API}/posts/{post_id}/publish", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def live_post(client: TestClient, headers: dict, category_id: str, **extra) -> dict:
    post = make_post(client, headers, category_id, **extra)
    return publish(client, headers, post["id"])


def upload(client: TestClient, headers: dict, name: str, content: bytes) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), content, "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def comment(client: TestClient, headers: dict, post_id: str, **extra) -> dict:
    payload = {"post_id": post_id, "body": f"QA comment {tag()}", **extra}
    response = client.post(f"{API}/my-post-comments", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


# -- The taxonomy ---------------------------------------------------------------


def test_the_post_taxonomy_is_seeded(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(
        f"{API}/category-types/{POST_TYPE}",
        params={"lang": "bn"},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 200
    taxonomy = response.json()["data"]
    assert taxonomy["slug"] == "post-category"
    assert taxonomy["name"] == "পোস্ট ক্যাটাগরি"


def test_the_form_offers_active_post_categories(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    retired = make_category(client, admin, status="inactive")

    response = client.get(
        f"{API}/posts/categories", params={"lang": "bn"}, headers=auth_headers(EDITOR)
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "পোস্টের ক্যাটাগরিগুলো আনা হয়েছে।"
    ids = {category["id"] for category in response.json()["data"]}
    assert news["id"] in ids
    assert retired["id"] not in ids


# -- Writing --------------------------------------------------------------------


def test_a_post_is_written_as_a_draft(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)

    response = client.post(
        f"{API}/posts",
        params={"lang": "bn"},
        json={
            "title": "  Five   things we learned ",
            "excerpt": "What a year it was.",
            "content": "<p>" + "word " * 450 + "</p>",
            "post_category_id": news["id"],
            "featured_video_url": f"https://youtu.be/{VIDEO_ID}?t=42",
            "is_featured": True,
            "seo": {"meta_title": "Five things", "meta_robots": "NOINDEX, follow"},
            "custom_fields": [
                {"field_name": "Source", "value": "Our blog"},
                {"field_name": "Rating", "field_type": "number", "value": "4"},
            ],
        },
        headers=admin,
    )

    assert response.status_code == 201, response.text
    assert response.json()["message"] == "পোস্টটি খসড়া হিসেবে তৈরি হয়েছে।"
    post = response.json()["data"]
    assert post["title"] == "Five things we learned"
    assert post["slug"] == "five-things-we-learned"
    assert (post["status"], post["status_label"]) == ("draft", "খসড়া")
    assert (post["is_live"], post["published_at"]) == (False, None)
    assert post["reading_minutes"] == 3
    assert post["author"]["full_name"]
    assert post["featured_video_url"] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    video = post["featured_video"]
    assert video["source"] == "youtube"
    assert video["embed_url"] == f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}"
    assert video["thumbnail"].endswith(f"/{VIDEO_ID}/hqdefault.jpg")
    assert post["seo"]["meta_robots"] == "noindex, follow"
    resolved = post["seo_resolved"]
    assert (resolved["meta_title"], resolved["og_title"]) == ("Five things",) * 2
    assert resolved["meta_description"] == "What a year it was."
    assert resolved["is_indexable"] is False
    assert [field["field_key"] for field in post["custom_fields"]] == [
        "source",
        "rating",
    ]
    assert post["reactions"]["like"] == 0
    assert post["comment_count"] == 0

    fetched = client.get(
        f"{API}/posts/{post['id']}", params={"lang": "bn"}, headers=admin
    )
    assert fetched.json()["message"] == "পোস্ট আনা হয়েছে।"
    by_slug = client.get(f"{API}/posts/by-slug/{post['slug']}", headers=admin)
    assert by_slug.status_code == 200
    assert by_slug.json()["data"]["id"] == post["id"]
    missing = client.get(
        f"{API}/posts/by-slug/no-such-{tag()}", params={"lang": "bn"}, headers=admin
    )
    assert missing.status_code == 404


def test_posts_are_listed_and_filtered(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    first = make_post(client, admin, news["id"], title="Alpha notes")
    second = make_post(client, admin, news["id"], title="Beta notes", is_featured=True)
    publish(client, admin, second["id"])

    listed = client.get(
        f"{API}/posts",
        params={"post_category_id": news["id"], "lang": "bn"},
        headers=admin,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["message"] == "পোস্টগুলো আনা হয়েছে।"
    assert [post["id"] for post in listed.json()["data"]["items"]] == [
        first["id"],
        second["id"],
    ]
    assert "content" not in listed.json()["data"]["items"][0]

    for params, expected in (
        ({"status": "published"}, [second["id"]]),
        ({"is_featured": False}, [first["id"]]),
        ({"search": "alpha"}, [first["id"]]),
    ):
        response = client.get(
            f"{API}/posts",
            params={"post_category_id": news["id"], **params},
            headers=admin,
        )
        ids = [post["id"] for post in response.json()["data"]["items"]]
        assert ids == expected, params


def test_post_text_is_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = make_post(client, admin, news["id"], title="Hello", excerpt="In English")

    translated = client.patch(
        f"{API}/posts/{post['id']}",
        params={"lang": "bn"},
        json={
            "title": "হ্যালো",
            "excerpt": "বাংলায়",
            "content": "<p>বাংলা লেখা</p>",
            "seo": {"meta_description": "বাংলা বিবরণ"},
        },
        headers=admin,
    )
    assert translated.status_code == 200, translated.text
    assert translated.json()["message"] == "পোস্ট হালনাগাদ হয়েছে।"
    data = translated.json()["data"]
    assert (data["title"], data["excerpt"]) == ("হ্যালো", "বাংলায়")
    assert data["seo"]["meta_description"] == "বাংলা বিবরণ"
    # The reading time follows the default language's content.
    assert data["reading_minutes"] == post["reading_minutes"]

    english = client.get(f"{API}/posts/{post['id']}", headers=admin).json()["data"]
    assert (english["title"], english["excerpt"]) == ("Hello", "In English")
    assert english["content"] == post["content"]
    assert english["seo"]["meta_description"] is None

    # A new slug carries every language's wording along.
    renamed = client.patch(
        f"{API}/posts/{post['id']}", json={"slug": f"qa-hello-{tag()}"}, headers=admin
    )
    assert renamed.status_code == 200, renamed.text
    moved = client.get(
        f"{API}/posts/{post['id']}", params={"lang": "bn"}, headers=admin
    ).json()["data"]
    assert moved["title"] == "হ্যালো"


def test_an_update_changes_what_it_names(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    guides = make_category(client, admin)
    post = make_post(
        client, admin, news["id"], featured_video_url=f"https://youtu.be/{VIDEO_ID}"
    )
    clip = upload(client, admin, "clip.mp4", MP4)

    patched = client.patch(
        f"{API}/posts/{post['id']}",
        json={
            "featured_video_media_id": clip["id"],
            "post_category_id": guides["id"],
            "allow_comments": False,
            "title": None,
            "content": "<p>" + "word " * 250 + "</p>",
            "seo": {"canonical_url": "/guides/one", "meta_robots": ""},
            "custom_fields": [{"field_name": "Level", "value": "Easy"}],
        },
        headers=admin,
    )

    assert patched.status_code == 200, patched.text
    data = patched.json()["data"]
    assert data["title"] == post["title"]
    assert data["featured_video_url"] is None
    assert data["featured_video"]["source"] == "library"
    assert data["featured_video"]["media"]["id"] == clip["id"]
    assert (data["post_category_id"], data["sort_order"]) == (guides["id"], 0)
    assert data["allow_comments"] is False
    assert data["reading_minutes"] == 2
    assert data["seo"]["canonical_url"] == "/guides/one"
    assert data["seo"]["meta_robots"] == "index, follow"
    assert [field["field_key"] for field in data["custom_fields"]] == ["level"]

    unchanged = client.patch(f"{API}/posts/{post['id']}", json={}, headers=admin)
    assert unchanged.status_code == 200
    assert unchanged.json()["data"]["updated_at"] == data["updated_at"]


def test_post_writes_are_validated(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    news = make_category(client, headers)
    base = {"title": "X", "content": "<p>Words</p>", "post_category_id": news["id"]}

    for payload, field in (
        ({"title": "   "}, "body.title"),
        ({"content": "<p> </p>"}, "body.content"),
        ({"featured_video_url": "https://vimeo.com/1"}, "body.featured_video_url"),
        ({"sort_order": -1}, "body.sort_order"),
        ({"seo": {"meta_robots": "noindx"}}, "body.seo.meta_robots"),
        ({"seo": {"canonical_url": "javascript:x"}}, "body.seo.canonical_url"),
        ({"custom_fields": [{"field_name": " "}]}, "body.custom_fields.0.field_name"),
    ):
        response = client.post(
            f"{API}/posts",
            params={"lang": "bn"},
            json={**base, **payload},
            headers=headers,
        )
        assert response.status_code == 422, payload
        assert response.json()["errors"][0]["field"] == field, payload

    youtube = client.post(
        f"{API}/posts",
        params={"lang": "bn"},
        json={**base, "featured_video_url": "https://example.com/v"},
        headers=headers,
    )
    assert "ইউটিউব" in youtube.json()["errors"][0]["message"]
    both = client.post(
        f"{API}/posts",
        params={"lang": "bn"},
        json={
            **base,
            "featured_video_url": f"https://youtu.be/{VIDEO_ID}",
            "featured_video_media_id": str(uuid.uuid4()),
        },
        headers=headers,
    )
    assert both.status_code == 422
    assert "দুটোই নয়" in both.json()["errors"][0]["message"]

    unknown_author = client.post(
        f"{API}/posts",
        params={"lang": "bn"},
        json={**base, "author_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert unknown_author.status_code == 400
    required = client.post(
        f"{API}/posts",
        json={
            **base,
            "custom_fields": [{"field_name": "Source", "field_requiredness": True}],
        },
        headers=headers,
    )
    assert required.status_code == 400

    same = str(uuid.uuid4())
    repeated = client.post(
        f"{API}/posts/{same}/reorder",
        params={"lang": "bn"},
        json={"ids": [same, same]},
        headers=headers,
    )
    assert repeated.status_code == 422
    for path, body in (
        (f"posts/{same}/publish", {"published_at": "soon"}),
        (f"posts/{same}/image", {"media_id": "x"}),
    ):
        method = "PUT" if path.endswith("image") else "POST"
        response = client.request(
            method, f"{API}/{path}", params={"lang": "bn"}, json=body, headers=headers
        )
        assert response.status_code == 422, path
    patched = client.patch(
        f"{API}/posts/{same}",
        params={"lang": "bn"},
        json={"featured_video_url": "not a link"},
        headers=headers,
    )
    assert patched.status_code == 422
    fields = client.put(
        f"{API}/posts/{same}/custom-fields",
        params={"lang": "bn"},
        json={"custom_fields": "none"},
        headers=headers,
    )
    assert fields.status_code == 422


def test_a_post_goes_only_under_an_active_post_category(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]
    other = client.post(
        f"{API}/categories",
        json={"name": f"QA Cat {tag()}", "category_type_id": other_type["id"]},
        headers=headers,
    ).json()["data"]
    retired = make_category(client, headers, status="inactive")

    for category_id, phrase in (
        (other["id"], "পোস্ট ক্যাটাগরি নয়"),
        (retired["id"], "নিষ্ক্রিয়"),
        (str(uuid.uuid4()), "কোনো ক্যাটাগরি নেই"),
    ):
        response = client.post(
            f"{API}/posts",
            params={"lang": "bn"},
            json={"title": "X", "content": "Words", "post_category_id": category_id},
            headers=headers,
        )
        assert response.status_code == 400, category_id
        assert phrase in response.json()["message"]


# -- Publishing -----------------------------------------------------------------


def test_a_post_is_published_unpublished_and_archived(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = make_post(client, admin, news["id"])

    published = client.post(
        f"{API}/posts/{post['id']}/publish",
        params={"lang": "bn"},
        json={},
        headers=admin,
    )
    assert published.status_code == 200, published.text
    assert published.json()["message"] == "পোস্ট প্রকাশিত হয়েছে।"
    data = published.json()["data"]
    assert (data["status"], data["is_live"], data["is_scheduled"]) == (
        "published",
        True,
        False,
    )
    first_date = data["published_at"]

    again = client.post(
        f"{API}/posts/{post['id']}/publish",
        params={"lang": "bn"},
        json={},
        headers=admin,
    )
    assert again.status_code == 409
    assert "ইতিমধ্যে প্রকাশিত" in again.json()["message"]

    unpublished = client.post(
        f"{API}/posts/{post['id']}/unpublish", params={"lang": "bn"}, headers=admin
    )
    assert unpublished.status_code == 200, unpublished.text
    assert unpublished.json()["message"] == "পোস্টটি আবার খসড়ায় ফেরানো হয়েছে।"
    assert unpublished.json()["data"]["status"] == "draft"
    assert unpublished.json()["data"]["published_at"] == first_date
    not_published = client.post(f"{API}/posts/{post['id']}/unpublish", headers=admin)
    assert not_published.status_code == 409

    # Published again with no date: it keeps the date it first went live.
    republished = publish(client, admin, post["id"])
    assert republished["published_at"] == first_date

    archived = client.post(
        f"{API}/posts/{post['id']}/archive", params={"lang": "bn"}, headers=admin
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["message"] == "পোস্ট আর্কাইভ করা হয়েছে।"
    assert archived.json()["data"]["status_label"] == "আর্কাইভ করা"
    twice = client.post(f"{API}/posts/{post['id']}/archive", headers=admin)
    assert twice.status_code == 409
    assert client.get(f"{API}/public/posts/{post['slug']}").status_code == 404


def test_a_post_is_scheduled(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = make_post(client, admin, news["id"])
    later = (datetime.now(UTC) + timedelta(days=3)).isoformat()

    scheduled = publish(client, admin, post["id"], published_at=later)

    assert (scheduled["is_live"], scheduled["is_scheduled"]) == (False, True)
    assert client.get(f"{API}/public/posts/{post['slug']}").status_code == 404

    # A published post takes a new date: here, in the past, so it goes live.
    earlier = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    moved = publish(client, admin, post["id"], published_at=earlier)
    assert moved["is_live"] is True
    assert client.get(f"{API}/public/posts/{post['slug']}").status_code == 200


def test_a_post_under_a_retired_category_is_not_published(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = make_post(client, admin, news["id"])
    client.patch(
        f"{API}/categories/{news['id']}", json={"status": "inactive"}, headers=admin
    )

    response = client.post(f"{API}/posts/{post['id']}/publish", json={}, headers=admin)

    assert response.status_code == 400


# -- Order ----------------------------------------------------------------------


def test_posts_are_reordered_within_their_category(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    first, second, third = (make_post(client, admin, news["id"]) for _ in range(3))
    assert [first["sort_order"], second["sort_order"], third["sort_order"]] == [
        0,
        1,
        2,
    ]
    ids = [third["id"], first["id"], second["id"]]

    reordered = client.post(
        f"{API}/posts/{first['id']}/reorder",
        params={"lang": "bn"},
        json={"ids": ids},
        headers=admin,
    )

    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["message"] == "পোস্টগুলোর ক্রম বদলানো হয়েছে।"
    assert [post["id"] for post in reordered.json()["data"]] == ids
    assert [post["sort_order"] for post in reordered.json()["data"]] == [0, 1, 2]

    same = client.post(
        f"{API}/posts/{first['id']}/reorder", json={"ids": ids}, headers=admin
    )
    assert same.status_code == 200
    partial = client.post(
        f"{API}/posts/{first['id']}/reorder",
        params={"lang": "bn"},
        json={"ids": ids[:2]},
        headers=admin,
    )
    assert partial.status_code == 400
    assert "ঠিক একবার" in partial.json()["message"]


# -- Pictures and custom fields -------------------------------------------------


def test_a_posts_pictures_come_from_the_media_library(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    news = make_category(client, headers)
    photo = upload(client, headers, "cover.png", png(16, 16))
    preview = upload(client, headers, "preview.png", png(8, 8))
    post = make_post(
        client,
        headers,
        news["id"],
        title="Pictured",
        seo={"og_image_media_id": preview["id"]},
    )
    assert post["seo"]["og_image"] == preview["url"]
    assert post["seo_resolved"]["og_image"] == preview["url"]

    chosen = client.put(
        f"{API}/posts/{post['id']}/image",
        params={"lang": "bn"},
        json={"media_id": photo["id"]},
        headers=headers,
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["message"] == "পোস্টের ছবি হালনাগাদ হয়েছে।"
    assert chosen.json()["data"]["image"] == photo["url"]
    assert chosen.json()["data"]["image_media"]["id"] == photo["id"]
    again = client.put(
        f"{API}/posts/{post['id']}/image",
        json={"media_id": photo["id"]},
        headers=headers,
    )
    assert again.status_code == 200

    usage = client.get(
        f"{API}/media/{photo['id']}/usage", params={"lang": "bn"}, headers=headers
    )
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"], use["name"]) == (
        "post_image",
        post["id"],
        "Pictured",
    )
    assert use["kind_label"] == "পোস্টের ছবি"
    og_usage = client.get(f"{API}/media/{preview['id']}/usage", headers=headers)
    assert [use["kind"] for use in og_usage.json()["data"]] == ["post_og_image"]
    in_use = client.delete(f"{API}/media/{photo['id']}", headers=headers)
    assert in_use.status_code == 409

    uploaded = client.post(
        f"{API}/posts/{post['id']}/image",
        params={"lang": "bn"},
        files={"file": (qa_file("new.png"), png(8, 8), "image/png")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["data"]["image"] not in (None, photo["url"])

    cleared = client.delete(
        f"{API}/posts/{post['id']}/image", params={"lang": "bn"}, headers=headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["message"] == "পোস্টের ছবি সরানো হয়েছে।"
    assert cleared.json()["data"]["image"] is None
    nothing_to_clear = client.delete(f"{API}/posts/{post['id']}/image", headers=headers)
    assert nothing_to_clear.status_code == 200

    # An image custom field holds a library URL, and keeps the file in use.
    fields = client.put(
        f"{API}/posts/{post['id']}/custom-fields",
        json={
            "custom_fields": [
                {"field_name": "Photo", "field_type": "image", "value": photo["url"]}
            ]
        },
        headers=headers,
    )
    assert fields.status_code == 200, fields.text
    usage = client.get(f"{API}/media/{photo['id']}/usage", headers=headers)
    assert [use["kind"] for use in usage.json()["data"]] == ["post_field"]

    notes = upload(client, headers, "notes.pdf", PDF)
    document = client.put(
        f"{API}/posts/{post['id']}/image",
        json={"media_id": notes["id"]},
        headers=headers,
    )
    assert document.status_code == 400


def test_a_library_video_is_used_and_counted(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    news = make_category(client, headers)
    clip = upload(client, headers, "clip.mp4", MP4)
    photo = upload(client, headers, "photo.png", png(8, 8))

    post = make_post(client, headers, news["id"], featured_video_media_id=clip["id"])
    assert post["featured_video"]["url"] == clip["url"]
    usage = client.get(f"{API}/media/{clip['id']}/usage", headers=headers)
    assert [use["kind"] for use in usage.json()["data"]] == ["post_video"]

    not_a_video = client.post(
        f"{API}/posts",
        json={
            "title": "X",
            "content": "Words",
            "post_category_id": news["id"],
            "featured_video_media_id": photo["id"],
        },
        headers=headers,
    )
    assert not_a_video.status_code == 400

    switched = client.patch(
        f"{API}/posts/{post['id']}",
        json={"featured_video_url": f"https://www.youtube.com/shorts/{VIDEO_ID}"},
        headers=headers,
    )
    assert switched.json()["data"]["featured_video_media_id"] is None
    assert switched.json()["data"]["featured_video"]["youtube_id"] == VIDEO_ID
    removed = client.patch(
        f"{API}/posts/{post['id']}", json={"featured_video_url": ""}, headers=headers
    )
    assert removed.json()["data"]["featured_video"] is None


def test_custom_fields_are_read_and_replaced(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    news = make_category(client, headers)
    post = make_post(
        client,
        headers,
        news["id"],
        custom_fields=[{"field_name": "Source", "value": "Blog"}],
    )
    (source,) = post["custom_fields"]

    replaced = client.put(
        f"{API}/posts/{post['id']}/custom-fields",
        params={"lang": "bn"},
        json={
            "custom_fields": [
                {"field_name": "Votes", "field_type": "number", "value": "3"},
                {"id": source["id"], "field_name": "Source", "value": "Site"},
            ]
        },
        headers=headers,
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["message"] == "কাস্টম ফিল্ডগুলো সংরক্ষণ হয়েছে।"
    assert [field["field_key"] for field in replaced.json()["data"]] == [
        "votes",
        "source",
    ]
    assert replaced.json()["data"][1]["id"] == source["id"]

    fetched = client.get(
        f"{API}/posts/{post['id']}/custom-fields",
        params={"lang": "bn"},
        headers=headers,
    )
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "কাস্টম ফিল্ডগুলো আনা হয়েছে।"
    assert [field["value"] for field in fetched.json()["data"]] == ["3", "Site"]

    emptied = client.put(
        f"{API}/posts/{post['id']}/custom-fields",
        json={"custom_fields": []},
        headers=headers,
    )
    assert emptied.json()["data"] == []


# -- Deleting and restoring -----------------------------------------------------


def test_a_post_is_deleted_and_restored_after_its_category(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])

    held = client.delete(
        f"{API}/categories/{news['id']}", params={"lang": "bn"}, headers=admin
    )
    assert held.status_code == 409
    assert "1টি পোস্ট" in held.json()["message"]

    deleted = client.delete(
        f"{API}/posts/{post['id']}", params={"lang": "bn"}, headers=admin
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "পোস্ট মুছে ফেলা হয়েছে।"
    assert client.get(f"{API}/posts/{post['id']}", headers=admin).status_code == 404
    assert client.get(f"{API}/public/posts/{post['slug']}").status_code == 404

    emptied = client.delete(f"{API}/categories/{news['id']}", headers=admin)
    assert emptied.status_code == 200
    waiting = client.post(
        f"{API}/posts/{post['id']}/restore", params={"lang": "bn"}, headers=admin
    )
    assert waiting.status_code == 409
    assert "আগে সেটি পুনরুদ্ধার করুন" in waiting.json()["message"]

    client.post(f"{API}/categories/{news['id']}/restore", headers=admin)
    restored = client.post(
        f"{API}/posts/{post['id']}/restore", params={"lang": "bn"}, headers=admin
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "পোস্ট পুনরুদ্ধার হয়েছে।"
    assert restored.json()["data"]["status"] == "published"


def test_a_post_category_keeps_its_type_while_posts_are_filed_under_it(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    make_post(client, admin, news["id"])
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=admin
    ).json()["data"]

    response = client.patch(
        f"{API}/categories/{news['id']}",
        params={"lang": "bn"},
        json={"category_type_id": other_type["id"]},
        headers=admin,
    )

    assert response.status_code == 400
    assert "পোস্ট ক্যাটাগরি ছাড়া" in response.json()["message"]


# -- Access ---------------------------------------------------------------------


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_posts_are_closed_to_roles_without_post_access(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(account)
    some_id = str(uuid.uuid4())

    for path in (
        "posts",
        "posts/categories",
        f"posts/{some_id}",
        f"posts/by-slug/{some_id}",
        f"posts/{some_id}/custom-fields",
        f"posts/{some_id}/reactions",
        "post-comments",
        f"post-comments/{some_id}",
    ):
        assert client.get(f"{API}/{path}", headers=headers).status_code == 403, path

    refused = client.post(
        f"{API}/posts",
        params={"lang": "bn"},
        json={"title": "X", "content": "Words", "post_category_id": some_id},
        headers=headers,
    )
    assert refused.status_code == 403
    for method, path in (
        ("PATCH", f"posts/{some_id}"),
        ("POST", f"posts/{some_id}/reorder"),
        ("POST", f"posts/{some_id}/publish"),
        ("POST", f"posts/{some_id}/unpublish"),
        ("POST", f"posts/{some_id}/archive"),
        ("POST", f"posts/{some_id}/image"),
        ("PUT", f"posts/{some_id}/image"),
        ("DELETE", f"posts/{some_id}/image"),
        ("PUT", f"posts/{some_id}/custom-fields"),
        ("DELETE", f"posts/{some_id}"),
        ("POST", f"posts/{some_id}/restore"),
        ("PATCH", f"post-comments/{some_id}"),
        ("DELETE", f"post-comments/{some_id}"),
        ("POST", f"post-comments/{some_id}/restore"),
    ):
        response = client.request(method, f"{API}/{path}", json={}, headers=headers)
        assert response.status_code == 403, (method, path)


def test_a_content_editor_writes_but_does_not_publish_or_delete(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    editor = auth_headers(EDITOR)

    post = make_post(client, editor, news["id"])
    updated = client.patch(
        f"{API}/posts/{post['id']}", json={"excerpt": "Short."}, headers=editor
    )
    assert updated.status_code == 200

    for method, path in (
        ("POST", f"posts/{post['id']}/publish"),
        ("POST", f"posts/{post['id']}/archive"),
        ("DELETE", f"posts/{post['id']}"),
        ("POST", f"posts/{post['id']}/restore"),
    ):
        response = client.request(method, f"{API}/{path}", json={}, headers=editor)
        assert response.status_code == 403, (method, path)
    assert client.get(f"{API}/post-comments", headers=editor).status_code == 200


def test_your_comments_and_reactions_need_an_account(client: TestClient) -> None:
    for method, path in (
        ("GET", "my-post-comments"),
        ("POST", "my-post-comments"),
        ("GET", "my-post-reactions"),
        ("PUT", f"my-post-reactions/{uuid.uuid4()}"),
    ):
        response = client.request(method, f"{API}/{path}", json={})
        assert response.status_code == 401, (method, path)


# -- Comments -------------------------------------------------------------------


def test_a_readers_comment_waits_for_approval(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])

    created = client.post(
        f"{API}/my-post-comments",
        params={"lang": "bn"},
        json={"post_id": post["id"], "body": "  Great read!  "},
        headers=reader,
    )
    assert created.status_code == 201, created.text
    assert created.json()["message"] == "মন্তব্য পাঠানো হয়েছে।"
    mine = created.json()["data"]
    assert (mine["body"], mine["status"], mine["status_label"]) == (
        "Great read!",
        "pending",
        "অপেক্ষমাণ",
    )
    assert mine["post"]["slug"] == post["slug"]

    thread = client.get(f"{API}/public/posts/{post['slug']}/comments")
    assert thread.status_code == 200, thread.text
    assert thread.json()["data"]["items"] == []

    queue = client.get(
        f"{API}/post-comments",
        params={"status": "pending", "post_id": post["id"], "lang": "bn"},
        headers=admin,
    )
    assert queue.status_code == 200, queue.text
    assert queue.json()["message"] == "মন্তব্যগুলো আনা হয়েছে।"
    assert [entry["id"] for entry in queue.json()["data"]["items"]] == [mine["id"]]
    assert queue.json()["data"]["items"][0]["user"]["full_name"]

    approved = client.patch(
        f"{API}/post-comments/{mine['id']}",
        params={"lang": "bn"},
        json={"status": "approved"},
        headers=admin,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["message"] == "মন্তব্যের অবস্থা হালনাগাদ হয়েছে।"
    assert approved.json()["data"]["moderated_by"] is not None
    same = client.patch(
        f"{API}/post-comments/{mine['id']}",
        json={"status": "approved"},
        headers=admin,
    )
    assert same.status_code == 200

    shown = client.get(
        f"{API}/public/posts/{post['slug']}/comments", params={"lang": "bn"}
    )
    assert shown.json()["message"] == "মন্তব্যগুলো আনা হয়েছে।"
    assert [entry["body"] for entry in shown.json()["data"]["items"]] == ["Great read!"]
    assert "status" not in shown.json()["data"]["items"][0]
    counted = client.get(f"{API}/public/posts/{post['slug']}").json()["data"]
    assert counted["comment_count"] == 1

    fetched = client.get(
        f"{API}/post-comments/{mine['id']}", params={"lang": "bn"}, headers=admin
    )
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "মন্তব্য আনা হয়েছে।"
    searched = client.get(
        f"{API}/post-comments",
        params={"search": "great read", "post_id": post["id"]},
        headers=admin,
    )
    assert searched.json()["data"]["meta"]["total_items"] == 1


def test_replies_go_one_level_deep(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    editor = auth_headers(EDITOR)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])
    other = live_post(client, admin, news["id"])
    question = comment(client, reader, post["id"], body="Why?")

    # Readers may reply to their own pending comment; no one else may.
    own_reply = comment(
        client, reader, post["id"], body="Also how?", parent_id=question["id"]
    )
    assert own_reply["parent_id"] == question["id"]
    refused = client.post(
        f"{API}/my-post-comments",
        params={"lang": "bn"},
        json={"post_id": post["id"], "body": "Hm", "parent_id": question["id"]},
        headers=editor,
    )
    assert refused.status_code == 400
    assert "শীর্ষ-স্তরের" in refused.json()["message"]

    client.patch(
        f"{API}/post-comments/{question['id']}",
        json={"status": "approved"},
        headers=admin,
    )
    # A moderator's own comment needs no approval.
    answer = comment(
        client, editor, post["id"], body="Because.", parent_id=question["id"]
    )
    assert answer["status"] == "approved"

    for parent, target in ((answer["id"], post["id"]), (question["id"], other["id"])):
        response = client.post(
            f"{API}/my-post-comments",
            json={"post_id": target, "body": "Deeper", "parent_id": parent},
            headers=reader,
        )
        assert response.status_code == 400

    thread = client.get(f"{API}/public/posts/{post['slug']}/comments").json()["data"]
    (top,) = thread["items"]
    assert [reply["body"] for reply in top["replies"]] == ["Because."]


def test_your_comments_are_listed_edited_and_deleted(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])
    mine = comment(client, reader, post["id"], body="First thought")
    client.patch(
        f"{API}/post-comments/{mine['id']}",
        json={"status": "approved"},
        headers=admin,
    )

    listed = client.get(
        f"{API}/my-post-comments",
        params={"post_id": post["id"], "lang": "bn"},
        headers=reader,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["message"] == "মন্তব্যগুলো আনা হয়েছে।"
    assert [entry["id"] for entry in listed.json()["data"]["items"]] == [mine["id"]]
    approved_only = client.get(
        f"{API}/my-post-comments",
        params={"post_id": post["id"], "status": "pending"},
        headers=reader,
    )
    assert approved_only.json()["data"]["items"] == []

    edited = client.patch(
        f"{API}/my-post-comments/{mine['id']}",
        params={"lang": "bn"},
        json={"body": "Second thought"},
        headers=reader,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["message"] == "মন্তব্য হালনাগাদ হয়েছে।"
    assert edited.json()["data"]["status"] == "pending"
    assert edited.json()["data"]["edited_at"] is not None
    unchanged = client.patch(
        f"{API}/my-post-comments/{mine['id']}",
        json={"body": "Second thought"},
        headers=reader,
    )
    assert unchanged.status_code == 200

    # Someone else's comment is not found here.
    stranger = client.patch(
        f"{API}/my-post-comments/{mine['id']}",
        json={"body": "Hijacked"},
        headers=auth_headers(EDITOR),
    )
    assert stranger.status_code == 404
    blank = client.patch(
        f"{API}/my-post-comments/{mine['id']}",
        params={"lang": "bn"},
        json={"body": "   "},
        headers=reader,
    )
    assert blank.status_code == 422
    assert blank.json()["errors"][0]["message"] == "মন্তব্য ফাঁকা রাখা যাবে না।"

    deleted = client.delete(
        f"{API}/my-post-comments/{mine['id']}", params={"lang": "bn"}, headers=reader
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "মন্তব্য মুছে ফেলা হয়েছে।"
    gone = client.delete(f"{API}/my-post-comments/{mine['id']}", headers=reader)
    assert gone.status_code == 404


def test_moderators_delete_and_restore_comments(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])
    spam = comment(client, auth_headers(CUSTOMER), post["id"], body="Buy now")

    rejected = client.patch(
        f"{API}/post-comments/{spam['id']}",
        json={"status": "rejected"},
        headers=admin,
    )
    assert rejected.json()["data"]["status_label"] == "Rejected"
    deleted = client.delete(
        f"{API}/post-comments/{spam['id']}", params={"lang": "bn"}, headers=admin
    )
    assert deleted.status_code == 200, deleted.text
    hidden = client.get(f"{API}/post-comments/{spam['id']}", headers=admin)
    assert hidden.status_code == 404

    restored = client.post(
        f"{API}/post-comments/{spam['id']}/restore",
        params={"lang": "bn"},
        headers=admin,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "মন্তব্য পুনরুদ্ধার হয়েছে।"
    assert restored.json()["data"]["status"] == "rejected"

    invalid = client.patch(
        f"{API}/post-comments/{spam['id']}",
        params={"lang": "bn"},
        json={"status": "hidden"},
        headers=admin,
    )
    assert invalid.status_code == 422


def test_comments_go_only_on_open_live_posts(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    news = make_category(client, admin)
    draft = make_post(client, admin, news["id"])
    closed = live_post(client, admin, news["id"], allow_comments=False)

    on_draft = client.post(
        f"{API}/my-post-comments",
        params={"lang": "bn"},
        json={"post_id": draft["id"], "body": "Early!"},
        headers=reader,
    )
    assert on_draft.status_code == 404
    on_closed = client.post(
        f"{API}/my-post-comments",
        params={"lang": "bn"},
        json={"post_id": closed["id"], "body": "Hello"},
        headers=reader,
    )
    assert on_closed.status_code == 409
    assert "মন্তব্য বন্ধ" in on_closed.json()["message"]
    blank = client.post(
        f"{API}/my-post-comments",
        params={"lang": "bn"},
        json={"post_id": closed["id"], "body": " "},
        headers=reader,
    )
    assert blank.status_code == 422


# -- Reactions ------------------------------------------------------------------


def test_a_reader_reacts_once_per_post(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    news = make_category(client, admin)
    post = live_post(client, admin, news["id"])

    liked = client.put(
        f"{API}/my-post-reactions/{post['id']}",
        params={"lang": "bn"},
        json={"reaction": "like"},
        headers=reader,
    )
    assert liked.status_code == 200, liked.text
    assert liked.json()["message"] == "রিঅ্যাকশন সংরক্ষণ হয়েছে।"
    summary = liked.json()["data"]
    assert (summary["reaction"], summary["reaction_label"]) == ("like", "লাইক")
    assert (summary["reactions"]["like"], summary["reaction_total"]) == (1, 1)

    loved = client.put(
        f"{API}/my-post-reactions/{post['id']}",
        json={"reaction": "love"},
        headers=reader,
    ).json()["data"]
    assert (loved["reactions"]["like"], loved["reactions"]["love"]) == (0, 1)
    client.put(
        f"{API}/my-post-reactions/{post['id']}",
        json={"reaction": "wow"},
        headers=admin,
    )

    mine = client.get(f"{API}/my-post-reactions", params={"lang": "bn"}, headers=reader)
    assert mine.status_code == 200, mine.text
    assert mine.json()["message"] == "রিঅ্যাকশনগুলো আনা হয়েছে।"
    entries = [
        entry
        for entry in mine.json()["data"]["items"]
        if entry["post_id"] == post["id"]
    ]
    assert [entry["reaction"] for entry in entries] == ["love"]
    filtered = client.get(
        f"{API}/my-post-reactions", params={"reaction": "angry"}, headers=reader
    )
    assert all(
        entry["reaction"] == "angry" for entry in filtered.json()["data"]["items"]
    )

    everyone = client.get(
        f"{API}/posts/{post['id']}/reactions",
        params={"lang": "bn"},
        headers=admin,
    )
    assert everyone.status_code == 200, everyone.text
    assert everyone.json()["data"]["meta"]["total_items"] == 2
    only_wow = client.get(
        f"{API}/posts/{post['id']}/reactions",
        params={"reaction": "wow"},
        headers=admin,
    )
    assert [entry["reaction_label"] for entry in only_wow.json()["data"]["items"]] == [
        "Wow"
    ]
    counted = client.get(f"{API}/posts/{post['id']}", headers=admin).json()["data"]
    assert counted["reaction_total"] == 2

    withdrawn = client.delete(
        f"{API}/my-post-reactions/{post['id']}", params={"lang": "bn"}, headers=reader
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["message"] == "রিঅ্যাকশন সরানো হয়েছে।"
    again = client.delete(f"{API}/my-post-reactions/{post['id']}", headers=reader)
    assert again.status_code == 404


def test_reactions_go_only_on_live_posts(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    reader = auth_headers(CUSTOMER)
    news = make_category(client, admin)
    draft = make_post(client, admin, news["id"])

    on_draft = client.put(
        f"{API}/my-post-reactions/{draft['id']}",
        params={"lang": "bn"},
        json={"reaction": "like"},
        headers=reader,
    )
    assert on_draft.status_code == 404
    unknown = client.put(
        f"{API}/my-post-reactions/{draft['id']}",
        params={"lang": "bn"},
        json={"reaction": "meh"},
        headers=reader,
    )
    assert unknown.status_code == 422
    missing = client.get(f"{API}/posts/{uuid.uuid4()}/reactions", headers=admin)
    assert missing.status_code == 404


# -- The website ----------------------------------------------------------------


def test_the_website_reads_live_posts(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    news = make_category(client, admin)
    local = make_category(client, admin, parent_category_id=news["id"])
    retired = make_category(client, admin)
    older = live_post(
        client,
        admin,
        news["id"],
        title="Older news",
        excerpt="From before.",
        custom_fields=[{"field_name": "Votes", "field_type": "number", "value": "3"}],
    )
    newer = live_post(client, admin, local["id"], title="Local news", is_featured=True)
    # Second in its category's order, and the newest of all.
    extra = live_post(client, admin, news["id"], title="Extra news")
    make_post(client, admin, news["id"], title="Draft news")
    hidden = live_post(client, admin, retired["id"], title="Retired news")
    client.patch(
        f"{API}/categories/{retired['id']}", json={"status": "inactive"}, headers=admin
    )

    listed = client.get(
        f"{API}/public/posts", params={"category": news["slug"], "lang": "bn"}
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["message"] == "পোস্টগুলো আনা হয়েছে।"
    items = listed.json()["data"]["items"]
    assert [post["slug"] for post in items] == [
        extra["slug"],
        newer["slug"],
        older["slug"],
    ]
    assert "status" not in items[0] and "content" not in items[0]
    assert items[1]["post_category"]["slug"] == local["slug"]

    manual = client.get(
        f"{API}/public/posts", params={"category": news["slug"], "order": "manual"}
    )
    # Each category's own order, the newest first where two share a place.
    assert [post["slug"] for post in manual.json()["data"]["items"]] == [
        newer["slug"],
        older["slug"],
        extra["slug"],
    ]
    featured = client.get(
        f"{API}/public/posts",
        params={"category": news["slug"], "featured_only": True},
    )
    assert [post["slug"] for post in featured.json()["data"]["items"]] == [
        newer["slug"]
    ]
    searched = client.get(
        f"{API}/public/posts", params={"search": "older news", "category": news["slug"]}
    )
    assert [post["slug"] for post in searched.json()["data"]["items"]] == [
        older["slug"]
    ]
    everywhere = client.get(f"{API}/public/posts", params={"page_size": 100})
    slugs = {post["slug"] for post in everywhere.json()["data"]["items"]}
    assert hidden["slug"] not in slugs
    by_author = client.get(
        f"{API}/public/posts",
        params={"category": news["slug"], "author_id": str(uuid.uuid4())},
    )
    assert by_author.json()["data"]["items"] == []

    page = client.get(f"{API}/public/posts/{older['slug']}", params={"lang": "bn"})
    assert page.status_code == 200, page.text
    assert page.json()["message"] == "পোস্ট আনা হয়েছে।"
    data = page.json()["data"]
    assert data["custom_fields"] == {"votes": 3}
    assert data["seo"]["meta_title"] == "Older news"
    assert data["seo"]["meta_description"] == "From before."
    assert data["seo"]["is_indexable"] is True
    assert "seo_resolved" not in data and "created_by" not in data

    assert client.get(f"{API}/public/posts/{hidden['slug']}").status_code == 404
    unknown = client.get(
        f"{API}/public/posts", params={"category": f"qa-cat-none-{tag()}", "lang": "bn"}
    )
    assert unknown.status_code == 404
    no_thread = client.get(f"{API}/public/posts/no-such-{tag()}/comments")
    assert no_thread.status_code == 404
