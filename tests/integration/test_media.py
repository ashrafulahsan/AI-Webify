"""The media library: uploads, titles per language, the trash and who may do what."""

import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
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
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

PNG = png(640, 480) + b"\x00" * 32
PDF = b"%PDF-1.7\n%test\n"
MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32
CSV = b"name,size\nlogo,12\n"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the galleries and files this module made, and their labels."""
    yield
    await remove_test_galleries(session)
    await remove_test_media(session)


def upload(
    client: TestClient,
    headers: dict,
    name: str = "logo.png",
    content: bytes = PNG,
    **form: str,
) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), content, "application/octet-stream")},
        data=form,
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def stored_file(url: str) -> Path:
    return settings.upload_dir / url.removeprefix("/media/")


def listed_ids(client: TestClient, headers: dict, **params) -> list[str]:
    response = client.get(f"{API}/media", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["data"]["items"]]


# -- Uploading ----------------------------------------------------------------


def test_an_image_is_uploaded_listed_fetched_and_served(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)

    media = upload(client, headers, "team-photo.png", alt_text="The whole team")

    assert media["title"].endswith("team photo")
    assert media["file_name"].endswith("-team-photo.png")
    assert media["alt_text"] == "The whole team"
    assert media["media_type"] == "image"
    assert media["media_type_label"] == "Image"
    assert media["mime_type"] == "image/png"
    assert (media["width"], media["height"]) == (640, 480)
    assert media["size_bytes"] == len(PNG)
    assert media["created_by"] is not None
    assert media["url"].startswith("/media/library/")

    served = client.get(media["url"])
    assert served.status_code == 200
    assert served.content == PNG
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"

    search = media["file_name"][:11]  # `qa-` and the run's own tag
    assert listed_ids(client, headers, search=search, media_type="image") == [
        media["id"]
    ]
    assert listed_ids(client, headers, search=search, media_type="video") == []

    fetched = client.get(f"{API}/media/{media['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["data"]["url"] == media["url"]


def test_documents_and_videos_go_up_together(
    client: TestClient, auth_headers: Headers
) -> None:
    files = [
        ("files", (qa_file("notes.pdf"), PDF, "application/pdf")),
        ("files", (qa_file("clip.mp4"), MP4, "video/mp4")),
        ("files", (qa_file("sizes.csv"), CSV, "text/csv")),
    ]

    response = client.post(
        f"{API}/media/batch",
        params={"lang": "bn"},
        files=files,
        headers=auth_headers(EDITOR),
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert [item["media_type"] for item in data] == ["document", "video", "document"]
    assert [item["media_type_label"] for item in data] == [
        "ডকুমেন্ট",
        "ভিডিও",
        "ডকুমেন্ট",
    ]
    assert [item["mime_type"] for item in data] == [
        "application/pdf",
        "video/mp4",
        "text/csv",
    ]
    assert data[0]["width"] is None


def test_a_batch_with_one_bad_file_stores_none(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    good, bad = qa_file("good.png"), qa_file("bad.png")

    response = client.post(
        f"{API}/media/batch",
        files=[
            ("files", (good, PNG, "image/png")),
            ("files", (bad, b"<html></html>", "image/png")),
        ],
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["message"].startswith(f"{bad}: ")
    assert listed_ids(client, headers, search=good[:11]) == []


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("drawing.svg", b"<svg onload='alert(1)'></svg>"),
        ("page.html", b"<html></html>"),
        ("page.png", b"<html><script></script></html>"),
        ("renamed.mp4", PDF),
        ("empty.pdf", b""),
    ],
)
def test_only_real_files_of_accepted_types_go_up(
    client: TestClient, auth_headers: Headers, filename: str, content: bytes
) -> None:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(filename), content, "application/octet-stream")},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 422, response.text


def test_each_kind_of_file_has_its_own_size_limit(
    client: TestClient, auth_headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = auth_headers(ADMIN)
    monkeypatch.setattr(settings, "max_video_size_mb", 0)

    refused = client.post(
        f"{API}/media",
        params={"lang": "bn"},
        files={"file": (qa_file("clip.mp4"), MP4, "video/mp4")},
        headers=headers,
    )
    assert refused.status_code == 422
    assert "ভিডিও" in refused.json()["message"]
    assert "0 MB" in refused.json()["message"]

    upload(client, headers, "photo.png")  # images keep their own limit


def test_a_title_cannot_be_blank(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    media = upload(client, headers)

    response = client.patch(
        f"{API}/media/{media['id']}",
        params={"lang": "bn"},
        json={"title": "   "},
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "body.title"


# -- Describing a file --------------------------------------------------------


def test_a_files_wording_is_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    media = upload(client, headers, title="QA Logo", caption="Our mark")

    bengali = client.patch(
        f"{API}/media/{media['id']}",
        params={"lang": "bn"},
        json={"title": "লোগো", "alt_text": "আমাদের চিহ্ন"},
        headers=headers,
    )
    assert bengali.status_code == 200, bengali.text
    assert bengali.json()["data"]["title"] == "লোগো"
    assert bengali.json()["data"]["media_type_label"] == "ছবি"
    # A caption not given in Bengali reads in English.
    assert bengali.json()["data"]["caption"] == "Our mark"

    english = client.get(f"{API}/media/{media['id']}", headers=headers)
    assert english.json()["data"]["title"] == "QA Logo"
    assert english.json()["data"]["alt_text"] is None

    renamed = client.patch(
        f"{API}/media/{media['id']}", json={"title": "QA Mark"}, headers=headers
    )
    assert renamed.json()["data"]["title"] == "QA Mark"
    again = client.get(
        f"{API}/media/{media['id']}", params={"lang": "bn"}, headers=headers
    )
    assert again.json()["data"]["title"] == "লোগো"


# -- The trash ----------------------------------------------------------------


def test_a_file_in_use_waits_until_nothing_shows_it(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    media = upload(client, headers)
    gallery = client.post(
        f"{API}/galleries",
        json={"name": f"QA Gal {uuid.uuid4().hex[:8]}", "media_ids": [media["id"]]},
        headers=headers,
    ).json()["data"]

    usage = client.get(
        f"{API}/media/{media['id']}/usage", params={"lang": "bn"}, headers=headers
    )
    assert usage.status_code == 200
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"], use["slug"]) == (
        "gallery_item",
        gallery["id"],
        gallery["slug"],
    )
    assert use["kind_label"] == "গ্যালারির ফাইল"

    refused = client.delete(f"{API}/media/{media['id']}", headers=headers)
    assert refused.status_code == 409
    assert "1 place" in refused.json()["message"]

    client.put(
        f"{API}/galleries/{gallery['id']}/items",
        json={"media_ids": []},
        headers=headers,
    )
    trashed = client.delete(f"{API}/media/{media['id']}", headers=headers)
    assert trashed.status_code == 200, trashed.text


def test_a_trashed_file_is_restored_or_deleted_for_good(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    media = upload(client, headers)
    search = media["file_name"][:11]

    not_yet = client.delete(f"{API}/media/{media['id']}/permanent", headers=headers)
    assert not_yet.status_code == 409

    assert (
        client.delete(f"{API}/media/{media['id']}", headers=headers).status_code == 200
    )
    assert client.get(f"{API}/media/{media['id']}", headers=headers).status_code == 404
    assert listed_ids(client, headers, search=search) == []
    assert listed_ids(client, headers, search=search, trashed=True) == [media["id"]]

    restored = client.post(f"{API}/media/{media['id']}/restore", headers=headers)
    assert restored.status_code == 200
    assert restored.json()["data"]["deleted_at"] is None
    assert listed_ids(client, headers, search=search) == [media["id"]]

    client.delete(f"{API}/media/{media['id']}", headers=headers)
    purged = client.delete(
        f"{API}/media/{media['id']}/permanent",
        params={"lang": "bn"},
        headers=headers,
    )
    assert purged.status_code == 200, purged.text
    assert listed_ids(client, headers, search=search, trashed=True) == []
    assert not stored_file(media["url"]).exists()
    assert client.get(media["url"]).status_code == 404


# -- Who may do what ----------------------------------------------------------


def test_an_editor_trashes_only_their_own_uploads(
    client: TestClient, auth_headers: Headers
) -> None:
    theirs = upload(client, auth_headers(ADMIN))
    own = upload(client, auth_headers(EDITOR))
    editor = auth_headers(EDITOR)

    # They see the whole library, but may delete only what they uploaded.
    assert client.get(f"{API}/media/{theirs['id']}", headers=editor).status_code == 200
    assert client.delete(f"{API}/media/{theirs['id']}", headers=editor).status_code == (
        404
    )
    assert client.delete(f"{API}/media/{own['id']}", headers=editor).status_code == 200


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_the_library_is_closed_to_roles_without_media_access(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(account)
    media = upload(client, auth_headers(ADMIN))

    assert client.get(f"{API}/media", headers=headers).status_code == 403
    assert client.get(f"{API}/media/{media['id']}", headers=headers).status_code == 403
    refused = client.post(
        f"{API}/media",
        params={"lang": "bn"},
        files={"file": (qa_file("logo.png"), PNG, "image/png")},
        headers=headers,
    )
    assert refused.status_code == 403
    assert refused.json()["error_code"] == "FORBIDDEN"
