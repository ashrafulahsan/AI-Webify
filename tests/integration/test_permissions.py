"""Permissions through the API: localized names, the grid, and grants."""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.router import api_router
from app.core.catalog import catalog
from app.core.constants import Language
from app.modules.permissions.constants import DataScope
from app.modules.permissions.repositories.permission import PermissionRepository
from app.modules.permissions.services.permission import PermissionService
from app.modules.roles.repositories.role import RoleRepository
from app.modules.translations.services.labels import LabelWriter
from app.shared.access.audit import endpoint_catalogue
from tests.integration.support import ADMIN, API, SUPER_ADMIN, SUPPORT

Headers = Callable[[str], dict[str, str]]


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


# -- Custom permissions -------------------------------------------------


@pytest.fixture
async def permission_code(session: AsyncSession) -> AsyncIterator[str]:
    """A code no permission has yet; whatever the test leaves is removed."""
    yield f"qa_{uuid.uuid4().hex[:8]}.publish"
    await session.execute(text("DELETE FROM permissions WHERE code LIKE 'qa_%'"))
    await session.execute(
        text("DELETE FROM translations WHERE key LIKE 'labels.permission.qa_%'")
    )
    await session.commit()
    catalog.invalidate()


def test_a_custom_permission_is_created_renamed_and_deleted(
    client: TestClient, auth_headers: Headers, permission_code: str
) -> None:
    headers = auth_headers(SUPER_ADMIN)

    created = client.post(
        f"{API}/permissions", json={"code": permission_code}, headers=headers
    )
    assert created.status_code == 201
    assert created.json()["message"] == "Permission created."
    permission = created.json()["data"]
    assert (permission["action"], permission["is_system"]) == ("publish", False)
    url = f"{API}/permissions/{permission['id']}"

    # Super Admin holds every permission from the moment it exists, so it can
    # grant this one without waiting for a restart.
    super_admin = client.get(f"{API}/roles/slug/super-admin", headers=headers)
    held = client.get(
        f"{API}/roles/{super_admin.json()['data']['id']}/permissions/{permission_code}",
        headers=headers,
    )
    assert held.json()["data"]["granted"] is True

    again = client.post(
        f"{API}/permissions", json={"code": permission_code}, headers=headers
    )
    assert again.status_code == 409
    assert again.json()["message"] == f"Permission '{permission_code}' already exists."

    renamed = client.patch(url, json={"name": "Publish widgets"}, headers=headers)
    assert renamed.status_code == 200
    assert renamed.json()["message"] == "Permission updated."

    # A rename in another language leaves the English name alone.
    client.patch(
        url, params={"lang": "bn"}, json={"name": "উইজেট প্রকাশ"}, headers=headers
    )
    fetched = client.get(url, headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "Permission fetched."
    assert fetched.json()["data"]["name"] == "Publish widgets"
    bengali = client.get(url, params={"lang": "bn"}, headers=headers)
    assert bengali.json()["data"]["name"] == "উইজেট প্রকাশ"

    deleted = client.delete(url, headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["message"] == "Permission deleted."
    assert client.get(url, headers=headers).status_code == 404


def test_a_granted_permission_is_revoked_before_it_is_deleted(
    client: TestClient,
    auth_headers: Headers,
    permission_code: str,
    custom_role: dict,
) -> None:
    headers = auth_headers(SUPER_ADMIN)
    permission = client.post(
        f"{API}/permissions", json={"code": permission_code}, headers=headers
    ).json()["data"]
    grants = f"{API}/roles/{custom_role['id']}/permissions"
    client.post(grants, json={"codes": [permission_code]}, headers=headers)
    url = f"{API}/permissions/{permission['id']}"

    refused = client.delete(url, headers=headers)
    assert refused.status_code == 409
    assert refused.json()["message"] == (
        f"'{permission_code}' is still granted to 1 role(s). "
        "Revoke it from them first."
    )

    client.post(f"{grants}/revoke", json={"codes": [permission_code]}, headers=headers)
    assert client.delete(url, headers=headers).status_code == 200


def test_resources_are_listed(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(f"{API}/permissions/resources", headers=auth_headers(ADMIN))

    assert response.status_code == 200
    assert response.json()["message"] == "Resources fetched."
    assert {"activity_log", "permission", "role", "translation", "user"} <= set(
        response.json()["data"]
    )


def test_every_endpoint_is_listed_with_what_it_needs(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(f"{API}/permissions/endpoints", headers=auth_headers(ADMIN))

    assert response.status_code == 200
    assert response.json()["message"] == "Endpoints fetched."
    endpoints = {
        (item["method"], item["path"]): item for item in response.json()["data"]
    }
    create_user = endpoints[("POST", f"{API}/users")]
    assert (create_user["access"], create_user["codes"]) == (
        "permission",
        ["user.create"],
    )
    assert endpoints[("POST", f"{API}/auth/login")]["access"] == "public"


# -- Role mapping -------------------------------------------------------


def test_a_role_s_permissions_are_replaced_as_a_set(
    client: TestClient, auth_headers: Headers, custom_role: dict
) -> None:
    headers = auth_headers(ADMIN)
    url = f"{API}/roles/{custom_role['id']}/permissions"

    replaced = client.put(
        url, json={"codes": ["translation.view", "user.view"]}, headers=headers
    )
    assert replaced.status_code == 200
    assert replaced.json()["message"] == "Role permissions updated."
    assert replaced.json()["data"]["count"] == 2

    narrowed = client.put(url, json={"codes": ["user.view"]}, headers=headers)
    assert [grant["code"] for grant in narrowed.json()["data"]["permissions"]] == [
        "user.view"
    ]


def test_a_single_grant_is_checked(
    client: TestClient, auth_headers: Headers, custom_role: dict
) -> None:
    headers = auth_headers(ADMIN)
    url = f"{API}/roles/{custom_role['id']}/permissions"
    client.post(url, json={"codes": ["translation.view"]}, headers=headers)

    held = client.get(f"{url}/translation.view", headers=headers)
    assert held.status_code == 200
    assert held.json()["message"] == "Permission checked."
    assert held.json()["data"]["granted"] is True
    assert held.json()["data"]["scope"] is not None

    missing = client.get(f"{url}/user.delete", headers=headers).json()["data"]
    assert (missing["granted"], missing["scope"]) == (False, None)


# -- Following the routes -------------------------------------------------


async def _scalar(session: AsyncSession, query: str, **params: object) -> object:
    return (await session.execute(text(query), params)).scalar()


async def test_a_permission_no_route_uses_is_removed_at_startup(
    client: TestClient, session: AsyncSession, permission_code: str
) -> None:
    """What startup does once the last endpoint guarded by a code is gone.

    `client` is requested so the app's own startup sync has already run;
    the one called here sees only what this test set up.
    """
    gone = f"qa_gone_{uuid.uuid4().hex[:8]}.view"
    custom = permission_code  # Made through the API: an administrator's own.
    permissions = PermissionRepository(session)
    stale = await permissions.create(
        code=gone,
        resource=gone.split(".")[0],
        action="view",
        name="Gone",
        is_system=True,
    )
    await permissions.create(
        code=custom,
        resource=custom.split(".")[0],
        action="publish",
        name="Custom",
        is_system=False,
    )
    admin = await RoleRepository(session).get_by_slug("admin")
    await permissions.grant(admin.id, [stale.id], {stale.id: DataScope.ALL})
    await LabelWriter(session).write(
        Language.EN, {f"labels.permission.{gone}.description": "Gone."}
    )
    await session.commit()

    route_codes = {
        code for entry in endpoint_catalogue(api_router, API) for code in entry.codes
    }
    result = await PermissionService(session).sync_system_permissions(route_codes)

    assert result["removed"] == 1
    assert (
        await _scalar(
            session, "SELECT count(*) FROM permissions WHERE code = :c", c=gone
        )
        == 0
    )
    assert (
        await _scalar(
            session,
            "SELECT count(*) FROM role_permissions WHERE permission_id = :id",
            id=stale.id,
        )
        == 0
    )
    assert (
        await _scalar(
            session,
            "SELECT count(*) FROM translations WHERE key LIKE :k",
            k=f"labels.permission.{gone}.%",
        )
        == 0
    )
    # Not built in, so not the code's to remove - though no route uses it.
    assert (
        await _scalar(
            session, "SELECT count(*) FROM permissions WHERE code = :c", c=custom
        )
        == 1
    )

    entry = (
        await session.execute(
            text(
                "SELECT description_key, old_values FROM activity_logs "
                "WHERE entity_id = :c"
            ),
            {"c": gone},
        )
    ).one()
    assert entry.description_key == "activity.permissions.removed"
    assert entry.old_values["held_by"] == {"admin": "all"}


async def test_nothing_is_removed_without_the_route_list(
    client: TestClient, session: AsyncSession, permission_code: str
) -> None:
    """The seed syncs without the routes; then nothing can be judged unused."""
    await PermissionRepository(session).create(
        code=permission_code,
        resource=permission_code.split(".")[0],
        action="publish",
        name="Kept",
        is_system=True,
    )
    await session.commit()

    result = await PermissionService(session).sync_system_permissions(())

    assert result["removed"] == 0
    assert (
        await _scalar(
            session,
            "SELECT count(*) FROM permissions WHERE code = :c",
            c=permission_code,
        )
        == 1
    )
