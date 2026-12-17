"""Notifications: sending them, and reading what was sent to you.

Every notification a test sends has a title starting `qa-`, which the
cleanup removes with its labels and recipient rows. Tests that count a
recipient's notifications use a fresh account, so nothing another test
sent the demo accounts can change the count.
"""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    PASSWORD,
    SUPPORT,
    SUSPENDED,
    bearer,
    qa_file,
    remove_test_media,
    remove_test_notifications,
    sign_in,
    unique_email,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

NOTIFICATIONS = f"{API}/notifications"
MINE = f"{API}/my-notifications"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await remove_test_notifications(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def moment(**delta: float) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def account_id(client: TestClient, headers: dict) -> str:
    response = client.get(f"{API}/auth/me", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


def role_id(client: TestClient, headers: dict, slug: str) -> str:
    return client.get(f"{API}/roles/slug/{slug}", headers=headers).json()["data"]["id"]


def fresh_account(client: TestClient, admin: dict) -> tuple[str, dict]:
    """A new customer account nothing else has notified: its id and headers."""
    email = unique_email("notice")
    response = client.post(
        f"{API}/users",
        json={
            "first_name": "Quinn",
            "last_name": "Reader",
            "email": email,
            "password": PASSWORD,
            "status": "active",
            "role_ids": [role_id(client, admin, "customer")],
        },
        headers=admin,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"], bearer(sign_in(client, email))


def send(client: TestClient, headers: dict, lang: str | None = None, **extra) -> dict:
    """Send a notification, to particular accounts unless `extra` says
    otherwise."""
    payload = {
        "title": f"qa-{tag()} Notice",
        "short_message": "Something you should know.",
        "delivery_type": "user",
        **extra,
    }
    response = client.post(
        NOTIFICATIONS,
        json=payload,
        params={"lang": lang} if lang else None,
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def unread(client: TestClient, headers: dict) -> int:
    response = client.get(f"{MINE}/unread-count", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]["count"]


def my_ids(client: TestClient, headers: dict, **params) -> set[str]:
    response = client.get(MINE, params={"page_size": 100, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["data"]["items"]}


def statistics(client: TestClient, headers: dict, notification_id: str) -> dict:
    response = client.get(
        f"{NOTIFICATIONS}/{notification_id}/statistics", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


# -- Sending ----------------------------------------------------------------


def test_an_admin_sends_a_notification_to_chosen_accounts(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = account_id(client, auth_headers(CUSTOMER))
    support = account_id(client, auth_headers(SUPPORT))
    title = f"qa-{tag()} Maintenance"

    response = client.post(
        NOTIFICATIONS,
        json={
            "title": f"  {title} ",
            "short_message": " Offline on Sunday night. ",
            "delivery_type": "user",
            "target_ids": [customer, support, customer],
            "priority": "high",
        },
        headers=admin,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["message"] == "Notification sent to 2 recipient(s)."
    data = body["data"]
    assert data["title"] == title
    assert data["short_message"] == "Offline on Sunday night."
    # Without details, the short message stands in.
    assert data["details_content"] == "Offline on Sunday night."
    assert (data["notification_type"], data["type_label"]) == ("admin", "Announcement")
    assert (data["delivery_type"], data["delivery_label"]) == (
        "user",
        "Specific accounts",
    )
    assert (data["priority"], data["priority_label"]) == ("high", "High")
    assert data["target_ids"] == [customer, support]
    assert (data["total_recipients"], data["total_reads"]) == (2, 0)
    assert data["read_percentage"] == 0.0
    assert data["is_published"] and not data["is_scheduled"] and not data["is_expired"]
    assert data["author"]["id"] == account_id(client, admin)
    assert data["image_media"] is None


def test_a_notification_is_written_in_the_request_language(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = account_id(client, auth_headers(CUSTOMER))
    response = client.post(
        NOTIFICATIONS,
        params={"lang": "bn"},
        json={
            "title": f"qa-{tag()} নোটিশ",
            "short_message": "শুক্রবার অফিস বন্ধ।",
            "delivery_type": "user",
            "target_ids": [customer],
        },
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["message"] == "নোটিফিকেশনটি 1 জন প্রাপকের কাছে পাঠানো হয়েছে।"
    assert body["data"]["short_message"] == "শুক্রবার অফিস বন্ধ।"
    assert body["data"]["type_label"] == "ঘোষণা"
    assert body["data"]["delivery_label"] == "নির্দিষ্ট অ্যাকাউন্ট"


def test_a_role_notification_reaches_the_roles_holders(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)

    created = send(
        client,
        admin,
        delivery_type="role",
        target_ids=[role_id(client, admin, "support")],
    )

    assert created["delivery_label"] == "Roles"
    assert created["total_recipients"] >= 1
    opened = client.get(f"{MINE}/{created['id']}", headers=auth_headers(SUPPORT))
    assert opened.status_code == 200, opened.text
    stranger = client.get(f"{MINE}/{created['id']}", headers=auth_headers(CUSTOMER))
    assert stranger.status_code == 404


async def test_a_global_notification_reaches_every_active_account(
    client: TestClient, auth_headers: Headers, session: AsyncSession
) -> None:
    created = send(client, auth_headers(ADMIN), delivery_type="global")

    active = await session.scalar(
        text(
            "SELECT count(*) FROM users WHERE status = 'active' AND deleted_at IS NULL"
        )
    )
    suspended = await session.scalar(
        text("""
            SELECT count(*) FROM notification_recipients r
            JOIN users u ON u.id = r.user_id
            WHERE r.notification_id = :id AND u.email = :email
            """),
        {"id": created["id"], "email": SUSPENDED},
    )
    assert created["total_recipients"] == active
    assert created["delivery_label"] == "Everyone"
    assert suspended == 0


def test_a_notification_shows_a_library_picture(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    upload = client.post(
        f"{API}/media",
        files={"file": (qa_file("notice.png"), png(8, 8), "image/png")},
        headers=admin,
    )
    assert upload.status_code == 201, upload.text
    photo = upload.json()["data"]
    customer = auth_headers(CUSTOMER)

    created = send(
        client,
        admin,
        target_ids=[account_id(client, customer)],
        image_media_id=photo["id"],
    )

    assert created["image_media"]["id"] == photo["id"]
    mine = client.get(f"{MINE}/{created['id']}", headers=customer).json()["data"]
    assert mine["image"]["url"] == photo["url"]
    usage = client.get(
        f"{API}/media/{photo['id']}/usage", params={"lang": "bn"}, headers=admin
    )
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"], use["slug"]) == (
        "notification_image",
        created["id"],
        None,
    )
    assert use["kind_label"] == "নোটিফিকেশনের ছবি"
    assert client.delete(f"{API}/media/{photo['id']}", headers=admin).status_code == (
        409
    )


@pytest.mark.parametrize(
    ("changes", "status", "message"),
    [
        (
            {"delivery_type": "role"},
            422,
            "Delivery to 'Roles' needs at least one id in target_ids.",
        ),
        (
            {"delivery_type": "global", "target_ids": [str(uuid.uuid4())]},
            422,
            "A notification for everyone takes no target_ids.",
        ),
        (
            {"publish_at": moment(days=2), "expires_at": moment(days=1)},
            422,
            "The expiry must come after the publication time.",
        ),
        ({"title": "   "}, 422, None),
        ({"priority": "loud"}, 422, None),
        ({"image_media_id": "00000000-0000-0000-0000-000000000001"}, 400, None),
    ],
)
def test_a_notification_is_checked_before_it_is_sent(
    client: TestClient,
    auth_headers: Headers,
    changes: dict,
    status: int,
    message: str | None,
) -> None:
    payload = {
        "title": f"qa-{tag()} Refused",
        "short_message": "Never sent.",
        "delivery_type": "user",
        "target_ids": [account_id(client, auth_headers(CUSTOMER))],
        **changes,
    }
    if changes.get("delivery_type"):
        payload["target_ids"] = changes.get("target_ids", [])

    response = client.post(NOTIFICATIONS, json=payload, headers=auth_headers(ADMIN))

    assert response.status_code == status, response.text
    if message:
        assert response.json()["message"] == message


def test_an_unknown_target_is_refused_by_id(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    missing = str(uuid.uuid4())
    customer = account_id(client, auth_headers(CUSTOMER))

    to_account = client.post(
        NOTIFICATIONS,
        json={
            "title": f"qa-{tag()} Refused",
            "short_message": "Never sent.",
            "delivery_type": "user",
            "target_ids": [customer, missing],
        },
        headers=admin,
    )
    to_role = client.post(
        NOTIFICATIONS,
        params={"lang": "bn"},
        json={
            "title": f"qa-{tag()} Refused",
            "short_message": "Never sent.",
            "delivery_type": "role",
            "target_ids": [missing],
        },
        headers=admin,
    )

    assert to_account.status_code == 404
    assert to_account.json()["message"] == f"No such account: {missing}."
    assert to_role.status_code == 404
    assert to_role.json()["message"] == f"এমন কোনো রোল নেই: {missing}।"


# -- Reading and measuring ---------------------------------------------------


def test_notifications_are_listed_and_filtered(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = account_id(client, auth_headers(CUSTOMER))
    marker = tag()
    urgent = send(
        client,
        admin,
        title=f"qa-{marker} urgent",
        target_ids=[customer],
        priority="urgent",
    )
    quiet = send(
        client,
        admin,
        title=f"qa-{marker} quiet",
        target_ids=[customer],
        priority="low",
        is_active=False,
    )

    def ids(**params) -> set[str]:
        response = client.get(
            NOTIFICATIONS, params={"search": marker, **params}, headers=admin
        )
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["data"]["items"]}

    both = {urgent["id"], quiet["id"]}
    assert ids() == both
    assert ids(priority="urgent") == {urgent["id"]}
    assert ids(is_active=False) == {quiet["id"]}
    assert ids(delivery_type="user", notification_type="admin") == both
    assert ids(delivery_type="global") == set()
    assert ids(notification_type="system") == set()
    assert ids(created_by=account_id(client, admin)) == both
    assert ids(date_from=moment(hours=-1), date_to=moment(hours=1)) == both
    assert ids(date_from=moment(hours=1)) == set()

    translated = client.get(
        NOTIFICATIONS,
        params={"search": marker, "priority": "urgent", "lang": "bn"},
        headers=admin,
    ).json()
    assert translated["message"] == "নোটিফিকেশনগুলো আনা হয়েছে।"
    (item,) = translated["data"]["items"]
    assert (item["priority_label"], item["type_label"]) == ("জরুরি", "ঘোষণা")
    assert client.get(
        NOTIFICATIONS, params={"priority": "loud"}, headers=admin
    ).status_code == (422)


def test_a_notification_shows_who_received_and_read_it(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = auth_headers(CUSTOMER)
    created = send(
        client,
        admin,
        target_ids=[
            account_id(client, customer),
            account_id(client, auth_headers(SUPPORT)),
        ],
    )
    path = f"{NOTIFICATIONS}/{created['id']}"
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 200

    detail = client.get(path, headers=admin)

    assert detail.status_code == 200, detail.text
    assert detail.json()["message"] == "Notification fetched."
    expected = {
        "total_recipients": 2,
        "total_reads": 1,
        "total_unread": 1,
        "total_detail_views": 1,
        "unique_detail_viewers": 1,
        "total_archived": 0,
        "read_percentage": 50.0,
        "detail_view_percentage": 50.0,
    }
    assert detail.json()["data"]["statistics"] == expected
    assert detail.json()["data"]["notification"]["read_percentage"] == 50.0
    assert statistics(client, admin, created["id"]) == expected
    in_bn = client.get(f"{path}/statistics", params={"lang": "bn"}, headers=admin)
    assert in_bn.json()["message"] == "নোটিফিকেশনের পরিসংখ্যান আনা হয়েছে।"

    everyone = client.get(f"{path}/recipients", headers=admin)
    readers = client.get(f"{path}/recipients", params={"is_read": True}, headers=admin)
    assert everyone.status_code == 200, everyone.text
    assert everyone.json()["message"] == "Recipients fetched."
    assert len(everyone.json()["data"]["items"]) == 2
    (reader,) = readers.json()["data"]["items"]
    assert reader["user"]["email"] == CUSTOMER
    assert (reader["is_read"], reader["details_view_count"]) == (True, 1)

    missing = client.get(f"{NOTIFICATIONS}/{uuid.uuid4()}", headers=admin)
    assert missing.status_code == 404
    assert missing.json()["message"] == "Notification not found."
    assert client.get(f"{NOTIFICATIONS}/not-an-id", headers=admin).status_code == 422
    assert client.get(
        f"{path}/recipients", params={"is_read": "maybe"}, headers=admin
    ).status_code == (422)


def test_each_action_needs_its_permission(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    created = send(
        client, admin, target_ids=[account_id(client, auth_headers(CUSTOMER))]
    )
    path = f"{NOTIFICATIONS}/{created['id']}"
    support, editor, customer = (
        auth_headers(SUPPORT),
        auth_headers(EDITOR),
        auth_headers(CUSTOMER),
    )

    # Support reads what was announced, and changes nothing.
    assert client.get(path, headers=support).status_code == 200
    payload = {"title": "qa-no", "short_message": "No.", "delivery_type": "global"}
    assert client.post(NOTIFICATIONS, json=payload, headers=support).status_code == 403
    assert (
        client.patch(path, json={"priority": "low"}, headers=support).status_code == 403
    )
    assert client.delete(path, headers=support).status_code == 403
    assert client.post(f"{path}/restore", headers=support).status_code == 403
    # Neither the content editor nor a customer sees the screen at all.
    for reader in (editor, customer):
        for route in (NOTIFICATIONS, path, f"{path}/statistics", f"{path}/recipients"):
            assert client.get(route, headers=reader).status_code == 403, route


# -- Changing ---------------------------------------------------------------


def test_a_scheduled_notification_can_be_rewritten(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer, support = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    created = send(
        client,
        admin,
        target_ids=[account_id(client, customer)],
        publish_at=moment(days=1),
    )
    path = f"{NOTIFICATIONS}/{created['id']}"
    assert created["is_scheduled"] and not created["is_published"]
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 404

    title = f"qa-{tag()} Rewritten"
    response = client.patch(
        path,
        json={
            "title": title,
            "details_content": "<p>More.</p>",
            "target_ids": [account_id(client, support)],
        },
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Notification updated."
    data = response.json()["data"]
    assert (data["title"], data["details_content"]) == (title, "<p>More.</p>")
    assert data["target_ids"] == [account_id(client, support)]
    assert data["total_recipients"] == 1
    recipients = client.get(f"{path}/recipients", headers=admin).json()["data"]
    assert [item["user"]["email"] for item in recipients["items"]] == [SUPPORT]

    published = client.patch(path, json={"publish_at": None}, headers=admin)
    assert published.json()["data"]["is_published"]
    assert client.get(f"{MINE}/{created['id']}", headers=support).status_code == 200
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 404


def test_a_published_notification_keeps_its_wording_and_audience(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = auth_headers(CUSTOMER)
    created = send(client, admin, target_ids=[account_id(client, customer)])
    path = f"{NOTIFICATIONS}/{created['id']}"

    reworded = client.patch(path, json={"title": f"qa-{tag()} New"}, headers=admin)
    retargeted = client.patch(
        path,
        json={"target_ids": [account_id(client, auth_headers(SUPPORT))]},
        headers=admin,
    )
    resent = client.patch(
        path,
        json={"title": created["title"], "target_ids": created["target_ids"]},
        headers=admin,
    )
    reranked = client.patch(
        path, json={"priority": "urgent", "expires_at": moment(days=7)}, headers=admin
    )

    assert reworded.status_code == 400
    assert reworded.json()["message"].startswith(
        "A published notification cannot change title."
    )
    assert retargeted.status_code == 400
    assert retargeted.json()["message"] == (
        "A published notification's audience cannot change."
    )
    assert resent.status_code == 200, resent.text
    assert reranked.status_code == 200, reranked.text
    assert reranked.json()["data"]["priority"] == "urgent"

    switched_off = client.patch(path, json={"is_active": False}, headers=admin)
    assert switched_off.status_code == 200
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 404


def test_a_published_notification_is_translated_once_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = auth_headers(CUSTOMER)
    created = send(
        client,
        admin,
        target_ids=[account_id(client, customer)],
        short_message="Closed on Friday.",
    )
    path = f"{NOTIFICATIONS}/{created['id']}"

    translated = client.patch(
        path,
        params={"lang": "bn"},
        json={"title": "qa ছুটি", "short_message": "শুক্রবার বন্ধ।"},
        headers=admin,
    )

    assert translated.status_code == 200, translated.text
    assert translated.json()["message"] == "নোটিফিকেশনটি হালনাগাদ হয়েছে।"
    assert translated.json()["data"]["title"] == "qa ছুটি"
    in_en = client.get(path, headers=admin).json()["data"]["notification"]
    assert (in_en["title"], in_en["short_message"]) == (
        created["title"],
        "Closed on Friday.",
    )
    mine = client.get(
        f"{MINE}/{created['id']}", params={"lang": "bn"}, headers=customer
    ).json()
    assert mine["message"] == "আপনার নোটিফিকেশনটি আনা হয়েছে।"
    assert (mine["data"]["title"], mine["data"]["short_message"]) == (
        "qa ছুটি",
        "শুক্রবার বন্ধ।",
    )

    again = client.patch(
        path, params={"lang": "bn"}, json={"title": "qa অন্য"}, headers=admin
    )
    assert again.status_code == 400


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "   "},
        {"priority": "loud"},
        {"target_ids": ["not-an-id"]},
        {"expires_at": moment(hours=1)},
    ],
)
def test_an_update_is_checked(
    client: TestClient, auth_headers: Headers, changes: dict
) -> None:
    admin = auth_headers(ADMIN)
    created = send(
        client,
        admin,
        target_ids=[account_id(client, auth_headers(CUSTOMER))],
        publish_at=moment(days=1),
    )

    response = client.patch(
        f"{NOTIFICATIONS}/{created['id']}", json=changes, headers=admin
    )

    assert response.status_code == 422, response.text


def test_a_withdrawn_notification_leaves_every_list_until_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    customer = auth_headers(CUSTOMER)
    created = send(client, admin, target_ids=[account_id(client, customer)])
    path = f"{NOTIFICATIONS}/{created['id']}"

    withdrawn = client.delete(path, params={"lang": "bn"}, headers=admin)

    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["message"] == "নোটিফিকেশনটি প্রত্যাহার করা হয়েছে।"
    assert client.get(path, headers=admin).status_code == 404
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 404

    restored = client.post(f"{path}/restore", headers=admin)

    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "Notification restored."
    assert restored.json()["data"]["deleted_at"] is None
    assert client.get(f"{MINE}/{created['id']}", headers=customer).status_code == 200
    assert client.delete(f"{NOTIFICATIONS}/nope", headers=admin).status_code == 422
    unknown = client.post(f"{NOTIFICATIONS}/{uuid.uuid4()}/restore", headers=admin)
    assert unknown.status_code == 404


# -- What was sent to you ----------------------------------------------------


def test_a_recipient_reads_a_notification(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    user_id, headers = fresh_account(client, admin)
    created = send(
        client, admin, target_ids=[user_id], details_content="<p>The details.</p>"
    )
    assert unread(client, headers) == 1

    listed = client.get(MINE, params={"lang": "bn"}, headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["message"] == "আপনার নোটিফিকেশনগুলো আনা হয়েছে।"
    (item,) = listed.json()["data"]["items"]
    assert (item["id"], item["title"], item["is_read"]) == (
        created["id"],
        created["title"],
        False,
    )
    assert item["type_label"] == "ঘোষণা"
    assert "details_content" not in item

    preview = client.get(
        f"{MINE}/{created['id']}", params={"details_view": False}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert (data["is_read"], data["read_count"], data["details_viewed"]) == (
        True,
        1,
        False,
    )
    assert data["details_content"] == "<p>The details.</p>"
    assert unread(client, headers) == 0

    opened = client.get(f"{MINE}/{created['id']}", headers=headers).json()["data"]
    assert (opened["read_count"], opened["details_view_count"]) == (2, 1)
    assert opened["details_viewed"] is True
    # A second reading is not a second reader.
    reach = statistics(client, admin, created["id"])
    assert (reach["total_reads"], reach["total_detail_views"]) == (1, 1)

    count = client.get(f"{MINE}/unread-count", params={"lang": "bn"}, headers=headers)
    assert count.json()["message"] == "অপঠিত নোটিফিকেশনের সংখ্যা আনা হয়েছে।"


def test_a_recipient_marks_notifications_read(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    user_id, headers = fresh_account(client, admin)
    first, *_ = [send(client, admin, target_ids=[user_id]) for _ in range(3)]
    assert unread(client, headers) == 3

    marked = client.post(f"{MINE}/{first['id']}/mark-read", headers=headers)

    assert marked.status_code == 200, marked.text
    assert marked.json()["message"] == "Notification marked read."
    assert (marked.json()["data"]["is_read"], marked.json()["data"]["read_count"]) == (
        True,
        1,
    )
    again = client.post(
        f"{MINE}/{first['id']}/mark-read", params={"lang": "bn"}, headers=headers
    )
    assert again.json()["message"] == "নোটিফিকেশনটি পঠিত হিসেবে চিহ্নিত করা হয়েছে।"
    assert again.json()["data"]["read_count"] == 2
    assert statistics(client, admin, first["id"])["total_reads"] == 1

    everything = client.post(f"{MINE}/mark-all-read", headers=headers)

    assert everything.status_code == 200, everything.text
    assert everything.json()["data"] == {"marked": 2}
    assert everything.json()["message"] == "2 notification(s) marked read."
    assert unread(client, headers) == 0
    nothing_left = client.post(
        f"{MINE}/mark-all-read", params={"lang": "bn"}, headers=headers
    )
    assert nothing_left.json()["data"] == {"marked": 0}
    assert nothing_left.json()["message"] == (
        "0টি নোটিফিকেশন পঠিত হিসেবে চিহ্নিত করা হয়েছে।"
    )


def test_a_recipient_archives_and_unarchives_a_notification(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    user_id, headers = fresh_account(client, admin)
    created = send(client, admin, target_ids=[user_id])

    archived = client.post(f"{MINE}/{created['id']}/archive", headers=headers)

    assert archived.status_code == 200, archived.text
    assert archived.json()["message"] == "Notification archived."
    assert archived.json()["data"]["is_archived"] is True
    assert archived.json()["data"]["archived_at"] is not None
    assert my_ids(client, headers) == set()
    assert my_ids(client, headers, is_archived=True) == {created["id"]}
    assert unread(client, headers) == 0

    restored = client.post(
        f"{MINE}/{created['id']}/unarchive", params={"lang": "bn"}, headers=headers
    )

    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "নোটিফিকেশনটি আর্কাইভ থেকে ফিরিয়ে আনা হয়েছে।"
    assert restored.json()["data"]["is_archived"] is False
    assert my_ids(client, headers) == {created["id"]}
    # Unarchiving what is not archived changes nothing.
    twice = client.post(f"{MINE}/{created['id']}/unarchive", headers=headers)
    assert twice.status_code == 200


def test_an_expired_notification_is_listed_only_on_request(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    user_id, headers = fresh_account(client, admin)
    created = send(client, admin, target_ids=[user_id], expires_at=moment(hours=-1))

    assert created["is_expired"]
    assert my_ids(client, headers) == set()
    assert my_ids(client, headers, include_expired=True) == {created["id"]}
    assert unread(client, headers) == 0
    # Still the recipient's own history: it opens.
    assert client.get(f"{MINE}/{created['id']}", headers=headers).status_code == 200


def test_someone_elses_notification_is_not_found(
    client: TestClient, auth_headers: Headers
) -> None:
    created = send(
        client,
        auth_headers(ADMIN),
        target_ids=[account_id(client, auth_headers(CUSTOMER))],
    )
    support = auth_headers(SUPPORT)

    for method, path in (
        ("GET", f"{MINE}/{created['id']}"),
        ("POST", f"{MINE}/{created['id']}/mark-read"),
        ("POST", f"{MINE}/{created['id']}/archive"),
        ("POST", f"{MINE}/{created['id']}/unarchive"),
    ):
        response = client.request(method, path, headers=support)
        assert response.status_code == 404, path
        assert response.json()["message"] == "Notification not found."


def test_your_notifications_need_a_signed_in_and_well_formed_request(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)

    assert client.get(MINE).status_code == 401
    assert client.get(f"{MINE}/unread-count").status_code == 401
    assert client.post(f"{MINE}/mark-all-read").status_code == 401
    assert client.get(
        MINE, params={"is_read": "maybe"}, headers=customer
    ).status_code == (422)
    assert client.get(
        MINE, params={"page_size": 10_000}, headers=customer
    ).status_code == (422)
    assert client.get(f"{MINE}/not-an-id", headers=customer).status_code == 422
    for action in ("mark-read", "archive", "unarchive"):
        response = client.post(f"{MINE}/not-an-id/{action}", headers=customer)
        assert response.status_code == 422, action
