"""Menus: navigations, the tree of their items, pictures and the website's view.

A navigation is a category of the seeded Menu Category type, so the tests
make theirs as `qa-cat-` categories; the cleanup removes the items filed
under them first.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.menus.constants import MAX_MENU_DEPTH, MENU_CATEGORY_TYPE_ID
from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    qa_file,
    remove_test_categories,
    remove_test_media,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

MENU_TYPE = str(MENU_CATEGORY_TYPE_ID)
PDF = b"%PDF-1.7\n%test\n"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the navigations, items, types and files this module made."""
    yield
    await remove_test_categories(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def make_navigation(client: TestClient, headers: dict, **extra) -> dict:
    """A category of the Menu Category type: one navigation."""
    payload = {"name": f"QA Cat {tag()}", "category_type_id": MENU_TYPE, **extra}
    response = client.post(f"{API}/categories", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def make_menu(client: TestClient, headers: dict, navigation_id: str, **extra) -> dict:
    payload = {"title": f"QA Item {tag()}", "menu_category_id": navigation_id, **extra}
    response = client.post(f"{API}/menus", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def upload(client: TestClient, headers: dict, name: str, content: bytes) -> dict:
    response = client.post(
        f"{API}/media",
        files={"file": (qa_file(name), content, "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def titles(nodes: list[dict]) -> list[str]:
    return [node["title"] for node in nodes]


# -- The navigations ---------------------------------------------------------


def test_the_menu_taxonomy_is_seeded(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(
        f"{API}/category-types/{MENU_TYPE}",
        params={"lang": "bn"},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 200
    taxonomy = response.json()["data"]
    assert taxonomy["slug"] == "menu-type"
    assert taxonomy["name"] == "মেনু ক্যাটাগরি"


def test_the_navigations_are_listed_for_menu_editors(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    active = make_navigation(client, admin)
    retired = make_navigation(client, admin, status="inactive")
    editor = auth_headers(EDITOR)

    every = client.get(f"{API}/menus/categories", headers=editor)
    assert every.status_code == 200
    listed = {item["id"]: item for item in every.json()["data"]}
    assert {active["id"], retired["id"]} <= set(listed)
    assert listed[retired["id"]]["status_label"] == "Inactive"

    only_active = client.get(
        f"{API}/menus/categories",
        params={"active_only": True, "lang": "bn"},
        headers=editor,
    )
    assert only_active.json()["message"] == "মেনুর তালিকা আনা হয়েছে।"
    ids = {item["id"] for item in only_active.json()["data"]}
    assert active["id"] in ids
    assert retired["id"] not in ids


def test_an_item_needs_an_active_navigation(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]
    not_a_menu = client.post(
        f"{API}/categories",
        json={"name": f"QA Cat {tag()}", "category_type_id": other_type["id"]},
        headers=headers,
    ).json()["data"]
    retired = make_navigation(client, headers, status="inactive")

    for navigation_id, expected in (
        (not_a_menu["id"], "is not a menu"),
        (retired["id"], "is inactive"),
        (str(uuid.uuid4()), "There is no menu category"),
    ):
        response = client.post(
            f"{API}/menus",
            json={"title": "QA Item", "menu_category_id": navigation_id},
            headers=headers,
        )
        assert response.status_code == 400, navigation_id
        assert expected in response.json()["message"]

    tree = client.get(
        f"{API}/menus/tree",
        params={"menu_category_id": not_a_menu["id"], "lang": "bn"},
        headers=headers,
    )
    assert tree.status_code == 400
    assert "কোনো মেনু নয়" in tree.json()["message"]


# -- Building a menu ---------------------------------------------------------


def test_a_menu_is_built_listed_and_fetched(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    home = make_menu(
        client, headers, navigation["id"], title="Home", link="/", icon="home"
    )
    about = make_menu(
        client,
        headers,
        navigation["id"],
        title="About",
        link="/about",
        description="Who we are.",
    )
    team = make_menu(
        client,
        headers,
        navigation["id"],
        title="Team",
        link="/about/team",
        parent_id=about["id"],
    )

    assert (home["sort_order"], about["sort_order"], team["sort_order"]) == (0, 1, 0)
    assert home["icon"] == "home"
    assert about["menu_category"]["id"] == navigation["id"]
    assert about["status_label"] == "Active"
    assert (about["is_root"], team["is_root"]) == (True, False)

    def listed(**params) -> list[str]:
        response = client.get(
            f"{API}/menus",
            params={"menu_category_id": navigation["id"], **params},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return titles(response.json()["data"]["items"])

    assert sorted(listed()) == ["About", "Home", "Team"]
    assert listed(roots_only=True) == ["Home", "About"]
    assert listed(parent_id=about["id"]) == ["Team"]
    assert listed(search="/about/team") == ["Team"]
    assert listed(status="active", sort_by="title", sort_order="desc") == [
        "Team",
        "Home",
        "About",
    ]

    fetched = client.get(f"{API}/menus/{about['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["data"]["description"] == "Who we are."

    children = client.get(f"{API}/menus/{about['id']}/children", headers=headers)
    assert titles(children.json()["data"]) == ["Team"]
    ancestors = client.get(f"{API}/menus/{team['id']}/ancestors", headers=headers)
    assert titles(ancestors.json()["data"]) == ["About"]

    tree = client.get(
        f"{API}/menus/tree",
        params={"menu_category_id": navigation["id"]},
        headers=headers,
    )
    assert tree.status_code == 200
    nodes = tree.json()["data"]
    assert titles(nodes) == ["Home", "About"]
    assert titles(nodes[1]["children"]) == ["Team"]
    assert nodes[0]["status"] == "active"


def test_items_are_reordered_and_moved(
    client: TestClient, auth_headers: Headers
) -> None:
    navigation = make_navigation(client, auth_headers(ADMIN))
    editor = auth_headers(EDITOR)
    first, second, third = (
        make_menu(client, editor, navigation["id"], title=title)
        for title in ("First", "Second", "Third")
    )

    reordered = client.post(
        f"{API}/menus/{first['id']}/reorder",
        json={"ids": [third["id"], first["id"], second["id"]]},
        headers=editor,
    )
    assert reordered.status_code == 200, reordered.text
    assert titles(reordered.json()["data"]) == ["Third", "First", "Second"]
    assert [item["sort_order"] for item in reordered.json()["data"]] == [0, 1, 2]

    moved = client.put(
        f"{API}/menus/{second['id']}/parent",
        json={"parent_id": first["id"]},
        headers=editor,
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["data"]["parent_id"], moved.json()["data"]["sort_order"]) == (
        first["id"],
        0,
    )

    back = client.put(
        f"{API}/menus/{second['id']}/parent", json={"parent_id": None}, headers=editor
    )
    assert back.json()["data"]["parent_id"] is None
    assert back.json()["data"]["sort_order"] == 2

    patched = client.patch(
        f"{API}/menus/{third['id']}",
        params={"lang": "bn"},
        json={"parent_id": first["id"], "link": "#contact", "status": "inactive"},
        headers=editor,
    )
    assert patched.status_code == 200, patched.text
    data = patched.json()["data"]
    assert (data["parent_id"], data["sort_order"], data["link"]) == (
        first["id"],
        0,
        "#contact",
    )
    assert data["status_label"] == "নিষ্ক্রিয়"
    assert patched.json()["message"] == "মেনু আইটেম হালনাগাদ হয়েছে।"


def test_the_tree_keeps_its_shape(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    elsewhere = make_navigation(client, headers)
    top = make_menu(client, headers, navigation["id"])
    foreign = make_menu(client, headers, elsewhere["id"])

    other_menu = client.post(
        f"{API}/menus",
        params={"lang": "bn"},
        json={
            "title": "QA Item",
            "menu_category_id": navigation["id"],
            "parent_id": foreign["id"],
        },
        headers=headers,
    )
    assert other_menu.status_code == 400
    assert "একই মেনুর" in other_menu.json()["message"]

    own = client.put(
        f"{API}/menus/{top['id']}/parent",
        json={"parent_id": top["id"]},
        headers=headers,
    )
    assert own.status_code == 400

    chain = [top]
    for _ in range(MAX_MENU_DEPTH - 1):
        chain.append(
            make_menu(client, headers, navigation["id"], parent_id=chain[-1]["id"])
        )
    too_deep = client.post(
        f"{API}/menus",
        json={
            "title": "QA Item",
            "menu_category_id": navigation["id"],
            "parent_id": chain[-1]["id"],
        },
        headers=headers,
    )
    assert too_deep.status_code == 400
    assert f"{MAX_MENU_DEPTH} levels" in too_deep.json()["message"]

    ring = client.put(
        f"{API}/menus/{top['id']}/parent",
        json={"parent_id": chain[2]["id"]},
        headers=headers,
    )
    assert ring.status_code == 400
    assert "sits under" in ring.json()["message"]

    with_children = client.patch(
        f"{API}/menus/{top['id']}",
        json={"menu_category_id": elsewhere["id"]},
        headers=headers,
    )
    assert with_children.status_code == 400

    mismatch = client.post(
        f"{API}/menus/{chain[1]['id']}/reorder",
        json={"ids": [chain[1]["id"], foreign["id"]]},
        headers=headers,
    )
    assert mismatch.status_code == 400


def test_a_leaf_changes_navigation_and_goes_last(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    elsewhere = make_navigation(client, headers)
    make_menu(client, headers, elsewhere["id"])
    leaf = make_menu(client, headers, navigation["id"])

    moved = client.patch(
        f"{API}/menus/{leaf['id']}",
        json={"menu_category_id": elsewhere["id"]},
        headers=headers,
    )

    assert moved.status_code == 200, moved.text
    assert moved.json()["data"]["menu_category"]["id"] == elsewhere["id"]
    assert moved.json()["data"]["sort_order"] == 1


def test_a_menu_item_is_validated(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)

    for payload, field in (
        ({"title": "X", "link": "javascript:alert(1)"}, "body.link"),
        ({"title": "   "}, "body.title"),
        ({"title": "X", "sort_order": -1}, "body.sort_order"),
    ):
        response = client.post(
            f"{API}/menus",
            params={"lang": "bn"},
            json={"menu_category_id": navigation["id"], **payload},
            headers=headers,
        )
        assert response.status_code == 422, payload
        assert response.json()["errors"][0]["field"] == field

    unsafe = client.post(
        f"{API}/menus",
        params={"lang": "bn"},
        json={"menu_category_id": navigation["id"], "title": "X", "link": "data:x"},
        headers=headers,
    )
    assert "দিয়ে শুরু হতে হবে" in unsafe.json()["errors"][0]["message"]

    missing = client.post(f"{API}/menus", json={"title": "X"}, headers=headers)
    assert missing.status_code == 422


# -- Language ------------------------------------------------------------------


def test_titles_are_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    item = make_menu(
        client, headers, navigation["id"], title="About", description="Who we are."
    )

    updated = client.patch(
        f"{API}/menus/{item['id']}",
        params={"lang": "bn"},
        json={"title": "আমাদের সম্পর্কে"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["title"] == "আমাদের সম্পর্কে"

    english = client.get(f"{API}/menus/{item['id']}", headers=headers)
    assert english.json()["data"]["title"] == "About"
    bengali = client.get(
        f"{API}/menus/{item['id']}", params={"lang": "bn"}, headers=headers
    )
    assert bengali.json()["data"]["title"] == "আমাদের সম্পর্কে"
    # No Bengali description yet: the default language stands in.
    assert bengali.json()["data"]["description"] == "Who we are."

    public = client.get(
        f"{API}/public/menus/{navigation['slug']}", params={"lang": "bn"}
    )
    assert titles(public.json()["data"]) == ["আমাদের সম্পর্কে"]


# -- Deleting and restoring ------------------------------------------------------


def test_a_branch_is_deleted_leaves_first_and_restored_top_first(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    parent = make_menu(client, headers, navigation["id"], title="Parent")
    child = make_menu(client, headers, navigation["id"], parent_id=parent["id"])

    refused = client.delete(f"{API}/menus/{parent['id']}", headers=headers)
    assert refused.status_code == 409
    assert "1 child item" in refused.json()["message"]

    assert (
        client.delete(f"{API}/menus/{child['id']}", headers=headers).status_code == 200
    )
    deleted = client.delete(f"{API}/menus/{parent['id']}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"{API}/menus/{parent['id']}", headers=headers).status_code == 404

    waits = client.post(
        f"{API}/menus/{child['id']}/restore", params={"lang": "bn"}, headers=headers
    )
    assert waits.status_code == 409
    assert "আগে সেটি পুনরুদ্ধার করুন" in waits.json()["message"]

    restored = client.post(f"{API}/menus/{parent['id']}/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    again = client.post(f"{API}/menus/{child['id']}/restore", headers=headers)
    assert again.status_code == 200
    assert again.json()["data"]["parent_id"] == parent["id"]


def test_a_navigation_holding_items_stays(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    item = make_menu(client, headers, navigation["id"])
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]

    refused = client.delete(f"{API}/categories/{navigation['id']}", headers=headers)
    assert refused.status_code == 409
    assert "1 menu item" in refused.json()["message"]
    moved = client.patch(
        f"{API}/categories/{navigation['id']}",
        json={"category_type_id": other_type["id"]},
        headers=headers,
    )
    assert moved.status_code == 400

    client.delete(f"{API}/menus/{item['id']}", headers=headers)
    deleted = client.delete(f"{API}/categories/{navigation['id']}", headers=headers)
    assert deleted.status_code == 200, deleted.text

    waits = client.post(f"{API}/menus/{item['id']}/restore", headers=headers)
    assert waits.status_code == 409
    assert "is deleted" in waits.json()["message"]


# -- Pictures --------------------------------------------------------------------


def test_an_items_picture_comes_from_the_media_library(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    item = make_menu(client, headers, navigation["id"], title="Shop")
    photo = upload(client, headers, "icon.png", png(16, 16))

    chosen = client.put(
        f"{API}/menus/{item['id']}/image",
        json={"media_id": photo["id"]},
        headers=headers,
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["data"]["image"] == photo["url"]
    assert chosen.json()["data"]["image_media"]["id"] == photo["id"]

    usage = client.get(
        f"{API}/media/{photo['id']}/usage", params={"lang": "bn"}, headers=headers
    )
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"], use["name"], use["slug"]) == (
        "menu_image",
        item["id"],
        "Shop",
        None,
    )
    assert use["kind_label"] == "মেনু আইটেমের ছবি"
    assert client.delete(f"{API}/media/{photo['id']}", headers=headers).status_code == (
        409
    )

    uploaded = client.post(
        f"{API}/menus/{item['id']}/image",
        files={"file": (qa_file("new.png"), png(8, 8), "image/png")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["data"]["image"] not in (None, photo["url"])

    cleared = client.delete(f"{API}/menus/{item['id']}/image", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["data"]["image"] is None

    with_picture = make_menu(
        client, headers, navigation["id"], image_media_id=photo["id"]
    )
    assert with_picture["image"] == photo["url"]


def test_a_document_is_not_a_picture(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    item = make_menu(client, headers, navigation["id"])
    notes = upload(client, headers, "notes.pdf", PDF)

    response = client.put(
        f"{API}/menus/{item['id']}/image",
        json={"media_id": notes["id"]},
        headers=headers,
    )

    assert response.status_code == 400


# -- Access ------------------------------------------------------------------------


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_menus_are_closed_to_roles_without_menu_access(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(account)

    assert client.get(f"{API}/menus", headers=headers).status_code == 403
    assert client.get(f"{API}/menus/categories", headers=headers).status_code == 403
    refused = client.post(
        f"{API}/menus",
        params={"lang": "bn"},
        json={"title": "QA Item", "menu_category_id": str(uuid.uuid4())},
        headers=headers,
    )
    assert refused.status_code == 403


def test_a_content_editor_arranges_menus_but_does_not_delete(
    client: TestClient, auth_headers: Headers
) -> None:
    navigation = make_navigation(client, auth_headers(ADMIN))
    editor = auth_headers(EDITOR)
    item = make_menu(client, editor, navigation["id"])

    refused = client.delete(f"{API}/menus/{item['id']}", headers=editor)
    assert refused.status_code == 403
    restore = client.post(f"{API}/menus/{item['id']}/restore", headers=editor)
    assert restore.status_code == 403


# -- The website -----------------------------------------------------------------


def test_the_website_reads_an_active_navigation(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    navigation = make_navigation(client, headers)
    make_menu(client, headers, navigation["id"], title="Home", link="/")
    about = make_menu(client, headers, navigation["id"], title="About")
    make_menu(client, headers, navigation["id"], title="Team", parent_id=about["id"])
    hidden = make_menu(client, headers, navigation["id"], title="Hidden")
    make_menu(client, headers, navigation["id"], title="Under", parent_id=hidden["id"])
    client.patch(
        f"{API}/menus/{hidden['id']}", json={"status": "inactive"}, headers=headers
    )

    response = client.get(f"{API}/public/menus/{navigation['slug']}")
    assert response.status_code == 200, response.text
    nodes = response.json()["data"]
    assert titles(nodes) == ["Home", "About"]
    assert titles(nodes[1]["children"]) == ["Team"]
    assert nodes[0]["link"] == "/"
    assert "status" not in nodes[0]

    in_bengali = client.get(
        f"{API}/public/menus/{navigation['slug']}", params={"lang": "bn"}
    )
    assert in_bengali.json()["message"] == "মেনু আনা হয়েছে।"


def test_the_website_sees_no_other_navigation(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    retired = make_navigation(client, headers, status="inactive")
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]
    not_a_menu = client.post(
        f"{API}/categories",
        json={"name": f"QA Cat {tag()}", "category_type_id": other_type["id"]},
        headers=headers,
    ).json()["data"]

    for slug in (retired["slug"], not_a_menu["slug"], f"qa-cat-missing-{tag()}"):
        response = client.get(f"{API}/public/menus/{slug}", params={"lang": "bn"})
        assert response.status_code == 404, slug
