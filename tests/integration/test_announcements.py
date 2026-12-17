"""Announcements: managing them, and what the website shows each caller.

Every announcement a test writes has a title starting `qa-`, which the
cleanup removes with its labels and audience. Activating one switches off
whatever held its placement for the same audience, so the tests that read
the website activate their own announcements first and look only at the
placements they set.
"""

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
    remove_test_announcements,
    remove_test_media,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

ANNOUNCEMENTS = f"{API}/announcements"
PUBLIC = f"{API}/public/announcements"
BN = {"lang": "bn"}


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await remove_test_announcements(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def role_id(client: TestClient, headers: dict, slug: str) -> str:
    return client.get(f"{API}/roles/slug/{slug}", headers=headers).json()["data"]["id"]


def announce(client: TestClient, headers: dict, **extra) -> dict:
    """Write an announcement for guests in the header unless `extra` says
    otherwise."""
    payload = {
        "title": f"qa-{tag()} Offer",
        "placement": "header",
        "content": "Twenty percent off this week.",
        "for_guests": True,
        **extra,
    }
    response = client.post(ANNOUNCEMENTS, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def read(client: TestClient, headers: dict, announcement_id: str, **params) -> dict:
    response = client.get(
        f"{ANNOUNCEMENTS}/{announcement_id}", params=params, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def upload(client: TestClient, headers: dict, name: str) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), png(16, 16), "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


# -- Writing and reading ----------------------------------------------------


def test_an_announcement_is_created_read_and_listed(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    customer = role_id(client, auth_headers(ADMIN), "customer")
    title = f"qa-{tag()} Spring offer"

    created = client.post(
        ANNOUNCEMENTS,
        json={
            "title": f"  {title} ",
            "placement": "popup",
            "content": "Twenty percent off.",
            "button_text": "Shop",
            "button_link": "/shop",
            "for_guests": False,
            "role_ids": [customer, customer],
        },
        headers=headers,
    )

    assert created.status_code == 201, created.text
    assert created.json()["message"] == "Announcement created."
    data = created.json()["data"]
    assert data["title"] == title
    assert (data["placement"], data["placement_label"]) == ("popup", "Popup")
    assert (data["content_type"], data["content_type_label"]) == ("text", "Text")
    assert data["is_active"] is False
    assert data["activated_at"] is None
    assert [role["slug"] for role in data["roles"]] == ["customer"]
    assert data["created_by"] is not None

    fetched = client.get(f"{ANNOUNCEMENTS}/{data['id']}", params=BN, headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "ঘোষণাটি আনা হয়েছে।"
    assert fetched.json()["data"]["placement_label"] == "পপআপ"

    listed = client.get(
        ANNOUNCEMENTS,
        params={
            "search": title,
            "placement": "popup",
            "content_type": "text",
            "is_active": False,
            "for_guests": False,
            "lang": "bn",
        },
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["message"] == "ঘোষণাগুলো আনা হয়েছে।"
    assert [item["id"] for item in listed.json()["data"]["items"]] == [data["id"]]
    elsewhere = client.get(
        ANNOUNCEMENTS, params={"search": title, "placement": "footer"}, headers=headers
    )
    assert elsewhere.json()["data"]["items"] == []


def test_an_announcement_written_in_bengali_reads_in_bengali(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = client.post(
        ANNOUNCEMENTS,
        json={
            "title": f"qa-{tag()} বসন্তের অফার",
            "placement": "footer",
            "content": "এই সপ্তাহে বিশ শতাংশ ছাড়।",
            "for_guests": True,
        },
        params=BN,
        headers=headers,
    )

    assert created.status_code == 201, created.text
    assert created.json()["message"] == "ঘোষণাটি তৈরি হয়েছে।"
    data = created.json()["data"]
    assert data["content"] == "এই সপ্তাহে বিশ শতাংশ ছাড়।"
    # Nothing written in English yet: the first language's text stands in.
    assert read(client, headers, data["id"])["content"] == data["content"]


@pytest.mark.parametrize(
    ("payload", "fields"),
    [
        ({"for_guests": False}, ["role_ids"]),
        ({"button_text": "Shop"}, ["button_link"]),
        ({"button_link": "/shop"}, ["button_text"]),
        ({"is_active": True, "content": None}, ["content"]),
        ({"is_active": True, "content_type": "image"}, ["image_media_id"]),
    ],
)
def test_an_announcement_that_cannot_work_is_refused(
    client: TestClient, auth_headers: Headers, payload: dict, fields: list
) -> None:
    body = {
        "title": f"qa-{tag()} Broken",
        "placement": "header",
        "content": "Words.",
        "for_guests": True,
        **payload,
    }

    response = client.post(ANNOUNCEMENTS, json=body, headers=auth_headers(EDITOR))

    assert response.status_code == 422, response.text
    assert response.json()["message"] == "The announcement can't be saved like this."
    assert [error["field"] for error in response.json()["errors"]] == fields


def test_refusals_are_in_the_readers_language(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.post(
        ANNOUNCEMENTS,
        json={"title": f"qa-{tag()}", "placement": "header", "for_guests": False},
        params=BN,
        headers=auth_headers(EDITOR),
    )

    assert response.status_code == 422
    assert response.json()["message"] == "ঘোষণাটি এভাবে সংরক্ষণ করা যাবে না।"
    assert response.json()["errors"][0]["message"] == (
        "দর্শক বেছে নিন: অতিথি, অথবা অন্তত একটি রোল।"
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"button_text": "Click", "button_link": "javascript:alert(1)"},
        {"placement": "sidebar"},
        {"title": "   "},
        {"role_ids": ["not-an-id"]},
    ],
)
def test_a_malformed_payload_is_refused(
    client: TestClient, auth_headers: Headers, payload: dict
) -> None:
    body = {"title": f"qa-{tag()}", "placement": "header", "for_guests": True}

    response = client.post(
        ANNOUNCEMENTS, json=body | payload, headers=auth_headers(EDITOR)
    )

    assert response.status_code == 422, response.text


def test_an_unknown_role_is_refused(client: TestClient, auth_headers: Headers) -> None:
    unknown = str(uuid.uuid4())

    response = client.post(
        ANNOUNCEMENTS,
        json={"title": f"qa-{tag()}", "placement": "header", "role_ids": [unknown]},
        headers=auth_headers(EDITOR),
    )

    assert response.status_code == 422
    assert unknown in response.json()["message"]
    assert response.json()["errors"][0]["field"] == "role_ids.0"


def test_an_update_changes_only_what_is_sent(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    support = role_id(client, auth_headers(ADMIN), "support")
    announcement = announce(client, headers, button_text="Shop", button_link="/shop")

    renamed = client.patch(
        f"{ANNOUNCEMENTS}/{announcement['id']}",
        json={"title": "  বসন্তের অফার ", "role_ids": [support]},
        params=BN,
        headers=headers,
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["message"] == "ঘোষণাটি হালনাগাদ হয়েছে।"
    assert renamed.json()["data"]["title"] == "বসন্তের অফার"
    assert [role["slug"] for role in renamed.json()["data"]["roles"]] == ["support"]
    # Written in Bengali: English readers keep the English title.
    assert read(client, headers, announcement["id"])["title"] == announcement["title"]

    emptied = client.patch(
        f"{ANNOUNCEMENTS}/{announcement['id']}",
        json={"button_text": None, "button_link": None},
        headers=headers,
    )
    assert emptied.status_code == 200, emptied.text
    assert emptied.json()["data"]["button_text"] is None
    in_bengali = read(client, headers, announcement["id"], lang="bn")
    assert in_bengali["button_text"] is None

    half_a_button = client.patch(
        f"{ANNOUNCEMENTS}/{announcement['id']}",
        json={"button_text": "Shop"},
        headers=headers,
    )
    assert half_a_button.status_code == 422
    bad_id = client.patch(f"{ANNOUNCEMENTS}/not-an-id", json={}, headers=headers)
    assert bad_id.status_code == 422


# -- Switching on and off ---------------------------------------------------


def test_activating_one_switches_off_what_held_its_placement(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    first = announce(client, headers, is_active=True)
    assert first["is_active"] is True
    assert first["activated_at"] is not None

    second = announce(client, headers, is_active=True)
    assert read(client, headers, first["id"])["is_active"] is False

    activated = client.post(
        f"{ANNOUNCEMENTS}/{first['id']}/activate", params=BN, headers=headers
    )
    assert activated.status_code == 200, activated.text
    assert activated.json()["message"] == "ঘোষণাটি চালু করা হয়েছে।"
    assert read(client, headers, second["id"])["is_active"] is False

    again = client.post(f"{ANNOUNCEMENTS}/{first['id']}/activate", headers=headers)
    assert again.status_code == 409
    assert again.json()["message"] == f"'{first['title']}' is already active."

    deactivated = client.post(
        f"{ANNOUNCEMENTS}/{first['id']}/deactivate", params=BN, headers=headers
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["message"] == "ঘোষণাটি বন্ধ করা হয়েছে।"
    assert deactivated.json()["data"]["is_active"] is False

    twice = client.post(
        f"{ANNOUNCEMENTS}/{first['id']}/deactivate", params=BN, headers=headers
    )
    assert twice.status_code == 409
    assert twice.json()["message"] == f"'{first['title']}' চালু নেই।"


def test_announcements_for_different_audiences_share_a_placement(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    customer = role_id(client, auth_headers(ADMIN), "customer")
    for_guests = announce(client, headers, is_active=True)

    announce(client, headers, for_guests=False, role_ids=[customer], is_active=True)

    assert read(client, headers, for_guests["id"])["is_active"] is True


def test_an_announcement_without_content_cannot_be_activated(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    announcement = announce(client, headers, content_type="image", content=None)

    response = client.post(
        f"{ANNOUNCEMENTS}/{announcement['id']}/activate", headers=headers
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "image_media_id"
    bad_id = client.post(f"{ANNOUNCEMENTS}/not-an-id/activate", headers=headers)
    assert bad_id.status_code == 422
    bad_id = client.post(f"{ANNOUNCEMENTS}/not-an-id/deactivate", headers=headers)
    assert bad_id.status_code == 422


# -- The image --------------------------------------------------------------


def test_an_image_is_uploaded_chosen_and_removed(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    announcement = announce(client, headers, content_type="image", content=None)
    url = f"{ANNOUNCEMENTS}/{announcement['id']}/image"

    uploaded = client.post(
        url,
        files={"file": (qa_file("banner.png"), png(16, 16), "image/png")},
        params=BN,
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["message"] == "ঘোষণার ছবি হালনাগাদ হয়েছে।"
    first_image = uploaded.json()["data"]["image_media"]
    assert first_image is not None

    photo = upload(client, headers, "photo.png")
    chosen = client.put(url, json={"media_id": photo["id"]}, headers=headers)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["data"]["image_media_id"] == photo["id"]
    unchanged = client.put(url, json={"media_id": photo["id"]}, headers=headers)
    assert unchanged.status_code == 200

    # A live announcement keeps its file in use.
    usage = client.get(f"{API}/media/{photo['id']}/usage", params=BN, headers=headers)
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"]) == ("announcement_image", announcement["id"])
    assert use["kind_label"] == "ঘোষণার ছবি"
    in_use = client.delete(f"{API}/media/{photo['id']}", headers=headers)
    assert in_use.status_code == 409

    activated = client.post(
        f"{ANNOUNCEMENTS}/{announcement['id']}/activate", headers=headers
    )
    assert activated.status_code == 200, activated.text
    shown = client.delete(url, params=BN, headers=headers)
    assert shown.status_code == 409
    assert announcement["title"] in shown.json()["message"]

    client.post(f"{ANNOUNCEMENTS}/{announcement['id']}/deactivate", headers=headers)
    cleared = client.delete(url, params=BN, headers=headers)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["message"] == "ঘোষণার ছবি সরানো হয়েছে।"
    assert cleared.json()["data"]["image_media"] is None


def test_an_image_must_be_a_library_image(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    announcement = announce(client, headers)
    url = f"{ANNOUNCEMENTS}/{announcement['id']}/image"

    unknown = client.put(url, json={"media_id": str(uuid.uuid4())}, headers=headers)
    assert unknown.status_code in (400, 404, 422), unknown.text
    malformed = client.put(url, json={"media_id": "x"}, headers=headers)
    assert malformed.status_code == 422
    no_file = client.post(url, headers=headers)
    assert no_file.status_code == 422
    not_an_image = client.post(
        url,
        files={"file": (qa_file("notes.txt"), b"plain words", "text/plain")},
        headers=headers,
    )
    assert not_an_image.status_code in (400, 415, 422), not_an_image.text
    bad_id = client.delete(f"{ANNOUNCEMENTS}/not-an-id/image", headers=headers)
    assert bad_id.status_code == 422


# -- Delete and restore -----------------------------------------------------


def test_a_deleted_announcement_comes_back_switched_off(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    announcement = announce(client, headers, is_active=True)
    path = f"{ANNOUNCEMENTS}/{announcement['id']}"

    deleted = client.delete(path, params=BN, headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "ঘোষণাটি মুছে ফেলা হয়েছে।"
    assert client.get(path, headers=headers).status_code == 404
    listed = client.get(
        ANNOUNCEMENTS,
        params={"search": announcement["title"], "include_deleted": True},
        headers=headers,
    )
    assert [item["id"] for item in listed.json()["data"]["items"]] == [
        announcement["id"]
    ]

    restored = client.post(f"{path}/restore", params=BN, headers=headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "ঘোষণাটি পুনরুদ্ধার করা হয়েছে।"
    assert restored.json()["data"]["deleted_at"] is None
    assert restored.json()["data"]["is_active"] is False

    assert (
        client.delete(f"{ANNOUNCEMENTS}/not-an-id", headers=headers).status_code == 422
    )
    unknown = client.post(f"{ANNOUNCEMENTS}/{uuid.uuid4()}/restore", headers=headers)
    assert unknown.status_code == 404


# -- What the website shows -------------------------------------------------


def test_the_website_shows_guests_and_accounts_their_own(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    customer = role_id(client, auth_headers(ADMIN), "customer")
    for_guests = announce(client, headers, placement="popup", is_active=True)
    for_customers = announce(
        client,
        headers,
        placement="popup",
        for_guests=False,
        role_ids=[customer],
        is_active=True,
        button_text="Shop",
        button_link="/shop",
    )
    client.patch(
        f"{ANNOUNCEMENTS}/{for_customers['id']}",
        json={"title": "গ্রাহকদের অফার"},
        params=BN,
        headers=headers,
    )

    guest = client.get(PUBLIC)
    assert guest.status_code == 200, guest.text
    assert guest.json()["data"]["popup"]["id"] == for_guests["id"]
    shown = guest.json()["data"]["popup"]
    assert "roles" not in shown and "is_active" not in shown

    signed_in = client.get(PUBLIC, params=BN, headers=auth_headers(CUSTOMER))
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["message"] == "ঘোষণাগুলো আনা হয়েছে।"
    popup = signed_in.json()["data"]["popup"]
    assert popup["id"] == for_customers["id"]
    assert popup["title"] == "গ্রাহকদের অফার"
    assert popup["placement_label"] == "পপআপ"

    client.post(f"{ANNOUNCEMENTS}/{for_guests['id']}/deactivate", headers=headers)
    assert client.get(PUBLIC).json()["data"]["popup"] is None

    bad_token = client.get(PUBLIC, headers={"Authorization": "Bearer not-a-token"})
    assert bad_token.status_code == 401


# -- Who may do what --------------------------------------------------------


def test_customers_cannot_see_the_announcements_screen(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(CUSTOMER)
    some_id = uuid.uuid4()

    assert client.get(ANNOUNCEMENTS, headers=headers).status_code == 403
    response = client.get(f"{ANNOUNCEMENTS}/{some_id}", params=BN, headers=headers)
    assert response.status_code == 403


def test_support_reads_announcements_but_changes_none(
    client: TestClient, auth_headers: Headers
) -> None:
    announcement = announce(client, auth_headers(EDITOR))
    headers = auth_headers(SUPPORT)
    path = f"{ANNOUNCEMENTS}/{announcement['id']}"

    assert client.get(path, headers=headers).status_code == 200
    attempts = [
        ("POST", ANNOUNCEMENTS, {"json": {"title": "qa-x", "placement": "header"}}),
        ("PATCH", path, {"json": {"title": "qa-x"}}),
        ("POST", f"{path}/activate", {}),
        ("POST", f"{path}/deactivate", {}),
        ("POST", f"{path}/image", {}),
        ("PUT", f"{path}/image", {"json": {"media_id": str(uuid.uuid4())}}),
        ("DELETE", f"{path}/image", {}),
        ("DELETE", path, {}),
        ("POST", f"{path}/restore", {}),
    ]
    for method, url, extra in attempts:
        response = client.request(method, url, headers=headers, **extra)
        assert response.status_code == 403, (method, url, response.text)
