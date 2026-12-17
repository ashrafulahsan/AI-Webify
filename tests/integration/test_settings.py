"""Site settings: the seeded ones, settings of one's own, and the website.

The migration seeds the website's settings; these tests read them but leave
their values alone, and do their writing on settings of their own (keys
starting `qa_`), which the cleanup removes with their labels.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.menus.constants import MENU_CATEGORY_TYPE_ID
from app.modules.settings.constants import SECRET_MASK
from tests.integration.support import (
    ADMIN,
    API,
    EDITOR,
    SUPPORT,
    qa_file,
    remove_test_categories,
    remove_test_media,
    remove_test_settings,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    """Remove the settings, navigations and files this module made."""
    yield
    await remove_test_settings(session)
    await remove_test_categories(session)
    await remove_test_media(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def make_setting(client: TestClient, headers: dict, **extra) -> dict:
    payload = {"key": f"qa_{tag()}", "label": f"QA setting {tag()}", **extra}
    response = client.post(f"{API}/settings", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def set_value(client: TestClient, headers: dict, key: str, value, **params) -> dict:
    response = client.put(
        f"{API}/settings/{key}", json={"value": value}, params=params, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


# -- What the migration seeds ---------------------------------------------------


def test_the_website_settings_are_seeded_with_values(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{API}/settings", params={"lang": "bn"}, headers=auth_headers(ADMIN)
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সেটিংস আনা হয়েছে।"
    by_key = {setting["key"]: setting for setting in response.json()["data"]}
    site_name = by_key["site_name"]
    assert (site_name["label"], site_name["value"]) == (
        "সাইটের নাম",
        "আমার ওয়েবসাইট",
    )
    assert site_name["group_label"] == "সাধারণ"
    assert site_name["is_system"] and site_name["is_public"]
    assert site_name["is_translatable"]
    assert by_key["contact_email"]["value"] == "hello@example.com"
    assert by_key["primary_color"]["value_type_label"] == "রং"
    assert by_key["logo"]["is_set"] is False
    groups = [setting["group"] for setting in response.json()["data"]]
    # The built-in groups come first, in their order.
    seeded = ["general", "contact", "social", "header", "footer", "seo"]
    assert [group for group in dict.fromkeys(groups) if group in seeded] == seeded


def test_settings_are_an_administrators(
    client: TestClient, auth_headers: Headers
) -> None:
    editor = auth_headers(EDITOR)

    assert client.get(f"{API}/settings", headers=editor).status_code == 403
    assert (
        client.get(f"{API}/settings/groups", headers=auth_headers(SUPPORT)).status_code
        == 403
    )
    assert (
        client.put(
            f"{API}/settings/site_name", json={"value": "Mine"}, headers=editor
        ).status_code
        == 403
    )
    assert client.get(f"{API}/settings").status_code == 401


def test_groups_list_the_sections_in_order(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    make_setting(client, admin, group="qa_group")

    response = client.get(
        f"{API}/settings/groups", params={"lang": "bn"}, headers=admin
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সেটিংসের গ্রুপগুলো আনা হয়েছে।"
    groups = response.json()["data"]
    assert groups[0] == {"group": "general", "label": "সাধারণ", "total": 10}
    assert {"group": "qa_group", "label": "Qa group", "total": 1} in groups
    names = [group["group"] for group in groups]
    assert names.index("appearance") < names.index("qa_group")


def test_one_group_is_listed_in_its_order(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)

    response = client.get(f"{API}/settings/groups/social", headers=admin)
    unknown = client.get(
        f"{API}/settings/groups/qa_nothing", params={"lang": "bn"}, headers=admin
    )

    assert response.status_code == 200, response.text
    keys = [setting["key"] for setting in response.json()["data"]]
    assert keys[:2] == ["facebook_url", "x_url"]
    assert unknown.status_code == 404
    assert unknown.json()["message"] == "'qa_nothing' নামে কোনো সেটিংস গ্রুপ নেই।"


def test_one_setting_is_read_by_key(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)

    response = client.get(
        f"{API}/settings/footer_copyright", params={"lang": "bn"}, headers=admin
    )
    missing = client.get(f"{API}/settings/qa_missing", headers=admin)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সেটিং আনা হয়েছে।"
    assert response.json()["data"]["value"] == "© আমার ওয়েবসাইট। সর্বস্বত্ব সংরক্ষিত।"
    assert missing.status_code == 404


# -- Settings of one's own ------------------------------------------------------


def test_a_setting_is_added_at_the_end_of_its_group(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    key = f"qa_{tag()}"

    response = client.post(
        f"{API}/settings",
        params={"lang": "bn"},
        json={
            "key": key,
            "label": "সহায়তার ইমেইল",
            "description": "যেখানে সাহায্য চাওয়া যায়।",
            "value_type": "email",
            "group": "contact",
            "value": " help@example.com ",
        },
        headers=admin,
    )

    assert response.status_code == 201, response.text
    assert response.json()["message"] == "সেটিং তৈরি হয়েছে।"
    created = response.json()["data"]
    assert created["value"] == "help@example.com"
    assert created["label"] == "সহায়তার ইমেইল"
    assert created["sort_order"] == 5
    assert created["is_system"] is False and created["is_public"] is False
    taken = client.post(
        f"{API}/settings", json={"key": key, "label": "Again"}, headers=admin
    )
    assert taken.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"key": "Not A Key", "label": "Bad"},
        {"key": "groups", "label": "Reserved"},
        {
            "key": "qa_secret_flag",
            "label": "Flag",
            "value_type": "boolean",
            "is_secret": True,
        },
        {
            "key": "qa_secret_public",
            "label": "Key",
            "is_secret": True,
            "is_public": True,
        },
        {
            "key": "qa_number_words",
            "label": "N",
            "value_type": "integer",
            "is_translatable": True,
        },
        {"key": "qa_blank_label", "label": "   "},
    ],
)
def test_an_inconsistent_setting_is_refused(
    client: TestClient, auth_headers: Headers, payload: dict
) -> None:
    response = client.post(f"{API}/settings", json=payload, headers=auth_headers(ADMIN))

    assert response.status_code == 422, response.text


def test_adding_and_deleting_settings_need_their_own_permissions(
    client: TestClient, auth_headers: Headers
) -> None:
    editor = auth_headers(EDITOR)
    created = make_setting(client, auth_headers(ADMIN))

    assert (
        client.post(
            f"{API}/settings", json={"key": "qa_x", "label": "X"}, headers=editor
        ).status_code
        == 403
    )
    assert (
        client.delete(f"{API}/settings/{created['key']}", headers=editor).status_code
        == 403
    )


def test_a_setting_of_ones_own_can_be_deleted_but_not_a_seeded_one(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    created = make_setting(client, admin, value="kept")

    deleted = client.delete(
        f"{API}/settings/{created['key']}", params={"lang": "bn"}, headers=admin
    )
    seeded = client.delete(
        f"{API}/settings/site_name", params={"lang": "bn"}, headers=admin
    )

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "সেটিং মুছে ফেলা হয়েছে।"
    assert (
        client.get(f"{API}/settings/{created['key']}", headers=admin).status_code == 404
    )
    assert seeded.status_code == 403
    assert "মুছে ফেলা যায় না" in seeded.json()["message"]


# -- Values ---------------------------------------------------------------------


def test_a_value_is_checked_against_its_type(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    flag = make_setting(client, admin, value_type="boolean")
    price = make_setting(client, admin, value_type="decimal")
    color = make_setting(client, admin, value_type="color")

    assert set_value(client, admin, flag["key"], True)["value"] == "true"
    assert set_value(client, admin, flag["key"], "OFF")["value"] == "false"
    assert set_value(client, admin, price["key"], 4.8)["value"] == "4.80"
    assert set_value(client, admin, color["key"], "#ABCDEF")["value"] == "#abcdef"
    refused = client.put(
        f"{API}/settings/{price['key']}",
        json={"value": "4.805"},
        params={"lang": "bn"},
        headers=admin,
    )
    assert refused.status_code == 400
    assert "4.80" in refused.json()["message"]
    cleared = set_value(client, admin, price["key"], "  ", lang="bn")
    assert (cleared["value"], cleared["is_set"]) == (None, False)


def test_a_translatable_value_is_written_per_language(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    created = make_setting(client, admin, value="Hello", is_translatable=True)
    key = created["key"]

    updated = client.put(
        f"{API}/settings/{key}",
        json={"value": "স্বাগতম"},
        params={"lang": "bn"},
        headers=admin,
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["message"] == "সেটিং হালনাগাদ হয়েছে।"
    assert updated.json()["data"]["value"] == "স্বাগতম"
    english = client.get(f"{API}/settings/{key}", headers=admin).json()["data"]
    assert english["value"] == "Hello"


def test_a_secret_never_leaves_the_application(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    secret = make_setting(client, admin, value="s3cret-value", is_secret=True)
    key = secret["key"]

    assert secret["value"] == SECRET_MASK and secret["is_set"] is True
    mask = client.put(
        f"{API}/settings/{key}", json={"value": SECRET_MASK}, headers=admin
    )
    public = client.put(
        f"{API}/settings/{key}/visibility",
        json={"is_public": True},
        params={"lang": "bn"},
        headers=admin,
    )
    log = client.get(
        f"{API}/activity-logs",
        params={"entity_id": secret["id"]},
        headers=auth_headers(ADMIN),
    )

    assert mask.status_code == 422
    assert public.status_code == 400
    assert "গোপন" in public.json()["message"]
    assert "s3cret-value" not in log.text


def test_visibility_decides_what_the_website_sees(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    created = make_setting(client, admin, group=f"qa_{tag()}", value="Shown")
    key, group = created["key"], created["group"]

    hidden = client.get(f"{API}/public/settings/{group}")
    shown = client.put(
        f"{API}/settings/{key}/visibility",
        json={"is_public": True},
        params={"lang": "bn"},
        headers=admin,
    )
    public = client.get(f"{API}/public/settings/{group}")

    assert hidden.status_code == 404
    assert shown.status_code == 200, shown.text
    assert shown.json()["message"] == "সেটিংটি এখন ওয়েবসাইটে দেখানো হচ্ছে।"
    assert public.json()["data"] == [
        {
            "key": key,
            "value": "Shown",
            "value_type": "string",
            "is_set": True,
            "media": None,
        }
    ]
    missing_body = client.put(
        f"{API}/settings/{key}/visibility", json={}, headers=admin
    )
    assert missing_body.status_code == 422


def test_a_form_is_saved_all_or_nothing(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    count = make_setting(client, admin, value_type="integer", value="1")
    label = make_setting(client, admin, value="Before")

    saved = client.patch(
        f"{API}/settings",
        params={"lang": "bn"},
        json={"values": {count["key"]: 7, label["key"]: "After"}},
        headers=admin,
    )
    bad = client.patch(
        f"{API}/settings",
        json={"values": {label["key"]: "Lost", count["key"]: "seven"}},
        headers=admin,
    )
    unknown = client.patch(
        f"{API}/settings",
        json={"values": {label["key"]: "Lost", "qa_unknown": "x"}},
        headers=admin,
    )
    empty = client.patch(f"{API}/settings", json={"values": {}}, headers=admin)

    assert saved.status_code == 200, saved.text
    assert saved.json()["message"] == "সেটিংস সংরক্ষণ হয়েছে।"
    assert {s["key"]: s["value"] for s in saved.json()["data"]} == {
        count["key"]: "7",
        label["key"]: "After",
    }
    assert bad.status_code == 400
    assert unknown.status_code == 404
    assert "qa_unknown" in unknown.json()["message"]
    assert empty.status_code == 422
    after = client.get(f"{API}/settings/{label['key']}", headers=admin)
    assert after.json()["data"]["value"] == "After"
    assert (
        client.patch(
            f"{API}/settings",
            json={"values": {label["key"]: "x"}},
            headers=auth_headers(EDITOR),
        ).status_code
        == 403
    )


def test_a_navigation_setting_names_a_menu_category(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    navigation = client.post(
        f"{API}/categories",
        json={
            "name": f"QA Cat {tag()}",
            "category_type_id": str(MENU_CATEGORY_TYPE_ID),
        },
        headers=admin,
    ).json()["data"]
    created = make_setting(client, admin, value_type="menu")

    chosen = set_value(client, admin, created["key"], navigation["slug"])
    unknown = client.put(
        f"{API}/settings/{created['key']}",
        json={"value": "qa-cat-nowhere"},
        params={"lang": "bn"},
        headers=admin,
    )

    assert chosen["value"] == navigation["slug"]
    assert unknown.status_code == 400
    assert "নেভিগেশন" in unknown.json()["message"]


# -- Images ---------------------------------------------------------------------


def test_an_image_setting_takes_a_library_picture(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    created = make_setting(client, admin, value_type="image", is_public=True)
    key = created["key"]

    uploaded = client.post(
        f"{API}/settings/{key}/image",
        params={"lang": "bn"},
        files={"file": (qa_file("logo.png"), png(8, 8), "image/png")},
        headers=admin,
    )

    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["message"] == "ছবি হালনাগাদ হয়েছে।"
    image = uploaded.json()["data"]["media"]
    assert uploaded.json()["data"]["value"] == image["id"]
    usage = client.get(
        f"{API}/media/{image['id']}/usage", params={"lang": "bn"}, headers=admin
    )
    (use,) = usage.json()["data"]
    assert (use["kind"], use["slug"], use["kind_label"]) == (
        "setting_image",
        key,
        "সাইট সেটিংয়ের ছবি",
    )
    assert client.delete(f"{API}/media/{image['id']}", headers=admin).status_code == 409

    public = client.get(f"{API}/public/settings").json()["data"]
    assert public[created["group"]][key] == image["url"]

    cleared = set_value(client, admin, key, None)
    assert (cleared["value"], cleared["media"]) == (None, None)
    chosen = set_value(client, admin, key, image["id"])
    assert chosen["media"]["id"] == image["id"]
    not_an_id = client.put(
        f"{API}/settings/{key}", json={"value": "logo.png"}, headers=admin
    )
    assert not_an_id.status_code == 400


def test_only_an_image_setting_takes_an_upload(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    text_setting = make_setting(client, admin)

    refused = client.post(
        f"{API}/settings/{text_setting['key']}/image",
        params={"lang": "bn"},
        files={"file": (qa_file("x.png"), png(8, 8), "image/png")},
        headers=admin,
    )
    no_file = client.post(f"{API}/settings/logo/image", headers=admin)
    editor = client.post(
        f"{API}/settings/logo/image",
        files={"file": (qa_file("y.png"), png(8, 8), "image/png")},
        headers=auth_headers(EDITOR),
    )

    assert refused.status_code == 400
    assert "ছবি রাখে না" in refused.json()["message"]
    assert no_file.status_code == 422
    assert editor.status_code == 403


# -- Order ----------------------------------------------------------------------


def test_a_groups_settings_can_be_reordered(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    group = f"qa_{tag()}"
    first = make_setting(client, admin, group=group)["key"]
    second = make_setting(client, admin, group=group)["key"]

    response = client.put(
        f"{API}/settings/groups/{group}/order",
        params={"lang": "bn"},
        json={"keys": [second, first]},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সেটিংসের ক্রম বদলানো হয়েছে।"
    listed = client.get(f"{API}/settings/groups/{group}", headers=admin)
    assert [s["key"] for s in listed.json()["data"]] == [second, first]
    partial = client.put(
        f"{API}/settings/groups/{group}/order", json={"keys": [first]}, headers=admin
    )
    repeated = client.put(
        f"{API}/settings/groups/{group}/order",
        json={"keys": [first, first]},
        headers=admin,
    )
    editor = client.put(
        f"{API}/settings/groups/{group}/order",
        json={"keys": [first, second]},
        headers=auth_headers(EDITOR),
    )
    assert partial.status_code == 400
    assert repeated.status_code == 422
    assert editor.status_code == 403


# -- The website ----------------------------------------------------------------


def test_the_website_reads_every_public_setting_typed(client: TestClient) -> None:
    response = client.get(f"{API}/public/settings", params={"lang": "bn"})

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সেটিংস আনা হয়েছে।"
    settings = response.json()["data"]
    assert settings["general"]["site_name"] == "আমার ওয়েবসাইট"
    assert settings["general"]["maintenance_mode"] is False
    assert settings["general"]["posts_per_page"] == 10
    assert settings["general"]["logo"] is None
    assert settings["header"]["sticky_header"] is True
    assert settings["appearance"]["primary_color"] == "#2563eb"


def test_the_website_reads_one_group(client: TestClient) -> None:
    response = client.get(f"{API}/public/settings/contact", params={"lang": "bn"})
    unknown = client.get(f"{API}/public/settings/qa_nothing", params={"lang": "bn"})

    assert response.status_code == 200, response.text
    values = {setting["key"]: setting["value"] for setting in response.json()["data"]}
    assert values["contact_address"] == "১২৩ উদাহরণ সড়ক, ঢাকা ১০০০, বাংলাদেশ"
    assert values["contact_email"] == "hello@example.com"
    assert unknown.status_code == 404
    assert unknown.json()["message"] == "'qa_nothing' নামে কোনো সেটিংস গ্রুপ নেই।"
