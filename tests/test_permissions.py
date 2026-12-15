"""Permissions: localized names, grants, and every route's declared access."""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.router import api_router
from app.modules.permissions.constants import all_permission_codes
from app.shared.access.audit import audit, collect
from app.shared.access.markers import RoutePolicy
from tests.conftest import ADMIN, API, SUPER_ADMIN, SUPPORT

Headers = Callable[[str], dict[str, str]]


# -- Declared -----------------------------------------------------------


def test_every_route_declares_its_access() -> None:
    """A new route needs a catalogue permission, or a deliberate marker."""
    problems = audit(api_router, set(all_permission_codes()), API)

    assert problems == [], "\n".join(problems)


def test_only_sign_in_health_translations_and_own_data_are_exempt() -> None:
    exempt = {RoutePolicy.PUBLIC, RoutePolicy.OWN_ACCOUNT}

    for record in collect(api_router, API):
        if record.policies <= exempt:
            assert record.path.startswith(
                (
                    f"{API}/auth",
                    f"{API}/health",
                    f"{API}/translations",
                    f"{API}/my-activity-logs",
                )
            ), f"{record.label} is exempt from permissions; should it be?"


def test_admin_routes_name_their_permission() -> None:
    by_key = {(r.method, r.path): r for r in collect(api_router, API)}

    assert by_key["GET", f"{API}/users"].codes == {"user.view"}
    assert by_key["PUT", f"{API}/users/{{user_id}}/roles"].codes == {"role.assign"}
    assert by_key["PATCH", f"{API}/translations/entries/{{translation_id}}"].codes == {
        "translation.update"
    }
    assert by_key["GET", f"{API}/activity-logs"].codes == {"activity_log.view"}


# -- Names --------------------------------------------------------------


def test_permission_names_are_built_in_each_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    params = {"resource": "user", "action": "view"}

    english = client.get(f"{API}/permissions", params=params, headers=headers)
    bengali = client.get(
        f"{API}/permissions", params=params | {"lang": "bn"}, headers=headers
    )

    (en,) = english.json()["data"]["items"]
    (bn,) = bengali.json()["data"]["items"]
    assert (en["name"], en["description"]) == (
        "View users",
        "See user accounts and their details.",
    )
    # Bengali puts the verb last: `labels.permission_name` is "{resource} {action}".
    assert (bn["name"], bn["description"]) == (
        "ব্যবহারকারী দেখা",
        "ব্যবহারকারীর অ্যাকাউন্ট ও বিবরণ দেখা।",
    )


def test_the_grid_is_grouped_under_translated_headings(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{API}/permissions/grouped?lang=bn", headers=auth_headers(ADMIN)
    )

    assert response.status_code == 200
    headings = {group["resource"]: group["label"] for group in response.json()["data"]}
    assert headings["activity_log"] == "কার্যকলাপের লগ"


def test_data_scopes_are_labelled(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(f"{API}/permissions/scopes", headers=auth_headers(ADMIN))

    assert response.status_code == 200
    assert response.json()["data"]["scope_labels"] == {
        "own": "Own",
        "assigned": "Assigned",
        "all": "All",
    }


# -- Grants -------------------------------------------------------------


@pytest.fixture
async def custom_role(
    client: TestClient, auth_headers: Headers, session: AsyncSession
) -> AsyncIterator[dict]:
    response = client.post(
        f"{API}/roles",
        json={"name": f"QA Grants {uuid.uuid4().hex[:8]}", "level": 20},
        headers=auth_headers(SUPER_ADMIN),
    )
    assert response.status_code == 201, response.text
    yield response.json()["data"]
    await session.execute(text("DELETE FROM roles WHERE slug LIKE 'qa-grants-%'"))
    await session.execute(
        text("DELETE FROM translations WHERE key LIKE 'labels.role.qa_grants_%'")
    )
    await session.commit()


def test_permissions_can_be_granted_and_revoked(
    client: TestClient, auth_headers: Headers, custom_role: dict
) -> None:
    headers = auth_headers(ADMIN)
    url = f"{API}/roles/{custom_role['id']}/permissions"

    granted = client.post(
        url, json={"codes": ["translation.view", "user.view"]}, headers=headers
    )
    assert granted.status_code == 200
    assert granted.json()["message"] == "Permissions granted."

    held = client.get(url, headers=headers).json()["data"]
    assert {grant["code"] for grant in held["permissions"]} == {
        "translation.view",
        "user.view",
    }

    revoked = client.post(
        f"{url}/revoke", json={"codes": ["user.view"]}, headers=headers
    )
    assert revoked.status_code == 200
    held = client.get(url, headers=headers).json()["data"]
    assert {grant["code"] for grant in held["permissions"]} == {"translation.view"}


def test_unknown_codes_are_named(
    client: TestClient, auth_headers: Headers, custom_role: dict
) -> None:
    response = client.post(
        f"{API}/roles/{custom_role['id']}/permissions",
        json={"codes": ["user.view", "site.launch"]},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 400
    assert response.json()["message"] == "Unknown permission code(s): site.launch."


def test_no_one_grants_beyond_what_they_hold(
    client: TestClient, auth_headers: Headers, custom_role: dict
) -> None:
    """Admin holds `permission.view` and `.assign`, but not `.create`."""
    response = client.post(
        f"{API}/roles/{custom_role['id']}/permissions",
        json={"codes": ["permission.create"]},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 403
    assert "permission.create" in response.json()["message"]


def test_a_system_permission_cannot_be_deleted(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    (permission,) = client.get(
        f"{API}/permissions",
        params={"resource": "user", "action": "view"},
        headers=headers,
    ).json()["data"]["items"]

    response = client.delete(f"{API}/permissions/{permission['id']}", headers=headers)

    assert response.status_code == 403
    assert response.json()["message"] == (
        "'user.view' is a system permission and cannot be deleted."
    )


def test_support_cannot_see_permissions(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(f"{API}/permissions", headers=auth_headers(SUPPORT))

    assert response.status_code == 403
    assert response.json()["message"] == (
        "This action needs the 'permission.view' permission."
    )
