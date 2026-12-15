"""User management: creating accounts, roles, the rank rules, and details."""

from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.conftest import (
    ADMIN,
    API,
    CUSTOMER,
    PASSWORD,
    SUPER_ADMIN,
    SUPPORT,
    unique_email,
)

Headers = Callable[[str], dict[str, str]]


def role_id(client: TestClient, headers: dict, slug: str) -> str:
    return client.get(f"{API}/roles/slug/{slug}", headers=headers).json()["data"]["id"]


def create_user(client: TestClient, headers: dict, *slugs: str, **extra) -> dict:
    response = client.post(
        f"{API}/users",
        json={
            "first_name": "Quinn",
            "last_name": "Tester",
            "email": unique_email(),
            "password": PASSWORD,
            "status": "active",
            "role_ids": [role_id(client, headers, slug) for slug in slugs],
            **extra,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_users_are_listed_with_translated_statuses(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{API}/users",
        params={"status": "suspended", "lang": "bn"},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "ব্যবহারকারীর তালিকা আনা হয়েছে।"
    assert body["data"]["meta"]["total_items"] >= 1
    assert {user["status_label"] for user in body["data"]["items"]} == {"স্থগিত"}


def test_an_admin_creates_a_staff_account(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "support")

    fetched = client.get(f"{API}/users/{user['id']}", headers=headers).json()["data"]
    assert [role["slug"] for role in fetched["roles"]] == ["support"]
    assert fetched["status_label"] == "Active"

    signed_in = client.post(
        f"{API}/auth/login",
        json={"identifier": user["email"], "password": PASSWORD, "portal": "admin"},
    )
    assert signed_in.status_code == 200


def test_an_email_is_registered_once(client: TestClient, auth_headers: Headers) -> None:
    response = client.post(
        f"{API}/users",
        json={"first_name": "Dup", "email": CUSTOMER, "password": PASSWORD},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 409
    assert response.json()["message"] == f"'{CUSTOMER}' is already registered."


def test_an_admin_cannot_hand_out_a_role_above_their_own(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")

    response = client.put(
        f"{API}/users/{user['id']}/roles",
        json={"role_ids": [role_id(client, headers, "super-admin")]},
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["message"] == (
        "You cannot assign 'Super Admin': it outranks your role."
    )


def test_an_admin_cannot_change_an_account_that_outranks_them(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    (super_admin,) = client.get(
        f"{API}/users", params={"search": SUPER_ADMIN}, headers=headers
    ).json()["data"]["items"]

    response = client.patch(
        f"{API}/users/{super_admin['id']}?lang=bn",
        json={"first_name": "Mallory"},
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json()["message"] == (
        "এই অ্যাকাউন্টটি আপনার চেয়ে উঁচু, তাই আপনি এটি পরিবর্তন করতে পারবেন না।"
    )


def test_roles_are_replaced_as_a_set(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")

    response = client.put(
        f"{API}/users/{user['id']}/roles",
        json={
            "role_ids": [
                role_id(client, headers, "support"),
                role_id(client, headers, "content-editor"),
            ]
        },
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Roles updated."
    assert sorted(role["slug"] for role in response.json()["data"]["roles"]) == [
        "content-editor",
        "support",
    ]


def test_a_deleted_account_can_be_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")
    url = f"{API}/users/{user['id']}"

    deleted = client.delete(url, headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["message"] == "User deleted."

    missing = client.get(f"{url}?lang=bn", headers=headers)
    assert missing.status_code == 404
    assert missing.json()["message"] == "ব্যবহারকারী পাওয়া যায়নি।"

    assert client.post(f"{url}/restore", headers=headers).status_code == 200
    assert client.get(url, headers=headers).status_code == 200


def test_user_details_are_created_once(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "support")
    url = f"{API}/users/{user['id']}/details"

    created = client.post(
        url, json={"city": "Dhaka", "designation": "Agent"}, headers=headers
    )
    assert created.status_code == 201
    assert created.json()["data"]["city"] == "Dhaka"

    again = client.post(url, json={"city": "Sylhet"}, headers=headers)
    assert again.status_code == 409
    assert again.json()["message"] == "This user already has details."


def test_support_can_look_but_not_touch(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(SUPPORT)

    assert client.get(f"{API}/users", headers=headers).status_code == 200
    refused = client.post(
        f"{API}/users",
        json={"first_name": "No", "email": unique_email()},
        headers=headers,
    )
    assert refused.status_code == 403
    assert (
        refused.json()["message"] == "This action needs the 'user.create' permission."
    )
