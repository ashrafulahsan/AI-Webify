"""The translations table is where every message comes from.

An edit through the API changes what the API itself says, at once; the
public bundle serves the same rows to the front ends.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.catalog import catalog
from tests.integration.support import ADMIN, API, EDITOR, SUPPORT

Headers = Callable[[str], dict[str, str]]

#: Keys a test adds live under this namespace, so teardown can find them.
NAMESPACE = "qa"


@pytest.fixture
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await session.execute(
        text(f"DELETE FROM translations WHERE key LIKE '{NAMESPACE}.%'")
    )
    await session.commit()
    catalog.invalidate()


def entry(client: TestClient, headers: dict, key: str, language: str) -> dict:
    items = client.get(
        f"{API}/translations/entries",
        params={"search": key, "language": language},
        headers=headers,
    ).json()["data"]["items"]
    return next(item for item in items if item["key"] == key)


def test_the_bundle_is_public_and_complete(client: TestClient) -> None:
    response = client.get(f"{API}/translations", params={"lang": "bn"})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["language"] == "bn"
    assert data["translations"]["auth.signed_in"] == "সাইন ইন হয়েছে।"
    assert data["count"] == len(data["translations"])


def test_an_edit_changes_what_the_api_says_at_once(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    row = entry(client, headers, "health.healthy", "en")
    url = f"{API}/translations/entries/{row['id']}"

    try:
        saved = client.patch(url, json={"value": "All systems go."}, headers=headers)
        assert saved.status_code == 200
        assert saved.json()["message"] == "Translation saved."
        assert client.get(f"{API}/health").json()["message"] == "All systems go."
    finally:
        client.patch(url, json={"value": row["value"]}, headers=headers)

    assert client.get(f"{API}/health").json()["message"] == "Service is healthy."


def test_a_key_is_added_and_removed(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    headers = auth_headers(ADMIN)
    key = f"{NAMESPACE}.greeting_{uuid.uuid4().hex[:6]}"

    created = client.post(
        f"{API}/translations/entries",
        json={"key": key, "language": "en", "value": "Hello"},
        headers=headers,
    )
    assert created.status_code == 201
    assert (
        client.get(f"{API}/translations").json()["data"]["translations"][key] == "Hello"
    )

    duplicate = client.post(
        f"{API}/translations/entries",
        json={"key": key, "language": "en", "value": "Hi"},
        headers=headers,
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["message"] == f"'{key}' already has a translation in 'en'."

    missing = client.get(f"{API}/translations/missing?language=bn", headers=headers)
    assert key in missing.json()["data"]["keys"]

    removed = client.delete(
        f"{API}/translations/entries/{created.json()['data']['id']}", headers=headers
    )
    assert removed.status_code == 200
    assert key not in client.get(f"{API}/translations").json()["data"]["translations"]


def test_a_badly_formed_key_is_refused_in_the_request_language(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.post(
        f"{API}/translations/entries?lang=bn",
        json={"key": "Not A Key", "language": "en", "value": "x"},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 422
    (error,) = response.json()["errors"]
    assert error["type"] == "translation_key_invalid"
    assert error["message"].startswith("অনুবাদের কী ছোট হাতের অক্ষরের শব্দ")


def test_a_nested_file_is_imported(
    client: TestClient, auth_headers: Headers, cleanup: None
) -> None:
    response = client.post(
        f"{API}/translations/import",
        json={
            "language": "bn",
            "translations": {NAMESPACE: {"pages": {"home": "হোম", "about": "পরিচিতি"}}},
        },
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Imported 2 translation(s)."
    bundle = client.get(f"{API}/translations", params={"lang": "bn"}).json()["data"]
    assert bundle["translations"][f"{NAMESPACE}.pages.home"] == "হোম"


async def test_sync_restores_a_deleted_locale_key(
    client: TestClient, auth_headers: Headers, session: AsyncSession
) -> None:
    await session.execute(
        text(
            "DELETE FROM translations WHERE key = 'roles.restored' AND language = 'bn'"
        )
    )
    await session.commit()

    response = client.post(
        f"{API}/translations/sync?lang=bn", headers=auth_headers(ADMIN)
    )

    assert response.status_code == 200
    assert response.json()["message"] == "1টি অনুপস্থিত অনুবাদ যোগ হয়েছে।"


def test_a_content_editor_edits_but_does_not_add(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(EDITOR)
    row = entry(client, headers, "health.ready", "bn")

    edited = client.patch(
        f"{API}/translations/entries/{row['id']}",
        json={"value": row["value"]},
        headers=headers,
    )
    added = client.post(
        f"{API}/translations/entries",
        json={"key": f"{NAMESPACE}.nope", "language": "en", "value": "x"},
        headers=headers,
    )

    assert edited.status_code == 200
    assert added.status_code == 403


def test_support_reads_but_does_not_edit(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(SUPPORT)
    row = entry(client, headers, "health.ready", "en")

    response = client.patch(
        f"{API}/translations/entries/{row['id']}", json={"value": "x"}, headers=headers
    )

    assert response.status_code == 403
    assert response.json()["message"] == (
        "This action needs the 'translation.update' permission."
    )


def test_namespaces_are_public(client: TestClient) -> None:
    response = client.get(f"{API}/translations/namespaces", params={"language": "en"})

    assert response.status_code == 200
    assert response.json()["message"] == "Namespaces fetched."
    assert {"activity", "labels", "users"} <= set(response.json()["data"])


def test_one_entry_is_read_by_id(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    wanted = entry(client, headers, "users.fetched", "en")

    response = client.get(f"{API}/translations/entries/{wanted['id']}", headers=headers)

    assert response.status_code == 200
    assert response.json()["message"] == "Translation fetched."
    assert response.json()["data"]["key"] == "users.fetched"
