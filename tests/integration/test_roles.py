"""Roles: names per language, level rules and system-role protection."""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.support import ADMIN, API, CUSTOMER, SUPER_ADMIN

Headers = Callable[[str], dict[str, str]]

#: Every role a test creates starts with this, so teardown can find them.
PREFIX = "QA Role"


@pytest.fixture
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the roles this module created, and their labels."""
    yield
    await session.execute(text("DELETE FROM roles WHERE slug LIKE 'qa-role-%'"))
    await session.execute(
        text("DELETE FROM translations WHERE key LIKE 'labels.role.qa_role_%'")
    )
    await session.commit()


def role_name() -> str:
    return f"{PREFIX} {uuid.uuid4().hex[:8]}"


def create_role(client: TestClient, headers: dict, name: str, **extra) -> dict:
    response = client.post(
        f"{API}/roles", json={"name": name, "level": 20, **extra}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_system_role_names_come_from_the_translations(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)

    english = client.get(f"{API}/roles/all", headers=headers).json()["data"]
    bengali = client.get(f"{API}/roles/all?lang=bn", headers=headers).json()["data"]

    assert {r["slug"]: r["name"] for r in english}["content-editor"] == "Content Editor"
    assert {r["slug"]: r["name"] for r in bengali} == {
        "super-admin": "সুপার অ্যাডমিন",
        "admin": "অ্যাডমিন",
        "support": "সাপোর্ট",
        "content-editor": "কনটেন্ট এডিটর",
        "customer": "গ্রাহক",
    }


def test_a_role_name_is_kept_per_language(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    name = role_name()
    role = create_role(client, headers, name, description="Reviews websites.")
    url = f"{API}/roles/{role['id']}"

    renamed = client.patch(
        f"{url}?lang=bn", json={"name": "পর্যালোচক"}, headers=headers
    )
    assert renamed.status_code == 200
    assert renamed.json()["message"] == "রোল হালনাগাদ হয়েছে।"

    assert client.get(url, headers=headers).json()["data"]["name"] == name
    bengali = client.get(f"{url}?lang=bn", headers=headers).json()["data"]
    assert bengali["name"] == "পর্যালোচক"
    # Not translated yet, so the default language shows through.
    assert bengali["description"] == "Reviews websites."


def test_renaming_the_slug_moves_its_labels(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    role = create_role(client, headers, role_name())
    url = f"{API}/roles/{role['id']}"
    client.patch(f"{url}?lang=bn", json={"name": "সম্পাদক"}, headers=headers)

    new_slug = f"qa-role-{uuid.uuid4().hex[:8]}"
    moved = client.patch(url, json={"slug": new_slug}, headers=headers)

    assert moved.status_code == 200
    assert client.get(f"{url}?lang=bn", headers=headers).json()["data"]["name"] == (
        "সম্পাদক"
    )


def test_a_role_name_must_be_unique(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    name = role_name()
    create_role(client, headers, name)

    response = client.post(
        f"{API}/roles", json={"name": name, "level": 20}, headers=headers
    )

    assert response.status_code == 409
    assert response.json()["message"] == f"A role named '{name}' already exists."


def test_a_system_role_cannot_be_deleted(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    customer = client.get(f"{API}/roles/slug/customer", headers=headers).json()["data"]

    response = client.delete(f"{API}/roles/{customer['id']}?lang=bn", headers=headers)

    assert response.status_code == 403
    assert response.json()["message"] == (
        "'গ্রাহক' একটি সিস্টেম রোল, এটি মুছে ফেলা যাবে না।"
    )


def test_an_admin_cannot_create_a_role_at_their_own_level(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.post(
        f"{API}/roles",
        json={"name": role_name(), "level": 90},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 403
    assert response.json()["message"] == (
        "A role you create or move must sit below your own level (90)."
    )


def test_a_custom_role_can_be_deleted_and_restored(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    role = create_role(client, headers, role_name())
    url = f"{API}/roles/{role['id']}"

    assert client.delete(url, headers=headers).status_code == 200
    assert client.get(url, headers=headers).status_code == 404
    assert client.post(f"{url}/restore", headers=headers).status_code == 200
    assert client.get(url, headers=headers).status_code == 200


def test_a_customer_cannot_see_roles(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(f"{API}/roles", headers=auth_headers(CUSTOMER))

    assert response.status_code == 403
    assert response.json()["message"] == "This action needs the 'role.view' permission."


def test_staff_see_roles_most_privileged_first(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{API}/roles", params={"is_system": True}, headers=auth_headers(ADMIN)
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Roles fetched."
    assert [role["slug"] for role in response.json()["data"]["items"]] == [
        "super-admin",
        "admin",
        "support",
        "content-editor",
        "customer",
    ]
