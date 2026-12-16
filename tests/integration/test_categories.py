"""Categories: types, the tree, custom fields, images and the public reads."""

import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    qa_file,
    remove_test_media,
)

Headers = Callable[[str], dict[str, str]]

#: The first bytes of a PNG: enough for the upload's signature check.
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
GIF = b"GIF89a" + b"\x00" * 64


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the types, categories and files this module made, and their labels.

    Every type's slug starts `qa-type-` and every category's `qa-cat-`.
    Parents are cut loose first: a parent pointer refuses to dangle.
    """
    yield
    await session.execute(
        text(
            "UPDATE categories SET parent_category_id = NULL "
            "WHERE slug LIKE 'qa-cat-%'"
        )
    )
    await session.execute(text("DELETE FROM categories WHERE slug LIKE 'qa-cat-%'"))
    await session.execute(
        text("DELETE FROM category_types WHERE slug LIKE 'qa-type-%'")
    )
    await session.execute(
        text(
            "DELETE FROM translations WHERE key LIKE 'labels.category.qa_cat_%' "
            "OR key LIKE 'labels.category_type.qa_type_%'"
        )
    )
    await session.commit()
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def make_type(client: TestClient, headers: dict, **extra) -> dict:
    payload = {"name": f"QA Type {tag()}", **extra}
    response = client.post(f"{API}/category-types", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def make_category(client: TestClient, headers: dict, type_id: str, **extra) -> dict:
    payload = {"name": f"QA Cat {tag()}", "category_type_id": type_id, **extra}
    response = client.post(f"{API}/categories", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def stored_file(url: str) -> Path:
    """Where the local backend keeps the file behind a `/media/...` URL."""
    return settings.upload_dir / url.removeprefix("/media/")


def upload_to_library(
    client: TestClient, headers: dict, name: str = "banner.png", content=PNG
) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), content, "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


# -- Category types -------------------------------------------------------


def test_a_category_type_is_created_listed_and_fetched(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = make_type(client, headers, description="Topics for the blog.")

    assert created["slug"].startswith("qa-type-")
    assert created["status"] == "active"
    assert created["status_label"] == "Active"

    listed = client.get(
        f"{API}/category-types",
        params={"search": created["name"], "status": "active"},
        headers=headers,
    )
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["data"]["items"]] == [created["id"]]

    by_slug = client.get(
        f"{API}/category-types/by-slug/{created['slug']}", headers=headers
    )
    by_id = client.get(f"{API}/category-types/{created['id']}", headers=headers)
    assert by_slug.status_code == by_id.status_code == 200
    assert by_slug.json()["data"]["description"] == "Topics for the blog."


def test_a_category_type_name_is_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = make_type(client, headers)

    response = client.patch(
        f"{API}/category-types/{created['id']}?lang=bn",
        json={"name": "ব্লগের বিষয়", "status": "inactive"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["name"] == "ব্লগের বিষয়"
    assert response.json()["data"]["status_label"] == "নিষ্ক্রিয়"

    english = client.get(f"{API}/category-types/{created['id']}", headers=headers)
    assert english.json()["data"]["name"] == created["name"]
    assert english.json()["data"]["status"] == "inactive"


def test_a_category_type_slug_change_keeps_its_names(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = make_type(client, headers)
    client.patch(
        f"{API}/category-types/{created['id']}?lang=bn",
        json={"name": "বাংলা নাম"},
        headers=headers,
    )

    new_slug = f"qa-type-{tag()}"
    response = client.patch(
        f"{API}/category-types/{created['id']}",
        json={"slug": new_slug},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["slug"] == new_slug

    bengali = client.get(
        f"{API}/category-types/by-slug/{new_slug}?lang=bn", headers=headers
    )
    assert bengali.json()["data"]["name"] == "বাংলা নাম"


def test_a_category_type_name_must_be_unique_and_not_blank(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    created = make_type(client, headers)

    taken = client.post(
        f"{API}/category-types",
        json={"name": created["name"].upper()},
        headers=headers,
    )
    assert taken.status_code == 409
    assert created["name"].upper() in taken.json()["message"]

    blank = client.post(
        f"{API}/category-types?lang=bn", json={"name": "   "}, headers=headers
    )
    assert blank.status_code == 422
    assert blank.json()["errors"][0]["message"] == "নাম ফাঁকা রাখা যাবে না।"


def test_a_category_type_holding_categories_cannot_be_deleted(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])

    refused = client.delete(
        f"{API}/category-types/{category_type['id']}", headers=headers
    )
    assert refused.status_code == 409

    assert (
        client.delete(f"{API}/categories/{category['id']}", headers=headers).status_code
        == 200
    )
    deleted = client.delete(
        f"{API}/category-types/{category_type['id']}", headers=headers
    )
    assert deleted.status_code == 200
    gone = client.get(f"{API}/category-types/{category_type['id']}", headers=headers)
    assert gone.status_code == 404

    # A category cannot come back before its type does.
    early = client.post(f"{API}/categories/{category['id']}/restore", headers=headers)
    assert early.status_code == 409

    restored = client.post(
        f"{API}/category-types/{category_type['id']}/restore", headers=headers
    )
    assert restored.status_code == 200
    assert restored.json()["data"]["id"] == category_type["id"]


def test_an_active_category_type_is_public(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    active = make_type(client, headers, description="Shown on the site.")
    inactive = make_type(client, headers, status="inactive")

    shown = client.get(f"{API}/public/category-types/{active['slug']}")
    assert shown.status_code == 200
    assert shown.json()["data"]["description"] == "Shown on the site."
    assert "status" not in shown.json()["data"]

    hidden = client.get(f"{API}/public/category-types/{inactive['slug']}")
    assert hidden.status_code == 404


# -- Permissions ----------------------------------------------------------


def test_categories_need_the_category_permissions(
    client: TestClient, auth_headers: Headers
) -> None:
    category_type = make_type(client, auth_headers(ADMIN))

    for account in (SUPPORT, CUSTOMER):
        headers = auth_headers(account)
        assert client.get(f"{API}/categories", headers=headers).status_code == 403
        assert client.get(f"{API}/category-types", headers=headers).status_code == 403

    # A content editor files content under categories, but deleting one is
    # an admin's call.
    editor = auth_headers(EDITOR)
    category = make_category(client, editor, category_type["id"])
    assert (
        client.delete(f"{API}/categories/{category['id']}", headers=editor).status_code
        == 403
    )
    assert (
        client.delete(
            f"{API}/category-types/{category_type['id']}", headers=editor
        ).status_code
        == 403
    )


def test_signing_in_is_needed_outside_the_public_routes(client: TestClient) -> None:
    assert client.get(f"{API}/categories").status_code == 401
    assert client.get(f"{API}/public/categories").status_code == 200


# -- Categories -----------------------------------------------------------


def test_a_category_is_created_with_custom_fields(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)

    created = make_category(
        client,
        headers,
        category_type["id"],
        description="Sites and pages.",
        is_featured=True,
        custom_fields=[
            {"field_name": "Icon colour", "value": "  teal "},
            {"field_name": "Projects", "field_type": "number", "value": "12"},
            {"field_name": "Show on home", "field_type": "boolean", "value": "YES"},
            {
                "field_name": "Tags",
                "field_type": "checkbox",
                "options": ["blue", "red", "green"],
                "value": ["green", "blue"],
            },
            {"field_name": "Banner", "field_type": "image", "value": "/media/x.png"},
        ],
    )

    fields = {field["field_key"]: field for field in created["custom_fields"]}
    assert list(fields) == ["icon_colour", "projects", "show_on_home", "tags", "banner"]
    assert fields["icon_colour"]["value"] == "teal"
    assert fields["show_on_home"]["value"] == "true"
    assert fields["tags"]["value"] == ["blue", "green"]
    assert created["category_type"]["id"] == category_type["id"]
    assert created["is_root"] is True
    assert created["sort_order"] == 0

    by_id = client.get(f"{API}/categories/{created['id']}", headers=headers)
    by_slug = client.get(f"{API}/categories/by-slug/{created['slug']}", headers=headers)
    assert by_id.status_code == by_slug.status_code == 200
    assert by_slug.json()["data"]["id"] == created["id"]

    listed = client.get(
        f"{API}/categories/{created['id']}/custom-fields", headers=headers
    )
    assert listed.status_code == 200
    assert [f["field_key"] for f in listed.json()["data"]] == list(fields)

    public = client.get(
        f"{API}/public/categories", params={"type": category_type["slug"]}
    )
    assert public.status_code == 200
    item = public.json()["data"]["items"][0]
    assert item["custom_fields"] == {
        "icon_colour": "teal",
        "projects": 12,
        "show_on_home": True,
        "tags": ["blue", "green"],
        "banner": "/media/x.png",
    }


@pytest.mark.parametrize(
    ("field", "key"),
    [
        ({"field_name": "Price", "field_type": "number", "value": "cheap"}, "number"),
        ({"field_name": "Price", "field_type": "number", "value": "NaN"}, "number"),
        ({"field_name": "Day", "field_type": "date", "value": "16/12/2026"}, "date"),
        ({"field_name": "Link", "field_type": "url", "value": "javascript:x"}, "link"),
        ({"field_name": "Mail", "field_type": "email", "value": "nobody"}, "email"),
        ({"field_name": "Size", "field_type": "select", "options": []}, "option"),
        ({"field_name": "Tagline", "field_requiredness": True}, "required"),
    ],
)
def test_custom_field_values_are_checked(
    client: TestClient, auth_headers: Headers, field: dict, key: str
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)

    response = client.post(
        f"{API}/categories",
        json={
            "name": f"QA Cat {tag()}",
            "category_type_id": category_type["id"],
            "custom_fields": [field],
        },
        headers=headers,
    )

    assert response.status_code == 400, response.text
    assert key in response.json()["message"].lower() or field["field_name"] in (
        response.json()["message"]
    )


def test_custom_field_messages_are_translated(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)

    response = client.post(
        f"{API}/categories?lang=bn",
        json={
            "name": f"QA Cat {tag()}",
            "category_type_id": category_type["id"],
            "custom_fields": [{"field_name": "Tagline", "field_requiredness": True}],
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["message"] == "'Tagline' আবশ্যক।"

    unknown_type = client.post(
        f"{API}/categories",
        json={
            "name": "QA Cat",
            "category_type_id": category_type["id"],
            "custom_fields": [{"field_name": "X", "field_type": "colour"}],
        },
        headers=headers,
    )
    assert unknown_type.status_code == 422


def test_custom_fields_are_replaced_as_a_set(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(
        client,
        headers,
        category_type["id"],
        custom_fields=[
            {"field_name": "Keep me", "value": "old"},
            {"field_name": "Drop me", "value": "bye"},
        ],
    )
    kept = next(f for f in category["custom_fields"] if f["field_key"] == "keep_me")

    response = client.put(
        f"{API}/categories/{category['id']}/custom-fields",
        json={
            "custom_fields": [
                {"field_name": "Added", "field_type": "boolean", "value": "no"},
                {"id": kept["id"], "field_name": "Keep me", "value": "new"},
            ]
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    fields = response.json()["data"]
    assert [f["field_key"] for f in fields] == ["added", "keep_me"]
    assert fields[1]["id"] == kept["id"]
    assert fields[1]["value"] == "new"
    assert fields[0]["value"] == "false"

    foreign = client.put(
        f"{API}/categories/{category['id']}/custom-fields",
        json={"custom_fields": [{"id": str(uuid.uuid4()), "field_name": "X"}]},
        headers=headers,
    )
    assert foreign.status_code == 400

    duplicate = client.put(
        f"{API}/categories/{category['id']}/custom-fields",
        json={"custom_fields": [{"field_name": "Same"}, {"field_name": "same"}]},
        headers=headers,
    )
    assert duplicate.status_code == 400


def test_a_repeated_name_gets_a_numbered_slug(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    name = f"QA Cat {tag()}"

    first = make_category(client, headers, category_type["id"], name=name)
    second = make_category(client, headers, category_type["id"], name=name)

    assert second["slug"] == f"{first['slug']}-1"
    assert second["sort_order"] == first["sort_order"] + 1

    taken = client.post(
        f"{API}/categories",
        json={
            "name": "Other",
            "category_type_id": category_type["id"],
            "slug": first["slug"],
        },
        headers=headers,
    )
    assert taken.status_code == 409


def test_a_category_name_is_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"], description="EN")

    response = client.patch(
        f"{API}/categories/{category['id']}?lang=bn",
        json={"name": "ওয়েব ডিজাইন", "description": "বাংলা"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["name"] == "ওয়েব ডিজাইন"
    assert response.json()["data"]["status_label"] == "সক্রিয়"

    english = client.get(f"{API}/categories/{category['id']}", headers=headers)
    assert english.json()["data"]["name"] == category["name"]
    assert english.json()["data"]["description"] == "EN"

    # `params` replaces a query string written into the URL, so `lang` goes
    # in with the rest.
    public = client.get(
        f"{API}/public/categories",
        params={"type": category_type["slug"], "lang": "bn"},
    )
    assert public.json()["data"]["items"][0]["name"] == "ওয়েব ডিজাইন"


def test_the_tree_its_branches_and_breadcrumbs(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    root = make_category(client, headers, category_type["id"])
    child = make_category(
        client, headers, category_type["id"], parent_category_id=root["id"]
    )
    grandchild = make_category(
        client, headers, category_type["id"], parent_category_id=child["id"]
    )
    other_root = make_category(client, headers, category_type["id"])

    tree = client.get(
        f"{API}/categories/tree",
        params={"category_type_id": category_type["id"]},
        headers=headers,
    )
    assert tree.status_code == 200
    nodes = tree.json()["data"]
    assert [node["id"] for node in nodes] == [root["id"], other_root["id"]]
    assert nodes[0]["children"][0]["children"][0]["id"] == grandchild["id"]

    ancestors = client.get(
        f"{API}/categories/{grandchild['id']}/ancestors", headers=headers
    )
    assert [a["id"] for a in ancestors.json()["data"]] == [child["id"], root["id"]]

    children = client.get(f"{API}/categories/{root['id']}/children", headers=headers)
    by_parent = client.get(
        f"{API}/categories/by-parent/{root['slug']}", headers=headers
    )
    assert [c["id"] for c in children.json()["data"]] == [child["id"]]
    assert by_parent.json()["data"] == children.json()["data"]

    roots = client.get(
        f"{API}/categories",
        params={"category_type_id": category_type["id"], "roots_only": True},
        headers=headers,
    )
    assert {c["id"] for c in roots.json()["data"]["items"]} == {
        root["id"],
        other_root["id"],
    }

    by_type = client.get(
        f"{API}/categories/by-type/{category_type['slug']}",
        params={"parent_id": child["id"]},
        headers=headers,
    )
    assert by_type.status_code == 200
    assert [c["id"] for c in by_type.json()["data"]["items"]] == [grandchild["id"]]

    unknown = client.get(f"{API}/categories/by-type/qa-type-missing", headers=headers)
    assert unknown.status_code == 404


def test_a_category_cannot_be_moved_under_itself(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    root = make_category(client, headers, category_type["id"])
    child = make_category(
        client, headers, category_type["id"], parent_category_id=root["id"]
    )
    other = make_category(client, headers, category_type["id"])

    under_child = client.put(
        f"{API}/categories/{root['id']}/parent",
        json={"parent_category_id": child["id"]},
        headers=headers,
    )
    assert under_child.status_code == 400

    itself = client.put(
        f"{API}/categories/{root['id']}/parent",
        json={"parent_category_id": root["id"]},
        headers=headers,
    )
    assert itself.status_code == 400

    moved = client.put(
        f"{API}/categories/{child['id']}/parent",
        json={"parent_category_id": other["id"]},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["parent_category_id"] == other["id"]

    to_top = client.put(
        f"{API}/categories/{child['id']}/parent",
        json={"parent_category_id": None},
        headers=headers,
    )
    assert to_top.status_code == 200
    assert to_top.json()["data"]["is_root"] is True
    # Placed after the existing top-level categories.
    assert to_top.json()["data"]["sort_order"] == 2


def test_a_parent_must_be_of_the_same_type(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    first_type = make_type(client, headers)
    second_type = make_type(client, headers)
    foreign_parent = make_category(client, headers, second_type["id"])

    response = client.post(
        f"{API}/categories",
        json={
            "name": "QA Cat",
            "category_type_id": first_type["id"],
            "parent_category_id": foreign_parent["id"],
        },
        headers=headers,
    )

    assert response.status_code == 400


def test_nesting_stops_at_five_levels(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)

    parent_id = None
    for _ in range(5):
        parent_id = make_category(
            client, headers, category_type["id"], parent_category_id=parent_id
        )["id"]

    sixth = client.post(
        f"{API}/categories",
        json={
            "name": "QA Cat",
            "category_type_id": category_type["id"],
            "parent_category_id": parent_id,
        },
        headers=headers,
    )
    assert sixth.status_code == 400

    # A branch moved under a deep category takes its own depth with it.
    deep = make_category(client, headers, category_type["id"])
    branch = make_category(client, headers, category_type["id"])
    make_category(client, headers, category_type["id"], parent_category_id=branch["id"])
    # `chain` ends at level 4: the branch would land at 5, its child at 6.
    chain = deep["id"]
    for _ in range(3):
        chain = make_category(
            client, headers, category_type["id"], parent_category_id=chain
        )["id"]

    too_deep = client.put(
        f"{API}/categories/{branch['id']}/parent",
        json={"parent_category_id": chain},
        headers=headers,
    )
    assert too_deep.status_code == 400, too_deep.text


def test_siblings_are_reordered(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    first, second, third = (
        make_category(client, headers, category_type["id"]) for _ in range(3)
    )
    order = [third["id"], first["id"], second["id"]]

    response = client.post(
        f"{API}/categories/{first['id']}/reorder", json={"ids": order}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert [c["id"] for c in response.json()["data"]] == order
    assert [c["sort_order"] for c in response.json()["data"]] == [0, 1, 2]

    missing = client.post(
        f"{API}/categories/{first['id']}/reorder",
        json={"ids": order[:2]},
        headers=headers,
    )
    assert missing.status_code == 400

    repeated = client.post(
        f"{API}/categories/{first['id']}/reorder",
        json={"ids": [first["id"], first["id"]]},
        headers=headers,
    )
    assert repeated.status_code == 422


def test_a_category_moves_to_another_type_only_without_children(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    first_type = make_type(client, headers)
    second_type = make_type(client, headers)
    parent = make_category(client, headers, first_type["id"])
    make_category(client, headers, first_type["id"], parent_category_id=parent["id"])
    loner = make_category(client, headers, first_type["id"])

    refused = client.patch(
        f"{API}/categories/{parent['id']}",
        json={"category_type_id": second_type["id"]},
        headers=headers,
    )
    assert refused.status_code == 400

    moved = client.patch(
        f"{API}/categories/{loner['id']}",
        json={"category_type_id": second_type["id"], "is_featured": True},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["category_type"]["id"] == second_type["id"]
    assert moved.json()["data"]["is_featured"] is True


def test_a_category_with_children_cannot_be_deleted(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    parent = make_category(client, headers, category_type["id"])
    child = make_category(
        client, headers, category_type["id"], parent_category_id=parent["id"]
    )

    refused = client.delete(f"{API}/categories/{parent['id']}?lang=bn", headers=headers)
    assert refused.status_code == 409
    assert "সাব-ক্যাটাগরি" in refused.json()["message"]

    assert (
        client.delete(f"{API}/categories/{child['id']}", headers=headers).status_code
        == 200
    )
    assert (
        client.delete(f"{API}/categories/{parent['id']}", headers=headers).status_code
        == 200
    )

    # The child waits for its parent.
    early = client.post(f"{API}/categories/{child['id']}/restore", headers=headers)
    assert early.status_code == 409

    restored = client.post(f"{API}/categories/{parent['id']}/restore", headers=headers)
    assert restored.status_code == 200
    assert (
        client.post(
            f"{API}/categories/{child['id']}/restore", headers=headers
        ).status_code
        == 200
    )


# -- Images ---------------------------------------------------------------


def test_a_category_image_is_uploaded_into_the_library(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])

    first = client.post(
        f"{API}/categories/{category['id']}/image",
        files={"file": (qa_file("cover.png"), PNG, "image/png")},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    first_url = data["image"]
    assert first_url.startswith("/media/library/")
    assert first_url.endswith(".png")
    assert data["image_media"]["url"] == first_url
    assert stored_file(first_url).read_bytes() == PNG

    # It is a library file like any other, and served from `/media`.
    in_library = client.get(f"{API}/media/{data['image_media_id']}", headers=headers)
    assert in_library.status_code == 200
    served = client.get(first_url)
    assert served.status_code == 200
    assert served.content == PNG
    assert served.headers["x-content-type-options"] == "nosniff"

    second = client.post(
        f"{API}/categories/{category['id']}/image",
        files={"file": (qa_file("cover.gif"), GIF, "image/gif")},
        headers=headers,
    )
    second_url = second.json()["data"]["image"]
    assert second_url != first_url
    # The picture it replaced stays in the library, now unused.
    assert stored_file(first_url).exists()
    usage = client.get(f"{API}/media/{data['image_media_id']}/usage", headers=headers)
    assert usage.json()["data"] == []

    removed = client.delete(f"{API}/categories/{category['id']}/image", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["data"]["image"] is None
    assert removed.json()["data"]["image_media_id"] is None
    assert stored_file(second_url).exists()


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("logo.svg", b"<svg></svg>"),
        ("page.png", b"<html><script></script></html>"),
        ("empty.png", b""),
        ("notes.pdf", b"%PDF-1.7\n"),
        ("", PNG),
    ],
)
def test_only_real_images_become_a_category_image(
    client: TestClient,
    auth_headers: Headers,
    filename: str,
    content: bytes,
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])

    response = client.post(
        f"{API}/categories/{category['id']}/image",
        files={"file": (qa_file(filename) if filename else "", content, "image/png")},
        headers=headers,
    )

    assert response.status_code == 422, response.text


def test_an_image_too_large_is_refused(
    client: TestClient, auth_headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])
    monkeypatch.setattr(settings, "max_image_size_mb", 0)

    response = client.post(
        f"{API}/categories/{category['id']}/image",
        params={"lang": "bn"},
        files={"file": (qa_file("big.png"), PNG, "image/png")},
        headers=headers,
    )

    assert response.status_code == 422
    assert "MB সীমার" in response.json()["message"]


def test_uploading_a_category_image_takes_media_create(
    client: TestClient, auth_headers: Headers
) -> None:
    category_type = make_type(client, auth_headers(ADMIN))
    category = make_category(client, auth_headers(ADMIN), category_type["id"])

    for account in (SUPPORT, CUSTOMER):
        response = client.post(
            f"{API}/categories/{category['id']}/image",
            files={"file": (qa_file("cover.png"), PNG, "image/png")},
            headers=auth_headers(account),
        )
        assert response.status_code == 403, account

    editor = client.post(
        f"{API}/categories/{category['id']}/image",
        files={"file": (qa_file("cover.png"), PNG, "image/png")},
        headers=auth_headers(EDITOR),
    )
    assert editor.status_code == 200, editor.text


def test_a_library_image_serves_a_category_and_its_fields(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    media = upload_to_library(client, headers)

    category = make_category(
        client,
        headers,
        category_type["id"],
        image_media_id=media["id"],
        custom_fields=[
            {"field_name": "Banner", "field_type": "image", "value": media["url"]}
        ],
    )
    assert category["image"] == media["url"]
    assert category["image_media"]["id"] == media["id"]

    usage = client.get(f"{API}/media/{media['id']}/usage", headers=headers)
    assert sorted(use["kind"] for use in usage.json()["data"]) == [
        "category_field",
        "category_image",
    ]
    assert {use["record_id"] for use in usage.json()["data"]} == {category["id"]}

    # The website sees the picture, without the library's bookkeeping.
    public = client.get(
        f"{API}/public/categories",
        params={"type": category_type["slug"]},
    )
    (shown,) = public.json()["data"]["items"]
    assert shown["image"] == media["url"]
    assert "created_by" not in shown["image_media"]

    cleared = client.patch(
        f"{API}/categories/{category['id']}",
        json={"image_media_id": None, "custom_fields": []},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["data"]["image"] is None
    usage = client.get(f"{API}/media/{media['id']}/usage", headers=headers)
    assert usage.json()["data"] == []


def test_a_category_image_must_be_a_library_picture(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    document = upload_to_library(client, headers, "notes.pdf", b"%PDF-1.7\n")
    payload = {"name": f"QA Cat {tag()}", "category_type_id": category_type["id"]}

    unknown = client.post(
        f"{API}/categories",
        params={"lang": "bn"},
        json=payload | {"image_media_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert unknown.status_code == 400
    assert "মিডিয়া লাইব্রেরিতে" in unknown.json()["message"]

    wrong_kind = client.post(
        f"{API}/categories",
        json=payload | {"image_media_id": document["id"]},
        headers=headers,
    )
    assert wrong_kind.status_code == 400
    assert "Image" in wrong_kind.json()["message"]


def test_a_library_image_is_chosen_for_a_category(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])
    photo = upload_to_library(client, headers)
    url = f"{API}/categories/{category['id']}/image"

    # The editor chooses an image someone else uploaded: they view it all.
    chosen = client.put(
        url, json={"media_id": photo["id"]}, headers=auth_headers(EDITOR)
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["data"]["image"] == photo["url"]
    assert chosen.json()["data"]["image_media_id"] == photo["id"]

    again = client.put(url, json={"media_id": photo["id"]}, headers=headers)
    assert again.status_code == 200
    usage = client.get(f"{API}/media/{photo['id']}/usage", headers=headers)
    assert [use["kind"] for use in usage.json()["data"]] == ["category_image"]


def test_only_a_library_picture_can_be_chosen(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])
    document = upload_to_library(client, headers, "notes.pdf", b"%PDF-1.7\n")
    url = f"{API}/categories/{category['id']}/image"

    wrong_kind = client.put(
        url, params={"lang": "bn"}, json={"media_id": document["id"]}, headers=headers
    )
    assert wrong_kind.status_code == 400
    assert "ছবি" in wrong_kind.json()["message"]

    unknown = client.put(url, json={"media_id": str(uuid.uuid4())}, headers=headers)
    assert unknown.status_code == 400

    blank = client.put(url, params={"lang": "bn"}, json={}, headers=headers)
    assert blank.status_code == 422
    assert blank.json()["errors"][0]["field"] == "body.media_id"


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_choosing_a_category_image_takes_category_update(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    category = make_category(client, headers, category_type["id"])
    photo = upload_to_library(client, headers)

    response = client.put(
        f"{API}/categories/{category['id']}/image",
        json={"media_id": photo["id"]},
        headers=auth_headers(account),
    )

    assert response.status_code == 403


# -- Public reads ---------------------------------------------------------


def test_the_website_sees_only_active_categories(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    category_type = make_type(client, headers)
    parent = make_category(
        client,
        headers,
        category_type["id"],
        custom_fields=[{"field_name": "Heading", "value": "Pick one"}],
    )
    shown = make_category(
        client, headers, category_type["id"], parent_category_id=parent["id"]
    )
    make_category(
        client,
        headers,
        category_type["id"],
        parent_category_id=parent["id"],
        status="inactive",
    )

    listed = client.get(f"{API}/public/categories", params={"parent": parent["slug"]})
    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()["data"]["items"]] == [shown["id"]]

    page = client.get(f"{API}/public/categories/{parent['slug']}?lang=bn")
    assert page.status_code == 200
    data = page.json()["data"]
    assert data["parent"]["custom_fields"] == {"heading": "Pick one"}
    assert [c["id"] for c in data["items"]] == [shown["id"]]
    assert data["meta"]["total_items"] == 1

    # Hiding the type hides everything in it.
    client.patch(
        f"{API}/category-types/{category_type['id']}",
        json={"status": "inactive"},
        headers=headers,
    )
    assert client.get(f"{API}/public/categories/{parent['slug']}").status_code == 404
    gone = client.get(
        f"{API}/public/categories", params={"type": category_type["slug"]}
    )
    assert gone.status_code == 404
