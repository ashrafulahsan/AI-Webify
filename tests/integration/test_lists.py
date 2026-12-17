"""Lists: their forms (fields), their items and answers, and the website's view.

A list is a category of the seeded List Category type, so the tests make
theirs as `qa-cat-` categories; the cleanup removes the items, answers and
fields filed under them first.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.lists.constants import LIST_CATEGORY_TYPE_ID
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

LIST_TYPE = str(LIST_CATEGORY_TYPE_ID)
PDF = b"%PDF-1.7\n%test\n"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the lists, fields, items, types and files this module made."""
    yield
    await remove_test_categories(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def make_list(client: TestClient, headers: dict, **extra) -> dict:
    """A category of the List Category type: one list."""
    payload = {"name": f"QA Cat {tag()}", "category_type_id": LIST_TYPE, **extra}
    response = client.post(f"{API}/categories", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def make_field(client: TestClient, headers: dict, list_id: str, **extra) -> dict:
    payload = {"field_name": f"Field {tag()}", "list_category_id": list_id, **extra}
    response = client.post(f"{API}/list-fields", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def make_item(client: TestClient, headers: dict, list_id: str, **extra) -> dict:
    payload = {"title": f"QA Item {tag()}", "list_category_id": list_id, **extra}
    response = client.post(f"{API}/list-items", json=payload, headers=headers)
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


def answers(item: dict) -> dict:
    return {value["field_key"]: value["value"] for value in item["values"]}


def other_category(client: TestClient, headers: dict) -> dict:
    """A category of a type that is not the List Category type."""
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]
    response = client.post(
        f"{API}/categories",
        json={"name": f"QA Cat {tag()}", "category_type_id": other_type["id"]},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


# -- The lists ------------------------------------------------------------------


def test_the_list_taxonomy_is_seeded(client: TestClient, auth_headers: Headers) -> None:
    response = client.get(
        f"{API}/category-types/{LIST_TYPE}",
        params={"lang": "bn"},
        headers=auth_headers(ADMIN),
    )

    assert response.status_code == 200
    taxonomy = response.json()["data"]
    assert taxonomy["slug"] == "list-type"
    assert taxonomy["name"] == "তালিকা ক্যাটাগরি"


def test_the_lists_are_listed_with_what_they_hold(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    faq = make_list(client, admin, description="Questions people ask.")
    retired = make_list(client, admin, status="inactive")
    make_field(client, admin, faq["id"], field_key="answer")
    make_item(client, admin, faq["id"])
    make_item(client, admin, faq["id"])
    editor = auth_headers(EDITOR)

    every = client.get(f"{API}/lists", headers=editor)
    assert every.status_code == 200, every.text
    listed = {item["id"]: item for item in every.json()["data"]}
    assert (listed[faq["id"]]["field_count"], listed[faq["id"]]["item_count"]) == (
        1,
        2,
    )
    assert listed[faq["id"]]["description"] == "Questions people ask."
    assert listed[retired["id"]]["status_label"] == "Inactive"

    only_active = client.get(
        f"{API}/lists", params={"active_only": True, "lang": "bn"}, headers=editor
    )
    assert only_active.json()["message"] == "তালিকাগুলো আনা হয়েছে।"
    ids = {item["id"] for item in only_active.json()["data"]}
    assert faq["id"] in ids
    assert retired["id"] not in ids


def test_fields_and_items_need_an_active_list(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    not_a_list = other_category(client, headers)
    retired = make_list(client, headers, status="inactive")

    for list_id, expected in (
        (not_a_list["id"], "is not a list"),
        (retired["id"], "is inactive"),
        (str(uuid.uuid4()), "There is no list"),
    ):
        for path, payload in (
            ("list-items", {"title": "QA Item"}),
            ("list-fields", {"field_name": "Question"}),
        ):
            response = client.post(
                f"{API}/{path}",
                json={"list_category_id": list_id, **payload},
                headers=headers,
            )
            assert response.status_code == 400, (path, list_id)
            assert expected in response.json()["message"]

    in_bengali = client.get(
        f"{API}/lists/{not_a_list['id']}/form",
        params={"lang": "bn"},
        headers=headers,
    )
    assert in_bengali.status_code == 400
    assert "কোনো তালিকা নয়" in in_bengali.json()["message"]


# -- The form -----------------------------------------------------------------


def test_a_form_is_designed_listed_and_reordered(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    question = make_field(
        client, headers, faq["id"], field_name="Question", field_requiredness=True
    )
    size = make_field(
        client,
        headers,
        faq["id"],
        field_name="Shirt size",
        field_type="select",
        options=[" S ", "M", "S"],
    )
    note = make_field(client, headers, faq["id"], field_name="Note")

    assert (question["field_key"], size["field_key"]) == ("question", "shirt_size")
    assert [question["sort_order"], size["sort_order"], note["sort_order"]] == [
        0,
        1,
        2,
    ]
    assert size["options"] == ["S", "M"]
    assert question["list_category"]["id"] == faq["id"]
    assert question["status_label"] == "Active"

    taken = client.post(
        f"{API}/list-fields",
        params={"lang": "bn"},
        json={"list_category_id": faq["id"], "field_name": "Question"},
        headers=headers,
    )
    assert taken.status_code == 409
    assert "question" in taken.json()["message"]

    def listed(**params) -> list[str]:
        response = client.get(
            f"{API}/list-fields",
            params={"list_category_id": faq["id"], **params},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return [field["field_key"] for field in response.json()["data"]["items"]]

    assert listed() == ["question", "shirt_size", "note"]
    assert listed(required_only=True) == ["question"]
    assert listed(field_type="select") == ["shirt_size"]
    assert listed(search="shirt") == ["shirt_size"]
    assert listed(sort_by="field_key", sort_order="desc") == [
        "shirt_size",
        "question",
        "note",
    ]

    fetched = client.get(f"{API}/list-fields/{size['id']}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["data"]["field_name"] == "Shirt size"

    reordered = client.post(
        f"{API}/list-fields/{note['id']}/reorder",
        params={"lang": "bn"},
        json={"ids": [note["id"], question["id"], size["id"]]},
        headers=headers,
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["message"] == "তালিকার ফিল্ডগুলোর ক্রম বদলানো হয়েছে।"
    assert [field["id"] for field in reordered.json()["data"]] == [
        note["id"],
        question["id"],
        size["id"],
    ]
    mismatch = client.post(
        f"{API}/list-fields/{note['id']}/reorder",
        json={"ids": [note["id"]]},
        headers=headers,
    )
    assert mismatch.status_code == 400

    retired = client.patch(
        f"{API}/list-fields/{note['id']}",
        json={"status": "inactive"},
        headers=headers,
    )
    assert retired.status_code == 200, retired.text
    form = client.get(
        f"{API}/lists/{faq['id']}/form", params={"lang": "bn"}, headers=headers
    )
    assert form.status_code == 200
    assert form.json()["message"] == "তালিকার ফর্ম আনা হয়েছে।"
    assert [field["field_key"] for field in form.json()["data"]] == [
        "question",
        "shirt_size",
    ]


def test_field_names_are_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    question = make_field(client, headers, faq["id"], field_name="Question")

    updated = client.patch(
        f"{API}/list-fields/{question['id']}",
        params={"lang": "bn"},
        json={"field_name": "প্রশ্ন"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["field_name"] == "প্রশ্ন"
    assert updated.json()["message"] == "তালিকার ফিল্ড হালনাগাদ হয়েছে।"

    english = client.get(f"{API}/list-fields/{question['id']}", headers=headers)
    assert english.json()["data"]["field_name"] == "Question"
    assert english.json()["data"]["field_key"] == "question"


def test_an_answered_field_keeps_its_shape(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    team = make_list(client, headers)
    size = make_field(
        client,
        headers,
        faq["id"],
        field_name="Size",
        field_type="select",
        options=["S", "M", "L"],
    )
    item = make_item(
        client, headers, faq["id"], values=[{"field_key": "size", "value": "L"}]
    )

    for change, words in (
        ({"field_type": "text"}, "type cannot change"),
        ({"list_category_id": team["id"]}, "cannot move"),
        ({"options": ["S", "M"]}, "option cannot be removed"),
    ):
        refused = client.patch(
            f"{API}/list-fields/{size['id']}", json=change, headers=headers
        )
        assert refused.status_code == 409, change
        assert words in refused.json()["message"]

    grown = client.patch(
        f"{API}/list-fields/{size['id']}",
        json={"options": ["S", "M", "L", "XL"]},
        headers=headers,
    )
    assert grown.status_code == 200
    assert grown.json()["data"]["options"] == ["S", "M", "L", "XL"]

    # A deleted item's answers still count: a restore must find its field.
    client.delete(f"{API}/list-items/{item['id']}", headers=headers)
    kept = client.delete(
        f"{API}/list-fields/{size['id']}", params={"lang": "bn"}, headers=headers
    )
    assert kept.status_code == 409
    assert "নিষ্ক্রিয় করুন" in kept.json()["message"]


def test_a_ticked_checkbox_option_stays(
    client: TestClient, auth_headers: Headers
) -> None:
    """A checkbox answer is a JSON array, so "in use" looks inside it."""
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    tags = make_field(
        client,
        headers,
        faq["id"],
        field_name="Tags",
        field_type="checkbox",
        options=["billing", "account", "shipping"],
    )
    make_item(
        client,
        headers,
        faq["id"],
        values=[{"field_key": "tags", "value": ["billing", "account"]}],
    )

    refused = client.patch(
        f"{API}/list-fields/{tags['id']}",
        params={"lang": "bn"},
        json={"options": ["billing", "shipping"]},
        headers=headers,
    )
    assert refused.status_code == 409
    assert "account" in refused.json()["message"]

    unticked = client.patch(
        f"{API}/list-fields/{tags['id']}",
        json={"options": ["billing", "account"]},
        headers=headers,
    )
    assert unticked.status_code == 200, unticked.text
    assert unticked.json()["data"]["options"] == ["billing", "account"]


def test_an_unanswered_field_is_deleted_and_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    note = make_field(client, headers, faq["id"], field_name="Note")

    deleted = client.delete(
        f"{API}/list-fields/{note['id']}", params={"lang": "bn"}, headers=headers
    )
    assert deleted.status_code == 200
    assert deleted.json()["message"] == "তালিকার ফিল্ড মুছে ফেলা হয়েছে।"
    gone = client.get(f"{API}/list-fields/{note['id']}", headers=headers)
    assert gone.status_code == 404

    # Its key is free again while it is deleted, and a restore must wait.
    replacement = make_field(client, headers, faq["id"], field_name="Note")
    waits = client.post(f"{API}/list-fields/{note['id']}/restore", headers=headers)
    assert waits.status_code == 409
    client.delete(f"{API}/list-fields/{replacement['id']}", headers=headers)

    restored = client.post(
        f"{API}/list-fields/{note['id']}/restore",
        params={"lang": "bn"},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"]["field_key"] == "note"


def test_an_unanswered_field_moves_to_another_list(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    team = make_list(client, headers)
    make_field(client, headers, team["id"], field_name="Role")
    note = make_field(client, headers, faq["id"], field_name="Note")

    moved = client.patch(
        f"{API}/list-fields/{note['id']}",
        json={"list_category_id": team["id"], "field_type": "textarea"},
        headers=headers,
    )

    assert moved.status_code == 200, moved.text
    data = moved.json()["data"]
    assert (data["list_category_id"], data["sort_order"]) == (team["id"], 1)
    assert data["field_type"] == "textarea"


# -- Items and their answers -------------------------------------------------


def test_items_answer_their_lists_form(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    question = make_field(
        client, headers, faq["id"], field_name="Answer", field_requiredness=True
    )
    make_field(client, headers, faq["id"], field_name="Votes", field_type="number")
    make_field(
        client,
        headers,
        faq["id"],
        field_name="Tags",
        field_type="checkbox",
        options=["billing", "account"],
    )

    created = client.post(
        f"{API}/list-items",
        params={"lang": "bn"},
        json={
            "title": "How do I pay?",
            "description": "Billing questions.",
            "link": "/billing",
            "video_link": "https://video.example.com/pay",
            "list_category_id": faq["id"],
            "values": [
                {"field_id": question["id"], "value": "By card."},
                {"field_key": "votes", "value": 12},
                {"field_key": "tags", "value": ["account", "billing"]},
            ],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["message"] == "তালিকার আইটেম তৈরি হয়েছে।"
    item = created.json()["data"]
    assert item["slug"].startswith("how-do-i-pay")
    assert answers(item) == {
        "answer": "By card.",
        "votes": "12",
        "tags": ["billing", "account"],
    }
    assert item["list_category"]["id"] == faq["id"]

    for values, words in (
        ([], "requires an answer"),
        (
            [{"field_key": "answer", "value": "x"}, {"field_key": "nope"}],
            "not a field",
        ),
        (
            [
                {"field_key": "answer", "value": "x"},
                {"field_key": "votes", "value": "a"},
            ],
            "expects a number",
        ),
        (
            [{"field_key": "answer", "value": "x"}, {"field_key": "answer"}],
            "more than once",
        ),
    ):
        refused = client.post(
            f"{API}/list-items",
            json={"title": "QA Item", "list_category_id": faq["id"], "values": values},
            headers=headers,
        )
        assert refused.status_code == 400, values
        assert words in refused.json()["message"]

    by_slug = client.get(f"{API}/list-items/by-slug/{item['slug']}", headers=headers)
    assert by_slug.status_code == 200
    assert by_slug.json()["data"]["id"] == item["id"]
    fetched = client.get(
        f"{API}/list-items/{item['id']}", params={"lang": "bn"}, headers=headers
    )
    assert fetched.status_code == 200
    assert fetched.json()["message"] == "তালিকার আইটেম আনা হয়েছে।"
    assert fetched.json()["data"]["video_link"] == "https://video.example.com/pay"


def test_items_are_listed_updated_and_reordered(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    make_field(client, headers, faq["id"], field_name="Answer")
    note = make_field(client, headers, faq["id"], field_name="Note")
    first = make_item(
        client,
        headers,
        faq["id"],
        title="Alpha",
        values=[
            {"field_key": "answer", "value": "One"},
            {"field_key": "note", "value": "Kept while inactive"},
        ],
    )
    second = make_item(client, headers, faq["id"], title="Beta", link="/beta")
    assert (first["sort_order"], second["sort_order"]) == (0, 1)

    def listed(**params) -> list[str]:
        response = client.get(
            f"{API}/list-items",
            params={"list_category_id": faq["id"], **params},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return [item["title"] for item in response.json()["data"]["items"]]

    assert listed() == ["Alpha", "Beta"]
    assert listed(search="/beta") == ["Beta"]
    assert listed(sort_by="title", sort_order="desc") == ["Beta", "Alpha"]

    # An inactive field's answer survives a save of the form without it.
    client.patch(
        f"{API}/list-fields/{note['id']}", json={"status": "inactive"}, headers=headers
    )
    updated = client.patch(
        f"{API}/list-items/{first['id']}",
        params={"lang": "bn"},
        json={
            "values": [{"field_key": "answer", "value": "Two"}],
            "status": "inactive",
        },
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["message"] == "তালিকার আইটেম হালনাগাদ হয়েছে।"
    assert answers(updated.json()["data"]) == {
        "answer": "Two",
        "note": "Kept while inactive",
    }
    assert listed(status="inactive") == ["Alpha"]

    # An emptied answer is no answer at all.
    emptied = client.patch(
        f"{API}/list-items/{first['id']}",
        json={"values": [{"field_key": "answer", "value": ""}]},
        headers=headers,
    )
    assert answers(emptied.json()["data"]) == {"note": "Kept while inactive"}

    reordered = client.post(
        f"{API}/list-items/{second['id']}/reorder",
        params={"lang": "bn"},
        json={"ids": [second["id"], first["id"]]},
        headers=headers,
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["message"] == "তালিকার আইটেমগুলোর ক্রম বদলানো হয়েছে।"
    assert [item["title"] for item in reordered.json()["data"]] == ["Beta", "Alpha"]


def test_an_item_moves_with_its_new_lists_answers(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    team = make_list(client, headers)
    make_field(client, headers, faq["id"], field_name="Answer")
    make_field(client, headers, team["id"], field_name="Role")
    make_item(client, headers, team["id"])
    item = make_item(
        client, headers, faq["id"], values=[{"field_key": "answer", "value": "x"}]
    )

    refused = client.patch(
        f"{API}/list-items/{item['id']}",
        params={"lang": "bn"},
        json={"list_category_id": team["id"]},
        headers=headers,
    )
    assert refused.status_code == 400
    assert "উত্তরও দিন" in refused.json()["message"]

    moved = client.patch(
        f"{API}/list-items/{item['id']}",
        json={
            "list_category_id": team["id"],
            "values": [{"field_key": "role", "value": "CEO"}],
        },
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    data = moved.json()["data"]
    assert (data["list_category_id"], data["sort_order"]) == (team["id"], 1)
    assert answers(data) == {"role": "CEO"}


def test_list_writes_are_validated(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)

    for payload, field in (
        ({"title": "X", "link": "javascript:alert(1)"}, "body.link"),
        ({"title": "X", "video_link": "/videos/1"}, "body.video_link"),
        ({"title": "   "}, "body.title"),
        ({"title": "X", "sort_order": -1}, "body.sort_order"),
        ({"title": "X", "values": [{"value": "orphan"}]}, "body.values.0"),
    ):
        response = client.post(
            f"{API}/list-items",
            params={"lang": "bn"},
            json={"list_category_id": faq["id"], **payload},
            headers=headers,
        )
        assert response.status_code == 422, payload
        assert response.json()["errors"][0]["field"] == field

    video = client.post(
        f"{API}/list-items",
        params={"lang": "bn"},
        json={"list_category_id": faq["id"], "title": "X", "video_link": "ftp://x"},
        headers=headers,
    )
    assert "ভিডিও লিংক" in video.json()["errors"][0]["message"]

    blank = client.post(
        f"{API}/list-fields",
        params={"lang": "bn"},
        json={"list_category_id": faq["id"], "field_name": "  "},
        headers=headers,
    )
    assert blank.status_code == 422
    unusable = client.post(
        f"{API}/list-fields",
        json={"list_category_id": faq["id"], "field_name": "Q", "field_key": "!!"},
        headers=headers,
    )
    assert unusable.status_code == 400
    no_options = client.post(
        f"{API}/list-fields",
        json={"list_category_id": faq["id"], "field_name": "Q", "field_type": "radio"},
        headers=headers,
    )
    assert no_options.status_code == 400

    same = str(uuid.uuid4())
    for path in ("list-items", "list-fields"):
        repeated = client.post(
            f"{API}/{path}/{same}/reorder",
            params={"lang": "bn"},
            json={"ids": [same, same]},
            headers=headers,
        )
        assert repeated.status_code == 422, path
    patched = client.patch(
        f"{API}/list-fields/{same}",
        params={"lang": "bn"},
        json={"sort_order": -1},
        headers=headers,
    )
    assert patched.status_code == 422
    item_patch = client.patch(
        f"{API}/list-items/{same}",
        params={"lang": "bn"},
        json={"link": "data:x"},
        headers=headers,
    )
    assert item_patch.status_code == 422


def test_item_titles_are_kept_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    item = make_item(
        client, headers, faq["id"], title="Pricing", description="What it costs."
    )

    updated = client.patch(
        f"{API}/list-items/{item['id']}",
        params={"lang": "bn"},
        json={"title": "মূল্য"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["title"] == "মূল্য"

    english = client.get(f"{API}/list-items/{item['id']}", headers=headers)
    assert english.json()["data"]["title"] == "Pricing"
    bengali = client.get(
        f"{API}/list-items/{item['id']}", params={"lang": "bn"}, headers=headers
    )
    assert bengali.json()["data"]["title"] == "মূল্য"
    # No Bengali description yet: the default language stands in.
    assert bengali.json()["data"]["description"] == "What it costs."

    renamed = client.patch(
        f"{API}/list-items/{item['id']}",
        json={"slug": f"qa-pricing-{tag()}"},
        headers=headers,
    )
    assert renamed.status_code == 200
    moved = client.get(
        f"{API}/list-items/{item['id']}", params={"lang": "bn"}, headers=headers
    )
    assert moved.json()["data"]["title"] == "মূল্য"


# -- Pictures ------------------------------------------------------------------


def test_an_items_picture_comes_from_the_media_library(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    team = make_list(client, headers)
    make_field(client, headers, team["id"], field_name="Photo", field_type="image")
    item = make_item(client, headers, team["id"], title="Ada")
    photo = upload(client, headers, "ada.png", png(16, 16))

    chosen = client.put(
        f"{API}/list-items/{item['id']}/image",
        params={"lang": "bn"},
        json={"media_id": photo["id"]},
        headers=headers,
    )
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["message"] == "তালিকার আইটেমের ছবি হালনাগাদ হয়েছে।"
    assert chosen.json()["data"]["image"] == photo["url"]
    assert chosen.json()["data"]["image_media"]["id"] == photo["id"]

    usage = client.get(
        f"{API}/media/{photo['id']}/usage", params={"lang": "bn"}, headers=headers
    )
    (use,) = usage.json()["data"]
    assert (use["kind"], use["record_id"], use["name"], use["slug"]) == (
        "list_item_image",
        item["id"],
        "Ada",
        item["slug"],
    )
    assert use["kind_label"] == "তালিকার আইটেমের ছবি"
    assert client.delete(f"{API}/media/{photo['id']}", headers=headers).status_code == (
        409
    )

    uploaded = client.post(
        f"{API}/list-items/{item['id']}/image",
        params={"lang": "bn"},
        files={"file": (qa_file("new.png"), png(8, 8), "image/png")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["data"]["image"] not in (None, photo["url"])

    cleared = client.delete(
        f"{API}/list-items/{item['id']}/image", params={"lang": "bn"}, headers=headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["message"] == "তালিকার আইটেমের ছবি সরানো হয়েছে।"
    assert cleared.json()["data"]["image"] is None

    # An image field's answer is a library URL, and keeps the file in use.
    answered = client.patch(
        f"{API}/list-items/{item['id']}",
        json={"values": [{"field_key": "photo", "value": photo["url"]}]},
        headers=headers,
    )
    assert answered.status_code == 200, answered.text
    usage = client.get(f"{API}/media/{photo['id']}/usage", headers=headers)
    assert [use["kind"] for use in usage.json()["data"]] == ["list_item_field"]

    # The picture can be picked in an ordinary update too.
    patched = client.patch(
        f"{API}/list-items/{item['id']}",
        json={"image_media_id": photo["id"], "list_category_id": team["id"]},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["data"]["image"] == photo["url"]


def test_a_document_is_not_a_picture(client: TestClient, auth_headers: Headers) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    item = make_item(client, headers, faq["id"])
    notes = upload(client, headers, "notes.pdf", PDF)

    response = client.put(
        f"{API}/list-items/{item['id']}/image",
        json={"media_id": notes["id"]},
        headers=headers,
    )

    assert response.status_code == 400


# -- Deleting and restoring ------------------------------------------------------


def test_an_item_is_deleted_and_restored_after_its_list(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers)
    item = make_item(client, headers, faq["id"])

    deleted = client.delete(
        f"{API}/list-items/{item['id']}", params={"lang": "bn"}, headers=headers
    )
    assert deleted.status_code == 200
    assert deleted.json()["message"] == "তালিকার আইটেম মুছে ফেলা হয়েছে।"
    gone = client.get(f"{API}/list-items/{item['id']}", headers=headers)
    assert gone.status_code == 404

    # With nothing live in it, the list itself can go.
    emptied = client.delete(f"{API}/categories/{faq['id']}", headers=headers)
    assert emptied.status_code == 200, emptied.text
    waits = client.post(
        f"{API}/list-items/{item['id']}/restore",
        params={"lang": "bn"},
        headers=headers,
    )
    assert waits.status_code == 409
    assert "আগে সেটি পুনরুদ্ধার করুন" in waits.json()["message"]

    client.post(f"{API}/categories/{faq['id']}/restore", headers=headers)
    restored = client.post(
        f"{API}/list-items/{item['id']}/restore",
        params={"lang": "bn"},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "তালিকার আইটেম পুনরুদ্ধার হয়েছে।"


def test_a_list_holding_items_or_fields_stays(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    with_items = make_list(client, headers)
    make_item(client, headers, with_items["id"])
    with_fields = make_list(client, headers)
    make_field(client, headers, with_fields["id"], field_name="Answer")
    other_type = client.post(
        f"{API}/category-types", json={"name": f"QA Type {tag()}"}, headers=headers
    ).json()["data"]

    for category, words in ((with_items, "list item"), (with_fields, "list field")):
        refused = client.delete(f"{API}/categories/{category['id']}", headers=headers)
        assert refused.status_code == 409
        assert words in refused.json()["message"]

        moved = client.patch(
            f"{API}/categories/{category['id']}",
            params={"lang": "bn"},
            json={"category_type_id": other_type["id"]},
            headers=headers,
        )
        assert moved.status_code == 400
        assert "তালিকা ছাড়া" in moved.json()["message"]


# -- Access ------------------------------------------------------------------------


@pytest.mark.parametrize("account", [SUPPORT, CUSTOMER])
def test_lists_are_closed_to_roles_without_list_access(
    client: TestClient, auth_headers: Headers, account: str
) -> None:
    headers = auth_headers(account)
    some_id = str(uuid.uuid4())

    for path in (
        "lists",
        f"lists/{some_id}/form",
        "list-items",
        f"list-items/{some_id}",
        f"list-items/by-slug/{some_id}",
        "list-fields",
        f"list-fields/{some_id}",
    ):
        assert client.get(f"{API}/{path}", headers=headers).status_code == 403, path

    refused = client.post(
        f"{API}/list-items",
        params={"lang": "bn"},
        json={"title": "QA Item", "list_category_id": some_id},
        headers=headers,
    )
    assert refused.status_code == 403
    for method, path in (
        ("PATCH", f"list-items/{some_id}"),
        ("POST", f"list-items/{some_id}/reorder"),
        ("PUT", f"list-items/{some_id}/image"),
        ("DELETE", f"list-items/{some_id}/image"),
        ("DELETE", f"list-items/{some_id}"),
        ("POST", f"list-items/{some_id}/restore"),
        ("POST", "list-fields"),
        ("PATCH", f"list-fields/{some_id}"),
        ("POST", f"list-fields/{some_id}/reorder"),
        ("DELETE", f"list-fields/{some_id}"),
        ("POST", f"list-fields/{some_id}/restore"),
    ):
        response = client.request(method, f"{API}/{path}", json={}, headers=headers)
        assert response.status_code == 403, (method, path)


def test_a_content_editor_fills_lists_but_does_not_design_or_delete(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    faq = make_list(client, admin)
    make_field(client, admin, faq["id"], field_name="Answer")
    editor = auth_headers(EDITOR)

    item = make_item(
        client, editor, faq["id"], values=[{"field_key": "answer", "value": "Yes"}]
    )
    assert client.get(f"{API}/list-fields", headers=editor).status_code == 200

    designing = client.post(
        f"{API}/list-fields",
        json={"list_category_id": faq["id"], "field_name": "Note"},
        headers=editor,
    )
    assert designing.status_code == 403
    refused = client.delete(f"{API}/list-items/{item['id']}", headers=editor)
    assert refused.status_code == 403
    restore = client.post(f"{API}/list-items/{item['id']}/restore", headers=editor)
    assert restore.status_code == 403


# -- The website -----------------------------------------------------------------


def test_the_website_reads_an_active_list(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    faq = make_list(client, headers, description="Questions people ask.")
    billing = make_list(client, headers, parent_category_id=faq["id"])
    hidden_branch = make_list(client, headers, parent_category_id=faq["id"])
    make_field(client, headers, faq["id"], field_name="Answer")
    make_field(client, headers, faq["id"], field_name="Votes", field_type="number")
    retired = make_field(client, headers, faq["id"], field_name="Old")
    make_field(client, headers, billing["id"], field_name="Answer")
    make_item(
        client,
        headers,
        faq["id"],
        title="Who are you?",
        values=[
            {"field_key": "answer", "value": "A team."},
            {"field_key": "votes", "value": "3"},
            {"field_key": "old", "value": "Hidden answer"},
        ],
    )
    make_item(client, headers, faq["id"], title="Draft", status="inactive")
    make_item(
        client,
        headers,
        billing["id"],
        title="How do I pay?",
        values=[{"field_key": "answer", "value": "By card."}],
    )
    make_item(client, headers, hidden_branch["id"], title="Unseen")
    # Retired after its item went in: an inactive list takes no new ones.
    client.patch(
        f"{API}/categories/{hidden_branch['id']}",
        json={"status": "inactive"},
        headers=headers,
    )
    client.patch(
        f"{API}/list-fields/{retired['id']}",
        json={"status": "inactive"},
        headers=headers,
    )

    response = client.get(f"{API}/public/lists/{faq['slug']}")
    assert response.status_code == 200, response.text
    tree = response.json()["data"]
    assert tree["description"] == "Questions people ask."
    assert [field["field_key"] for field in tree["fields"]] == ["answer", "votes"]
    assert [item["title"] for item in tree["items"]] == ["Who are you?"]
    assert tree["items"][0]["values"] == {"answer": "A team.", "votes": 3}
    assert "status" not in tree["items"][0]
    assert [child["slug"] for child in tree["children"]] == [billing["slug"]]
    assert tree["children"][0]["items"][0]["values"] == {"answer": "By card."}

    searched = client.get(
        f"{API}/public/lists/{faq['slug']}",
        params={"search": "pay", "lang": "bn"},
    )
    assert searched.json()["message"] == "তালিকা আনা হয়েছে।"
    data = searched.json()["data"]
    assert data["items"] == []
    assert [item["title"] for item in data["children"][0]["items"]] == ["How do I pay?"]


def test_the_website_sees_no_other_list(
    client: TestClient, auth_headers: Headers
) -> None:
    headers = auth_headers(ADMIN)
    retired = make_list(client, headers, status="inactive")
    not_a_list = other_category(client, headers)

    for slug in (retired["slug"], not_a_list["slug"], f"qa-cat-missing-{tag()}"):
        response = client.get(f"{API}/public/lists/{slug}", params={"lang": "bn"})
        assert response.status_code == 404, slug
