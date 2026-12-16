"""Galleries: built from library files, kept in order, and shown on the website."""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    qa_file,
    remove_test_galleries,
    remove_test_media,
)
from tests.unit.media_samples import gif, png

Headers = Callable[[str], dict[str, str]]

PDF = b"%PDF-1.7\n%test\n"
MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the galleries and files this module made, and their labels.

    Every gallery's slug starts `qa-gal-`; every file's name `qa-`.
    """
    yield
    await remove_test_galleries(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def upload(client: TestClient, headers: dict, name: str, content: bytes) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), content, "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def library(client: TestClient, headers: dict) -> dict[str, dict]:
    """A picture, a second picture, a document and a video."""
    return {
        "photo": upload(client, headers, "photo.png", png(64, 48)),
        "sketch": upload(client, headers, "sketch.gif", gif(32, 32)),
        "notes": upload(client, headers, "notes.pdf", PDF),
        "clip": upload(client, headers, "clip.mp4", MP4),
    }


def make_gallery(client: TestClient, headers: dict, **extra) -> dict:
    payload = {"name": f"QA Gal {tag()}", **extra}
    response = client.post(f"{API}/galleries", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def item_ids(gallery: dict) -> list[str]:
    return [item["media_id"] for item in gallery["items"]]


# -- Building a gallery -------------------------------------------------------


def test_a_gallery_is_built_from_library_files(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    files = library(client, headers)
    chosen = [files["notes"]["id"], files["photo"]["id"], files["clip"]["id"]]

    gallery = make_gallery(client, headers, description="Our summer.", media_ids=chosen)

    assert gallery["slug"].startswith("qa-gal-")
    assert gallery["status_label"] == "Active"
    assert item_ids(gallery) == chosen
    assert [item["sort_order"] for item in gallery["items"]] == [0, 1, 2]
    assert gallery["items"][1]["media"]["url"] == files["photo"]["url"]
    assert gallery["item_count"] == 3
    # No cover chosen: the first picture stands in.
    assert gallery["cover_media_id"] is None
    assert gallery["cover"]["id"] == files["photo"]["id"]

    listed = client.get(
        f"{API}/galleries",
        params={"search": gallery["name"], "status": "active"},
        headers=headers,
    )
    assert listed.status_code == 200
    (summary,) = listed.json()["data"]["items"]
    assert summary["id"] == gallery["id"]
    assert summary["item_count"] == 3
    assert "items" not in summary

    by_slug = client.get(f"{API}/galleries/by-slug/{gallery['slug']}", headers=headers)
    by_id = client.get(f"{API}/galleries/{gallery['id']}", headers=headers)
    assert by_slug.status_code == by_id.status_code == 200
    assert item_ids(by_id.json()["data"]) == chosen
    assert by_id.json()["data"]["description"] == "Our summer."


def test_a_gallery_takes_only_live_library_files(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    trashed = upload(client, headers, "old.png", png(4, 4))
    client.delete(f"{API}/media/{trashed['id']}", headers=headers)

    for media_id in (str(uuid.uuid4()), trashed["id"]):
        response = client.post(
            f"{API}/galleries",
            params={"lang": "bn"},
            json={"name": f"QA Gal {tag()}", "media_ids": [media_id]},
            headers=headers,
        )
        assert response.status_code == 400, media_id
        assert "মিডিয়া লাইব্রেরিতে" in response.json()["message"]


def test_a_gallery_lists_each_file_once(
    client: TestClient, auth_headers: Headers
) -> None:
    same = str(uuid.uuid4())

    response = client.post(
        f"{API}/galleries",
        params={"lang": "bn"},
        json={"name": "QA Gal", "media_ids": [same, same]},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "body.media_ids"


def test_a_cover_must_be_a_picture(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    files = library(client, headers)
    gallery = make_gallery(client, headers, media_ids=[files["notes"]["id"]])

    refused = client.patch(
        f"{API}/galleries/{gallery['id']}",
        json={"cover_media_id": files["notes"]["id"]},
        headers=headers,
    )
    assert refused.status_code == 400
    assert "Image" in refused.json()["message"]

    # A cover need not be one of the gallery's own files.
    chosen = client.patch(
        f"{API}/galleries/{gallery['id']}",
        json={"cover_media_id": files["sketch"]["id"]},
        headers=headers,
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["data"]["cover"]["id"] == files["sketch"]["id"]

    back = client.patch(
        f"{API}/galleries/{gallery['id']}",
        json={"cover_media_id": None},
        headers=headers,
    )
    assert back.json()["data"]["cover"] is None  # a document has no picture


# -- Changing the files -------------------------------------------------------


def test_files_are_added_reordered_and_removed(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    files = library(client, headers)
    photo, sketch, notes, clip = (
        files[name]["id"] for name in ("photo", "sketch", "notes", "clip")
    )
    gallery = make_gallery(client, headers, media_ids=[photo])
    url = f"{API}/galleries/{gallery['id']}/items"

    added = client.post(url, json={"media_ids": [photo, notes, clip]}, headers=headers)
    assert added.status_code == 200, added.text
    assert item_ids(added.json()["data"]) == [photo, notes, clip]

    replaced = client.put(
        url,
        params={"lang": "bn"},
        json={"media_ids": [clip, sketch, photo]},
        headers=headers,
    )
    assert replaced.status_code == 200, replaced.text
    data = replaced.json()["data"]
    assert item_ids(data) == [clip, sketch, photo]
    assert [item["sort_order"] for item in data["items"]] == [0, 1, 2]
    assert replaced.json()["message"] == "গ্যালারির ফাইলগুলো সংরক্ষণ হয়েছে।"

    removed = client.delete(f"{url}/{sketch}", headers=headers)
    assert removed.status_code == 200
    assert item_ids(removed.json()["data"]) == [clip, photo]
    # The file left the gallery, not the library.
    assert client.get(f"{API}/media/{sketch}", headers=headers).status_code == 200

    missing = client.delete(f"{url}/{sketch}", headers=headers)
    assert missing.status_code == 404


def test_adding_takes_at_least_one_file(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    gallery = make_gallery(client, headers)

    response = client.post(
        f"{API}/galleries/{gallery['id']}/items",
        params={"lang": "bn"},
        json={"media_ids": []},
        headers=headers,
    )

    assert response.status_code == 422


# -- Names, deleting and restoring --------------------------------------------


def test_a_gallery_name_is_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    gallery = make_gallery(client, headers)

    bengali = client.patch(
        f"{API}/galleries/{gallery['id']}",
        params={"lang": "bn"},
        json={"name": "গ্রীষ্মের ছবি", "status": "inactive"},
        headers=headers,
    )
    assert bengali.status_code == 200, bengali.text
    assert bengali.json()["data"]["name"] == "গ্রীষ্মের ছবি"
    assert bengali.json()["data"]["status_label"] == "নিষ্ক্রিয়"

    english = client.get(f"{API}/galleries/{gallery['id']}", headers=headers)
    assert english.json()["data"]["name"] == gallery["name"]
    assert english.json()["data"]["status"] == "inactive"

    new_slug = f"qa-gal-{tag()}"
    moved = client.patch(
        f"{API}/galleries/{gallery['id']}", json={"slug": new_slug}, headers=headers
    )
    assert moved.json()["data"]["slug"] == new_slug
    again = client.get(
        f"{API}/galleries/by-slug/{new_slug}", params={"lang": "bn"}, headers=headers
    )
    assert again.json()["data"]["name"] == "গ্রীষ্মের ছবি"


def test_a_restored_gallery_lets_go_of_trashed_files(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    files = library(client, headers)
    photo, sketch = files["photo"]["id"], files["sketch"]["id"]
    gallery = make_gallery(
        client, headers, media_ids=[photo, sketch], cover_media_id=sketch
    )

    deleted = client.delete(f"{API}/galleries/{gallery['id']}", headers=headers)
    assert deleted.status_code == 200
    assert (
        client.get(f"{API}/galleries/{gallery['id']}", headers=headers).status_code
        == 404
    )

    # Nothing live shows the sketch any more, so it can go to the trash.
    assert client.delete(f"{API}/media/{sketch}", headers=headers).status_code == 200

    restored = client.post(
        f"{API}/galleries/{gallery['id']}/restore",
        params={"lang": "bn"},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    data = restored.json()["data"]
    assert item_ids(data) == [photo]
    assert data["cover_media_id"] is None
    assert data["cover"]["id"] == photo


# -- Who may do what ----------------------------------------------------------


def test_an_editor_builds_galleries_but_does_not_delete_them(
    client: TestClient, auth_headers: Headers
) -> None:
    editor = auth_headers(EDITOR)
    photo = upload(client, auth_headers(ADMIN), "photo.png", png(8, 8))

    # Anyone's file in the library can go in: the editor views all of it.
    gallery = make_gallery(client, editor, media_ids=[photo["id"]])

    refused = client.delete(f"{API}/galleries/{gallery['id']}", headers=editor)
    assert refused.status_code == 403


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_galleries_are_closed_to_roles_without_gallery_access(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(account)

    assert client.get(f"{API}/galleries", headers=headers).status_code == 403
    refused = client.post(
        f"{API}/galleries",
        params={"lang": "bn"},
        json={"name": "QA Gal"},
        headers=headers,
    )
    assert refused.status_code == 403


# -- The website --------------------------------------------------------------


def test_the_website_sees_active_galleries_only(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    files = library(client, headers)
    shown = make_gallery(
        client,
        headers,
        media_ids=[files["notes"]["id"], files["photo"]["id"]],
    )
    hidden = make_gallery(
        client, headers, status="inactive", media_ids=[files["photo"]["id"]]
    )
    client.patch(
        f"{API}/galleries/{shown['id']}",
        params={"lang": "bn"},
        json={"name": "গ্রীষ্ম"},
        headers=headers,
    )

    listed = client.get(f"{API}/public/galleries", params={"search": "qa-gal-"})
    assert listed.status_code == 200
    slugs = [item["slug"] for item in listed.json()["data"]["items"]]
    assert shown["slug"] in slugs
    assert hidden["slug"] not in slugs

    page = client.get(f"{API}/public/galleries/{shown['slug']}", params={"lang": "bn"})
    assert page.status_code == 200
    data = page.json()["data"]
    assert data["name"] == "গ্রীষ্ম"
    assert data["item_count"] == 2
    assert [item["url"] for item in data["items"]] == [
        files["notes"]["url"],
        files["photo"]["url"],
    ]
    assert data["cover"]["id"] == files["photo"]["id"]
    assert "created_by" not in data["items"][0]

    assert client.get(f"{API}/public/galleries/{hidden['slug']}").status_code == 404
