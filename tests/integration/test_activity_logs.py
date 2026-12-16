"""The activity log: written once, read back in the reader's language."""

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    PASSWORD,
    SUPPORT,
    bearer,
    unique_email,
)

Headers = Callable[[str], dict[str, str]]


def latest(client: TestClient, headers: dict, **filters) -> dict:
    response = client.get(
        f"{API}/activity-logs",
        params={
            "page_size": 1,
            "sort_by": "created_at",
            "sort_order": "desc",
            **filters,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    (item,) = response.json()["data"]["items"]
    return item


async def test_an_entry_is_stored_once_and_rendered_per_reader(
    client: TestClient, auth_headers: Headers, session: AsyncSession
) -> None:
    client.post(
        f"{API}/auth/login", json={"identifier": SUPPORT, "password": "wrong-password"}
    )
    headers = auth_headers(ADMIN)

    english = latest(client, headers, action="login_failed")
    bengali = latest(client, headers | {"Accept-Language": "bn"}, action="login_failed")

    assert english["id"] == bengali["id"]
    assert english["description"] == (
        f"Sign-in failed for '{SUPPORT}': wrong password."
    )
    assert bengali["description"] == f"'{SUPPORT}'-এর সাইন ইন ব্যর্থ: পাসওয়ার্ড ভুল।"
    assert (
        bengali["action_label"],
        bengali["module_label"],
        bengali["status_label"],
    ) == (
        "ব্যর্থ সাইন ইন",
        "প্রমাণীকরণ",
        "ব্যর্থ",
    )

    stored = await session.execute(
        text(
            "SELECT description, description_key, description_params "
            "FROM activity_logs WHERE id = :id"
        ),
        {"id": english["id"]},
    )
    description, key, params = stored.one()
    assert description == english["description"]  # default language, for SQL readers
    assert key == "activity.auth.login_wrong_password"
    assert params == {"identifier": SUPPORT}


def test_nested_labels_follow_the_reader(
    client: TestClient, auth_headers: Headers
) -> None:
    """Role names inside an entry are stored as keys, not as English."""
    headers = auth_headers(ADMIN)
    support = client.get(f"{API}/roles/slug/support", headers=headers).json()["data"]
    created = client.post(
        f"{API}/users",
        json={"first_name": "Log", "email": unique_email("log"), "password": PASSWORD},
        headers=headers,
    ).json()["data"]
    client.put(
        f"{API}/users/{created['id']}/roles",
        json={"role_ids": [support["id"]]},
        headers=headers,
    )

    english = latest(client, headers, action="role_assign", entity_id=created["id"])
    bengali = latest(
        client,
        headers | {"Accept-Language": "bn"},
        action="role_assign",
        entity_id=created["id"],
    )

    assert english["description"] == f"Set the roles of {created['email']}: Support."
    assert bengali["description"] == (
        f"{created['email']}-এর রোল নির্ধারণ করা হয়েছে: সাপোর্ট।"
    )


def test_a_customer_sees_only_their_own_activity(client: TestClient) -> None:
    token = client.post(
        f"{API}/auth/login", json={"identifier": CUSTOMER, "password": PASSWORD}
    ).json()["data"]
    headers = bearer(token["tokens"]["access_token"])
    me = token["user"]["id"]

    response = client.get(f"{API}/my-activity-logs", headers=headers)

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    assert items, "signing in should have been recorded"
    assert {item["user_id"] for item in items} == {me}


def test_the_full_log_is_for_staff(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(f"{API}/activity-logs", headers=auth_headers(CUSTOMER))

    assert response.status_code == 403
    assert response.json()["message"] == (
        "This action needs the 'activity_log.view' permission."
    )


def test_a_record_s_history_is_read_back_newest_first(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = client.post(
        f"{API}/users",
        json={"first_name": "Quinn", "email": unique_email(), "password": PASSWORD},
        headers=headers,
    )
    user_id = created.json()["data"]["id"]
    client.patch(
        f"{API}/users/{user_id}", json={"first_name": "Rowan"}, headers=headers
    )

    history = client.get(f"{API}/activity-logs/history/User/{user_id}", headers=headers)
    assert history.status_code == 200
    assert history.json()["message"] == "History fetched."
    entries = history.json()["data"]
    assert entries[0]["action"] == "update"
    assert "create" in {item["action"] for item in entries}

    entry = client.get(f"{API}/activity-logs/{entries[0]['id']}", headers=headers)
    assert entry.status_code == 200
    assert entry.json()["message"] == "Entry fetched."
    assert entry.json()["data"]["old_values"] == {"first_name": "Quinn"}
    assert entry.json()["data"]["new_values"] == {"first_name": "Rowan"}
