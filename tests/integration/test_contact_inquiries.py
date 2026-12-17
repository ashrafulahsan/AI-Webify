"""Contact inquiries: the website's form, and the inbox staff answer from.

Every inquiry a test sends comes from a `unique_email()` address, which the
cleanup removes, and from an address of its own (`X-Forwarded-For`), so the
rate limit counts each test's submissions alone.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    remove_test_inquiries,
    unique_email,
)

Headers = Callable[[str], dict[str, str]]

INBOX = f"{API}/contact-inquiries"
FORM = f"{API}/contact-form"


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await remove_test_inquiries(session)


def visitor() -> dict[str, str]:
    """A visitor at an address no other test uses."""
    return {
        "X-Forwarded-For": f"2001:db8::{uuid.uuid4().hex[:4]}:{uuid.uuid4().hex[:4]}",
        "User-Agent": "QA browser",
    }


def form(**extra) -> dict:
    return {
        "full_name": "QA Visitor",
        "email": unique_email("inquiry"),
        "phone": "01712-345678",
        "interested_in": ["work"],
        "message": f"Hello {uuid.uuid4().hex[:8]}",
        **extra,
    }


def submit(client: TestClient, payload: dict | None = None, **headers) -> dict:
    payload = payload or form()
    response = client.post(FORM, json=payload, headers=headers or visitor())
    assert response.status_code == 201, response.text
    return payload


def find(client: TestClient, headers: dict, email: str) -> dict:
    """The one inquiry from `email`, as the inbox lists it."""
    response = client.get(INBOX, params={"search": email}, headers=headers)
    assert response.status_code == 200, response.text
    items = response.json()["data"]["items"]
    assert len(items) == 1, items
    return items[0]


def sent(client: TestClient, headers: dict, **extra) -> dict:
    """Submit a form and return its row from the inbox."""
    payload = submit(client, form(**extra))
    return find(client, headers, payload["email"])


# -- The website's form ---------------------------------------------------------


def test_a_visitor_sends_the_contact_form(
    client: TestClient, auth_headers: Headers
) -> None:
    address = visitor()
    payload = form(
        full_name="  Jane Doe ",
        email=unique_email("Jane").upper(),
        type="https://example.com/hire-me/?ref=home",
        interested_in=["collaboration", "work", "collaboration"],
        message="   ",
    )

    response = client.post(FORM, json=payload, headers=address)

    assert response.status_code == 201, response.text
    assert response.json()["message"] == "Thank you. Your message has been received."
    assert response.json()["data"] is None
    row = find(client, auth_headers(ADMIN), payload["email"].lower())
    assert row["full_name"] == "Jane Doe"
    assert row["email"] == payload["email"].lower()
    assert row["phone"] == "+8801712345678"
    assert row["type"] == "hire-me"
    assert row["interested_in"] == ["collaboration", "work"]
    assert [i["label"] for i in row["interests"]] == ["Collaboration", "Work or hiring"]
    assert (row["status"], row["status_label"], row["is_read"]) == ("new", "New", False)
    opened = client.get(f"{INBOX}/{row['id']}", headers=auth_headers(ADMIN))
    detail = opened.json()["data"]
    assert detail["message"] is None
    assert detail["ip_address"] == address["X-Forwarded-For"]
    assert detail["user_agent"] == "QA browser"


def test_the_form_answers_in_the_visitors_language(client: TestClient) -> None:
    response = client.post(FORM, json=form(), params={"lang": "bn"}, headers=visitor())

    assert response.status_code == 201, response.text
    assert response.json()["message"] == "ধন্যবাদ। আপনার বার্তা পাওয়া গেছে।"


def test_a_form_without_a_type_is_the_contact_us_form(
    client: TestClient, auth_headers: Headers
) -> None:
    payload = form()
    submit(client, payload)

    assert find(client, auth_headers(ADMIN), payload["email"])["type"] == "contact-us"


def test_the_same_form_sent_twice_is_one_inquiry(
    client: TestClient, auth_headers: Headers
) -> None:
    payload = form()
    address = visitor()

    first = client.post(FORM, json=payload, headers=address)
    again = client.post(FORM, json=payload, headers=address)
    different = client.post(
        FORM, json={**payload, "message": "Something else"}, headers=address
    )

    assert [r.status_code for r in (first, again, different)] == [201, 201, 201]
    assert first.json() == again.json()
    listed = client.get(
        INBOX, params={"search": payload["email"]}, headers=auth_headers(ADMIN)
    )
    assert listed.json()["data"]["meta"]["total_items"] == 2


@pytest.mark.parametrize(
    ("change", "field", "message"),
    [
        ({"full_name": "   "}, "body.full_name", "নাম ফাঁকা রাখা যাবে না।"),
        ({"email": "not-an-email"}, "body.email", None),
        ({"phone": "call me"}, "body.phone", None),
        ({"interested_in": []}, "body.interested_in", None),
        ({"interested_in": ["astrology"]}, "body.interested_in.0", None),
        (
            {"type": "Contact Us!"},
            "body.type",
            "ফর্মটির নাম দিন তার পেজের ঠিকানা দিয়ে, যেমন 'contact-us'।",
        ),
    ],
)
def test_the_form_refuses_what_is_badly_filled_in(
    client: TestClient, change: dict, field: str, message: str | None
) -> None:
    response = client.post(
        FORM, json=form(**change), params={"lang": "bn"}, headers=visitor()
    )

    assert response.status_code == 422, response.text
    error = response.json()["errors"][0]
    assert error["field"] == field
    if message:
        assert error["message"] == message


def test_the_form_is_rate_limited_per_address(client: TestClient) -> None:
    address = visitor()
    for _ in range(5):
        submit(client, form(), **address)

    response = client.post(FORM, json=form(), params={"lang": "bn"}, headers=address)
    elsewhere = client.post(FORM, json=form(), headers=visitor())

    assert response.status_code == 429, response.text
    assert response.json()["message"] == (
        "এই সংযোগ থেকে অনেকগুলো বার্তা পাঠানো হয়েছে। একটু পরে আবার চেষ্টা করুন।"
    )
    assert elsewhere.status_code == 201


def test_the_website_reads_the_forms_options(client: TestClient) -> None:
    response = client.get(f"{API}/public/contact-form", params={"lang": "bn"})

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "যোগাযোগ ফর্ম আনা হয়েছে।"
    data = response.json()["data"]
    assert data["default_type"] == "contact-us"
    assert data["interests"][0] == {"value": "work", "label": "কাজ বা নিয়োগ"}
    assert [i["value"] for i in data["interests"]] == [
        "work",
        "collaboration",
        "general_question",
        "not_sure_yet",
    ]


# -- The inbox ------------------------------------------------------------------


def test_the_inbox_lists_and_filters_inquiries(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    work = sent(client, admin, type="hire-me", interested_in=["work"])
    both = sent(client, admin, interested_in=["collaboration", "work"])
    client.patch(f"{INBOX}/{both['id']}/status", json={"status": "spam"}, headers=admin)

    def listed(**params) -> set[str]:
        response = client.get(
            INBOX, params={"search": "@tests.webify", **params}, headers=admin
        )
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["data"]["items"]}

    assert {work["id"], both["id"]} <= listed()
    assert listed(type="hire-me") >= {work["id"]}
    assert both["id"] not in listed(type="hire-me")
    assert {work["id"], both["id"]} <= listed(interested_in="work")
    assert work["id"] not in listed(interested_in="collaboration")
    assert both["id"] in listed(status="spam")
    assert both["id"] not in listed(open_only="true")
    assert work["id"] in listed(open_only="true", is_read="false")
    response = client.get(
        INBOX, params={"search": work["email"], "lang": "bn"}, headers=admin
    )
    assert response.json()["message"] == "যোগাযোগের বার্তাগুলো আনা হয়েছে।"
    row = response.json()["data"]["items"][0]
    assert "notes" not in row
    assert row["status_label"] == "নতুন"


def test_the_inbox_is_for_staff(client: TestClient, auth_headers: Headers) -> None:
    assert client.get(INBOX).status_code == 401
    assert client.get(INBOX, headers=auth_headers(CUSTOMER)).status_code == 403
    assert client.get(INBOX, headers=auth_headers(EDITOR)).status_code == 200
    assert client.get(INBOX, headers=auth_headers(SUPPORT)).status_code == 200
    bad = client.get(INBOX, params={"status": "lost"}, headers=auth_headers(ADMIN))
    assert bad.status_code == 422


def test_the_inbox_counts_inquiries(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    before = client.get(f"{INBOX}/statistics", headers=admin).json()["data"]
    sent(client, admin, type="qa-count", interested_in=["general_question", "work"])

    response = client.get(f"{INBOX}/statistics", params={"lang": "bn"}, headers=admin)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "যোগাযোগের বার্তার হিসাব আনা হয়েছে।"
    after = response.json()["data"]
    assert after["total"] == before["total"] + 1
    assert after["unread"] == before["unread"] + 1
    assert after["open"] == before["open"] + 1
    assert set(after["by_status"]) == {
        "new",
        "contacted",
        "in_progress",
        "converted",
        "closed",
        "spam",
    }
    assert after["by_type"]["qa-count"] == 1
    for option in ("general_question", "work"):
        assert after["by_interest"][option] == before["by_interest"].get(option, 0) + 1
    customer = client.get(f"{INBOX}/statistics", headers=auth_headers(CUSTOMER))
    assert customer.status_code == 403


def test_opening_an_inquiry_marks_it_read_once(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    inquiry = sent(client, admin)
    admin_id = client.get(f"{API}/auth/me", headers=admin).json()["data"]["id"]

    first = client.get(f"{INBOX}/{inquiry['id']}", params={"lang": "bn"}, headers=admin)
    second = client.get(f"{INBOX}/{inquiry['id']}", headers=auth_headers(EDITOR))

    assert first.status_code == 200, first.text
    assert first.json()["message"] == "যোগাযোগের বার্তাটি আনা হয়েছে।"
    opened = first.json()["data"]
    assert opened["is_read"] is True
    assert opened["read_by"] == admin_id
    assert second.json()["data"]["read_at"] == opened["read_at"]
    assert second.json()["data"]["read_by"] == admin_id
    customer = client.get(f"{INBOX}/{inquiry['id']}", headers=auth_headers(CUSTOMER))
    assert customer.status_code == 403


def test_an_unknown_inquiry_is_not_found(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{INBOX}/{uuid.uuid4()}", params={"lang": "bn"}, headers=auth_headers(ADMIN)
    )
    malformed = client.get(f"{INBOX}/not-an-id", headers=auth_headers(ADMIN))

    assert response.status_code == 404
    assert "যোগাযোগের বার্তা" in response.json()["message"]
    assert malformed.status_code == 422


def test_support_moves_an_inquiry_along(
    client: TestClient, auth_headers: Headers
) -> None:
    support = auth_headers(SUPPORT)
    inquiry = sent(client, auth_headers(ADMIN))
    url = f"{INBOX}/{inquiry['id']}/status"

    noted = client.patch(
        url,
        json={"status": "contacted", "notes": "Called back."},
        params={"lang": "bn"},
        headers=support,
    )
    kept = client.patch(url, json={"status": "in_progress"}, headers=support)
    cleared = client.patch(
        url, json={"status": "in_progress", "notes": None}, headers=support
    )

    assert noted.status_code == 200, noted.text
    assert noted.json()["message"] == "বার্তার অবস্থা হালনাগাদ হয়েছে।"
    assert noted.json()["data"]["status_label"] == "যোগাযোগ করা হয়েছে"
    assert noted.json()["data"]["notes"] == "Called back."
    assert (kept.json()["data"]["status"], kept.json()["data"]["notes"]) == (
        "in_progress",
        "Called back.",
    )
    assert cleared.json()["data"]["notes"] is None
    assert cleared.json()["data"]["updated_by"] is not None
    editor = client.patch(url, json={"status": "closed"}, headers=auth_headers(EDITOR))
    assert editor.status_code == 403
    bad = client.patch(url, json={"status": "lost"}, headers=support)
    assert bad.status_code == 422


def test_an_inquiry_is_corrected(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    inquiry = sent(client, admin)
    url = f"{INBOX}/{inquiry['id']}"

    response = client.patch(
        url,
        json={"phone": "01812 000111", "interested_in": "collaboration"},
        params={"lang": "bn"},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "যোগাযোগের বার্তাটি হালনাগাদ হয়েছে।"
    data = response.json()["data"]
    assert data["phone"] == "+8801812000111"
    assert data["interested_in"] == ["collaboration"]
    assert data["full_name"] == "QA Visitor"
    emptied = client.patch(
        url, json={"email": None}, params={"lang": "bn"}, headers=admin
    )
    assert emptied.status_code == 422
    assert emptied.json()["errors"][0]["message"] == "'email' খালি করা যাবে না।"
    editor = client.patch(url, json={"full_name": "X"}, headers=auth_headers(EDITOR))
    assert editor.status_code == 403


def test_an_inquiry_is_marked_unread_again(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    inquiry = sent(client, admin)
    client.get(f"{INBOX}/{inquiry['id']}", headers=admin)

    response = client.post(
        f"{INBOX}/{inquiry['id']}/unread", params={"lang": "bn"}, headers=admin
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "বার্তাটি অপঠিত হিসেবে চিহ্নিত হয়েছে।"
    assert response.json()["data"]["is_read"] is False
    assert find(client, admin, inquiry["email"])["is_read"] is False
    editor = client.post(
        f"{INBOX}/{inquiry['id']}/unread", headers=auth_headers(EDITOR)
    )
    assert editor.status_code == 403
    unknown = client.post(f"{INBOX}/{uuid.uuid4()}/unread", headers=admin)
    assert unknown.status_code == 404


def test_an_inquiry_is_deleted_and_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    inquiry = sent(client, admin)
    url = f"{INBOX}/{inquiry['id']}"

    refused = client.delete(url, headers=auth_headers(SUPPORT))
    deleted = client.delete(url, params={"lang": "bn"}, headers=admin)
    gone = client.get(url, headers=admin)
    not_restored = client.post(f"{url}/restore", headers=auth_headers(SUPPORT))
    restored = client.post(f"{url}/restore", params={"lang": "bn"}, headers=admin)

    assert refused.status_code == 403
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "যোগাযোগের বার্তাটি মুছে ফেলা হয়েছে।"
    assert gone.status_code == 404
    assert not_restored.status_code == 403
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "যোগাযোগের বার্তাটি পুনরুদ্ধার করা হয়েছে।"
    assert restored.json()["data"]["deleted_at"] is None
    assert client.get(url, headers=admin).status_code == 200
    bad = client.post(f"{INBOX}/not-an-id/restore", headers=admin)
    assert bad.status_code == 422


def test_the_inbox_is_logged(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    inquiry = sent(client, admin)
    client.get(f"{INBOX}/{inquiry['id']}", headers=admin)

    response = client.get(
        f"{API}/activity-logs",
        params={"module": "inquiries", "entity_id": inquiry["id"], "lang": "bn"},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    descriptions = [entry["description"] for entry in response.json()["data"]["items"]]
    assert (
        f"{inquiry['email']} থেকে আসা যোগাযোগের বার্তাটি খোলা হয়েছে।" in descriptions
    )
    assert (
        f"contact-us ফর্মের মাধ্যমে {inquiry['email']} থেকে একটি যোগাযোগের বার্তা "
        "এসেছে।" in descriptions
    )
