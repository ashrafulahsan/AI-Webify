"""User management: creating accounts, roles, the rank rules, and details."""

import random
import uuid
from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    PASSWORD,
    SUPER_ADMIN,
    SUPPORT,
    sign_in,
    unique_email,
)

Headers = Callable[[str], dict[str, str]]


def unique_phone() -> str:
    """A Bangladeshi mobile number in local format, unlikely to be taken."""
    return f"017{random.randrange(10**8):08d}"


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


def test_a_user_is_found_by_email_or_phone(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    phone = unique_phone()
    user = create_user(client, headers, "customer", phone=phone)
    url = f"{API}/users/by-identifier"

    by_email = client.get(url, params={"identifier": user["email"]}, headers=headers)
    assert by_email.status_code == 200
    assert by_email.json()["message"] == "User fetched."
    assert by_email.json()["data"]["id"] == user["id"]

    # Stored as E.164, found in the local format people type.
    by_phone = client.get(url, params={"identifier": phone}, headers=headers)
    assert by_phone.status_code == 200
    assert by_phone.json()["data"]["id"] == user["id"]

    unknown = client.get(url, params={"identifier": unique_email()}, headers=headers)
    assert unknown.status_code == 404


def test_an_admin_edits_an_account(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")
    url = f"{API}/users/{user['id']}"

    edited = client.patch(
        url, json={"first_name": "Rowan", "bio": "Writes things."}, headers=headers
    )
    assert edited.status_code == 200
    assert edited.json()["message"] == "User updated."
    assert edited.json()["data"]["first_name"] == "Rowan"

    # Clearing the only identifier would leave no way to sign in.
    stranded = client.patch(url, json={"email": None}, headers=headers)
    assert stranded.status_code == 400
    assert (
        stranded.json()["message"]
        == "An account must keep an email address or a phone number."
    )


def test_changing_a_password_needs_the_current_one(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")
    url = f"{API}/users/{user['id']}/password"
    new_password = "Fresh-Passw0rd!"

    missing = client.put(url, json={"new_password": new_password}, headers=headers)
    assert missing.status_code == 400
    assert missing.json()["message"] == "Enter your current password."

    wrong = client.put(
        url,
        json={"current_password": "Wrong-Passw0rd!", "new_password": new_password},
        headers=headers,
    )
    assert wrong.status_code == 403
    assert wrong.json()["message"] == "The current password is incorrect."

    changed = client.put(
        url,
        json={"current_password": PASSWORD, "new_password": new_password},
        headers=headers,
    )
    assert changed.status_code == 200
    assert changed.json()["message"] == "Password set."
    assert sign_in(client, user["email"], new_password)


def test_an_account_without_a_password_sets_its_first(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer", password=None)
    assert user["has_password"] is False

    response = client.put(
        f"{API}/users/{user['id']}/password",
        json={"new_password": "First-Passw0rd!"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["has_password"] is True


def test_verifying_a_contact_activates_a_pending_account(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(
        client, headers, "customer", phone=unique_phone(), status="pending"
    )
    url = f"{API}/users/{user['id']}"
    assert user["email_verified"] is False

    email = client.post(f"{url}/verify-email", headers=headers)
    assert email.status_code == 200
    assert email.json()["message"] == "Email address verified."
    assert email.json()["data"]["email_verified"] is True
    assert email.json()["data"]["status"] == "active"

    phone = client.post(f"{url}/verify-phone", headers=headers)
    assert phone.status_code == 200
    assert phone.json()["message"] == "Phone number verified."
    assert phone.json()["data"]["phone_verified"] is True


def test_roles_are_added_and_revoked_one_at_a_time(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")
    url = f"{API}/users/{user['id']}/roles"

    def slugs(response) -> list[str]:
        return sorted(role["slug"] for role in response.json()["data"]["roles"])

    added = client.post(
        url, json={"role_ids": [role_id(client, headers, "support")]}, headers=headers
    )
    assert added.status_code == 200
    assert added.json()["message"] == "Roles assigned."
    assert slugs(added) == ["customer", "support"]

    revoked = client.post(
        f"{url}/revoke",
        json={"role_ids": [role_id(client, headers, "customer")]},
        headers=headers,
    )
    assert revoked.status_code == 200
    assert revoked.json()["message"] == "Roles revoked."
    assert slugs(revoked) == ["support"]


def _google(provider_user_id: str | None = None) -> dict:
    return {
        "provider": "google",
        "provider_user_id": provider_user_id or f"g-{uuid.uuid4().hex}",
    }


def test_a_social_account_is_linked_then_unlinked(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer")
    other = create_user(client, headers, "customer")
    url = f"{API}/users/{user['id']}/identities"
    identity = _google()

    linked = client.post(url, json=identity, headers=headers)
    assert linked.status_code == 201
    assert linked.json()["message"] == "Account linked."

    listed = client.get(url, headers=headers)
    assert listed.status_code == 200
    assert listed.json()["message"] == "Linked accounts fetched."
    assert [item["provider"] for item in listed.json()["data"]] == ["google"]

    taken = client.post(
        f"{API}/users/{other['id']}/identities", json=identity, headers=headers
    )
    assert taken.status_code == 409
    assert taken.json()["message"] == "That Google account belongs to another user."

    unlinked = client.delete(f"{url}/google", headers=headers)
    assert unlinked.status_code == 200
    assert unlinked.json()["message"] == "Account unlinked."
    assert client.get(url, headers=headers).json()["data"] == []

    again = client.delete(f"{url}/google", headers=headers)
    assert again.status_code == 404
    assert again.json()["message"] == "No Google account is linked to this user."


def test_the_last_way_in_cannot_be_unlinked(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "customer", password=None)
    url = f"{API}/users/{user['id']}/identities"
    assert client.post(url, json=_google(), headers=headers).status_code == 201

    refused = client.delete(f"{url}/google", headers=headers)

    assert refused.status_code == 400
    assert refused.json()["message"] == (
        "This is the only way to sign in to this account. "
        "Set a password before unlinking it."
    )


def test_user_details_are_read_changed_and_removed(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    user = create_user(client, headers, "support")
    url = f"{API}/users/{user['id']}/details"
    assert client.get(url, headers=headers).status_code == 404

    client.post(url, json={"city": "Dhaka"}, headers=headers)
    fetched = client.get(url, headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "User details fetched."
    assert fetched.json()["data"]["city"] == "Dhaka"

    changed = client.patch(url, json={"city": "Khulna"}, headers=headers)
    assert changed.status_code == 200
    assert changed.json()["message"] == "User details updated."
    assert changed.json()["data"]["city"] == "Khulna"

    removed = client.delete(url, headers=headers)
    assert removed.status_code == 200
    assert removed.json()["message"] == "User details deleted."
    assert client.get(url, headers=headers).status_code == 404
