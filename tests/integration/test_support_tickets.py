"""The support desk: raising, working and closing tickets, their files, and
the desk's own routes.

Tickets are raised by the demo customer or by a fresh `unique_email()`
customer, with subjects starting `qa-`, which the cleanup removes with
everything that hangs off them. The seeded settings are read, never changed;
where a test needs a ticket closed long ago it moves that ticket's own date.
"""

import csv
import io
import re
import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.support.constants import SUPPORT_CATEGORY_TYPE_ID
from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    PASSWORD,
    SUPPORT,
    bearer,
    remove_test_categories,
    remove_test_support_tickets,
    sign_in,
    unique_email,
)
from tests.unit.media_samples import png

Headers = Callable[[str], dict[str, str]]

DESK = f"{API}/support"
TICKETS = f"{DESK}/tickets"
ADMIN_TICKETS = f"{DESK}/admin/tickets"
SUPPORT_TYPE = str(SUPPORT_CATEGORY_TYPE_ID)
SEEDED_TOPICS = {
    "technical-issue",
    "website-issue",
    "account-issue",
    "payment-issue",
    "general-inquiry",
}
PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\n"
BN = {"lang": "bn"}


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await remove_test_support_tickets(session)
    await remove_test_categories(session)


def tag() -> str:
    return uuid.uuid4().hex[:8]


def me(client: TestClient, headers: dict) -> str:
    response = client.get(f"{API}/auth/me", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


def role_id(client: TestClient, headers: dict, slug: str) -> str:
    return client.get(f"{API}/roles/slug/{slug}", headers=headers).json()["data"]["id"]


def fresh_customer(client: TestClient, admin: dict) -> tuple[str, dict]:
    """A new customer account: its id and headers."""
    email = unique_email("ticket")
    response = client.post(
        f"{API}/users",
        json={
            "first_name": "Quinn",
            "last_name": "Asker",
            "email": email,
            "password": PASSWORD,
            "status": "active",
            "role_ids": [role_id(client, admin, "customer")],
        },
        headers=admin,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"], bearer(sign_in(client, email))


def raise_ticket(client: TestClient, headers: dict, **extra) -> dict:
    payload = {
        "subject": f"qa-{tag()} Cannot sign in",
        "description": "The sign-in page keeps reloading.",
        **extra,
    }
    response = client.post(TICKETS, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def topic(client: TestClient, headers: dict, slug: str = "technical-issue") -> str:
    """The id of a seeded support category."""
    response = client.get(f"{DESK}/categories", headers=headers)
    assert response.status_code == 200, response.text
    return next(c["id"] for c in response.json()["data"] if c["slug"] == slug)


def detail(client: TestClient, headers: dict, ticket_id: str) -> dict:
    response = client.get(f"{TICKETS}/{ticket_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def move(client: TestClient, headers: dict, ticket_id: str, status: str, **extra):
    return client.patch(
        f"{TICKETS}/{ticket_id}/status",
        json={"status": status, **extra},
        headers=headers,
    )


def attach(
    client: TestClient,
    headers: dict,
    ticket_id: str,
    name: str = "qa-invoice.pdf",
    data: bytes = PDF,
    **params,
):
    return client.post(
        f"{TICKETS}/{ticket_id}/attachments",
        files={"file": (name, data, "application/octet-stream")},
        params=params,
        headers=headers,
    )


# -- What a ticket may be filed under, and the rules ----------------------------


def test_the_support_categories_are_the_seeded_topics(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{DESK}/categories", params=BN, headers=auth_headers(CUSTOMER)
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটের ক্যাটাগরিগুলো আনা হয়েছে।"
    assert {c["slug"] for c in response.json()["data"]} >= SEEDED_TOPICS
    assert (
        client.get(f"{DESK}/categories", headers=auth_headers(EDITOR)).status_code
        == 403
    )


def test_the_ticket_rules_come_from_the_settings(
    client: TestClient, auth_headers: Headers
) -> None:
    response = client.get(
        f"{DESK}/ticket-rules", params=BN, headers=auth_headers(CUSTOMER)
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটের নিয়মগুলো আনা হয়েছে।"
    assert response.json()["data"] == {
        "reopen_days": 7,
        "max_upload_mb": 10,
        "max_attachments_per_ticket": 20,
        "allowed_extensions": [
            ".csv",
            ".doc",
            ".docx",
            ".gif",
            ".jpeg",
            ".jpg",
            ".pdf",
            ".png",
            ".txt",
            ".webp",
            ".xls",
            ".xlsx",
        ],
    }
    assert (
        client.get(f"{DESK}/ticket-rules", headers=auth_headers(EDITOR)).status_code
        == 403
    )


# -- Raising ----------------------------------------------------------------------


def test_a_customer_raises_a_ticket(client: TestClient, auth_headers: Headers) -> None:
    customer = auth_headers(CUSTOMER)
    category_id = topic(client, customer)

    response = client.post(
        TICKETS,
        json={
            "subject": f"  qa-{tag()} Form broken  ",
            "description": "The contact form shows an error.",
            "category_id": category_id,
            # Not the requester's to choose: ignored.
            "priority": "urgent",
            "status": "resolved",
        },
        params=BN,
        headers=customer,
    )

    assert response.status_code == 201, response.text
    ticket = response.json()["data"]
    assert re.fullmatch(r"TKT-\d{4}-\d{6}", ticket["ticket_no"])
    assert response.json()["message"] == f"টিকিট {ticket['ticket_no']} তৈরি করা হয়েছে।"
    assert ticket["subject"].startswith("qa-") and ticket["subject"].endswith("broken")
    assert (ticket["status"], ticket["status_label"]) == ("open", "খোলা")
    assert (ticket["priority"], ticket["priority_label"]) == ("medium", "মাঝারি")
    assert (ticket["source"], ticket["source_label"]) == ("web", "ওয়েবসাইট")
    assert ticket["requester_id"] == me(client, customer)
    assert ticket["category"]["id"] == category_id
    assert ticket["category"]["name"] == "কারিগরি সমস্যা"

    page = detail(client, customer, ticket["id"])
    assert [(h["old_status"], h["new_status"]) for h in page["status_history"]] == [
        (None, "open")
    ]
    assert [a["activity_type"] for a in page["activities"]] == ["ticket_created"]
    assert page["assignments"] == []


def test_a_ticket_number_follows_the_last(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)

    first = raise_ticket(client, customer)["ticket_no"]
    second = raise_ticket(client, customer)["ticket_no"]

    prefix, _, number = first.rpartition("-")
    assert second == f"{prefix}-{int(number) + 1:06d}"


def test_a_ticket_needs_its_text_and_a_support_category(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)

    blank = client.post(
        TICKETS, json={"subject": "  ", "description": "Words."}, headers=customer
    )
    unknown = client.post(
        TICKETS,
        json={
            "subject": f"qa-{tag()}",
            "description": "Words.",
            "category_id": str(uuid.uuid4()),
        },
        params=BN,
        headers=customer,
    )

    assert blank.status_code == 422
    assert unknown.status_code == 400, unknown.text
    assert "নামে কোনো ক্যাটাগরি নেই" in unknown.json()["message"]
    assert (
        client.post(
            TICKETS,
            json={"subject": f"qa-{tag()}", "description": "Words."},
            headers=auth_headers(EDITOR),
        ).status_code
        == 403
    )


def test_an_inactive_topic_takes_no_ticket(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    category = client.post(
        f"{API}/categories",
        json={
            "name": f"QA Cat {tag()}",
            "category_type_id": SUPPORT_TYPE,
            "status": "inactive",
        },
        headers=admin,
    )
    assert category.status_code == 201, category.text

    response = client.post(
        TICKETS,
        json={
            "subject": f"qa-{tag()}",
            "description": "Words.",
            "category_id": category.json()["data"]["id"],
        },
        headers=auth_headers(CUSTOMER),
    )

    assert response.status_code == 400
    assert response.json()["message"].endswith("is inactive and takes no tickets.")


def test_a_category_holding_tickets_is_kept(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    category = client.post(
        f"{API}/categories",
        json={"name": f"QA Cat {tag()}", "category_type_id": SUPPORT_TYPE},
        headers=admin,
    ).json()["data"]
    raise_ticket(client, auth_headers(CUSTOMER), category_id=category["id"])

    response = client.delete(f"{API}/categories/{category['id']}", headers=admin)

    assert response.status_code == 409, response.text
    assert "1 support ticket(s)" in response.json()["message"]


# -- Who sees what ----------------------------------------------------------------


def test_a_customer_sees_only_their_own_tickets(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)
    _, stranger = fresh_customer(client, auth_headers(ADMIN))

    mine = client.get(TICKETS, params={"raised_by_me": True, **BN}, headers=customer)
    theirs = client.get(TICKETS, headers=stranger)

    assert mine.status_code == 200, mine.text
    assert mine.json()["message"] == "সাপোর্ট টিকিটগুলো আনা হয়েছে।"
    assert ticket["id"] in {t["id"] for t in mine.json()["data"]["items"]}
    assert ticket["id"] not in {t["id"] for t in theirs.json()["data"]["items"]}
    # Out of reach is not there, rather than forbidden.
    for path in (
        f"{TICKETS}/{ticket['id']}",
        f"{TICKETS}/by-no/{ticket['ticket_no']}",
        f"{TICKETS}/{ticket['id']}/messages",
        f"{TICKETS}/{ticket['id']}/attachments",
    ):
        assert client.get(path, headers=stranger).status_code == 404, path
    assert client.get(TICKETS, headers=auth_headers(EDITOR)).status_code == 403


def test_the_queue_is_filtered_and_searched(
    client: TestClient, auth_headers: Headers
) -> None:
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    desk = auth_headers(SUPPORT)

    found = client.get(
        TICKETS,
        params={"search": ticket["ticket_no"], "status": "open", "priority": "medium"},
        headers=desk,
    )
    missed = client.get(
        TICKETS,
        params={"search": ticket["ticket_no"], "status": "closed"},
        headers=desk,
    )

    assert [t["id"] for t in found.json()["data"]["items"]] == [ticket["id"]]
    assert missed.json()["data"]["items"] == []
    assert client.get(TICKETS, params={"status": "lost"}, headers=desk).status_code == (
        422
    )


def test_a_ticket_is_found_by_its_number(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)

    response = client.get(
        f"{TICKETS}/by-no/{ticket['ticket_no'].lower()}", params=BN, headers=customer
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটটি আনা হয়েছে।"
    assert response.json()["data"]["id"] == ticket["id"]
    assert client.get(f"{TICKETS}/by-no/{'X' * 40}", headers=customer).status_code == (
        422
    )
    assert (
        client.get(
            f"{TICKETS}/by-no/{ticket['ticket_no']}", headers=auth_headers(EDITOR)
        ).status_code
        == 403
    )


def test_a_ticket_page_says_everything_at_once(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)

    response = client.get(f"{TICKETS}/{ticket['id']}", params=BN, headers=customer)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটটি আনা হয়েছে।"
    page = response.json()["data"]
    assert page["ticket"]["description"] == "The sign-in page keeps reloading."
    assert page["activities"][0]["activity_type_label"] == "টিকিট তৈরি"
    assert page["activities"][0]["activity_description"] == (
        f"টিকিট {ticket['ticket_no']} তৈরি করা হয়েছে।"
    )
    assert page["feedback"] is None
    assert client.get(f"{TICKETS}/not-an-id", headers=customer).status_code == 422
    assert (
        client.get(f"{TICKETS}/{ticket['id']}", headers=auth_headers(EDITOR))
    ).status_code == 403


# -- Editing ----------------------------------------------------------------------


def test_the_requester_corrects_their_ticket_while_it_is_worked(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)
    subject = f"qa-{tag()} Cannot sign in on mobile"

    response = client.patch(
        f"{TICKETS}/{ticket['id']}",
        json={"subject": subject},
        params=BN,
        headers=customer,
    )
    blank = client.patch(
        f"{TICKETS}/{ticket['id']}", json={"subject": " "}, headers=customer
    )
    move(client, auth_headers(SUPPORT), ticket["id"], "resolved")
    finished = client.patch(
        f"{TICKETS}/{ticket['id']}", json={"subject": f"qa-{tag()}"}, headers=customer
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "টিকিটটি হালনাগাদ করা হয়েছে।"
    assert response.json()["data"]["subject"] == subject
    assert blank.status_code == 422
    assert finished.status_code == 400
    assert finished.json()["message"] == (
        "This ticket is resolved or closed and can no longer be edited."
    )
    assert (
        client.patch(
            f"{TICKETS}/{ticket['id']}",
            json={"subject": subject},
            headers=auth_headers(EDITOR),
        ).status_code
        == 403
    )


# -- The conversation -------------------------------------------------------------


def test_a_conversation_turns_the_ticket_round(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, desk = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    ticket = raise_ticket(client, customer)

    answer = client.post(
        f"{TICKETS}/{ticket['id']}/reply",
        json={"message": "Please clear your cookies."},
        params=BN,
        headers=desk,
    )
    waiting = detail(client, customer, ticket["id"])["ticket"]
    client.post(
        f"{TICKETS}/{ticket['id']}/reply",
        json={"message": "Still broken."},
        headers=customer,
    )
    worked = detail(client, customer, ticket["id"])["ticket"]

    assert answer.status_code == 201, answer.text
    assert answer.json()["message"] == "উত্তর পাঠানো হয়েছে।"
    assert waiting["status"] == "waiting_for_customer"
    assert waiting["first_response_at"] is not None
    assert worked["status"] == "in_progress"
    assert worked["total_replies"] == 2

    thread = client.get(
        f"{TICKETS}/{ticket['id']}/messages", params=BN, headers=customer
    )
    assert thread.status_code == 200, thread.text
    assert thread.json()["message"] == "টিকিটের বার্তাগুলো আনা হয়েছে।"
    lines = thread.json()["data"]
    assert [m["message"] for m in lines if not m["is_system_message"]] == [
        "Please clear your cookies.",
        "Still broken.",
    ]
    # The moves are lines in the thread too, in the reader's language.
    assert "অবস্থা খোলা থেকে গ্রাহকের অপেক্ষায় করা হয়েছে।" in [
        m["message"] for m in lines if m["is_system_message"]
    ]

    assert (
        client.post(
            f"{TICKETS}/{ticket['id']}/reply", json={"message": " "}, headers=customer
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{TICKETS}/{ticket['id']}/reply",
            json={"message": "Hi"},
            headers=auth_headers(EDITOR),
        ).status_code
        == 403
    )


def test_an_internal_note_stays_with_the_desk(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, desk = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    ticket = raise_ticket(client, customer)

    note = client.post(
        f"{TICKETS}/{ticket['id']}/internal-note",
        json={"message": "Known bug, fix on Monday."},
        params=BN,
        headers=desk,
    )

    assert note.status_code == 201, note.text
    assert note.json()["message"] == "অভ্যন্তরীণ নোট যোগ করা হয়েছে।"
    assert note.json()["data"]["is_internal_note"] is True
    seen_by_customer = detail(client, customer, ticket["id"])
    seen_by_desk = detail(client, desk, ticket["id"])
    assert seen_by_customer["messages"] == []
    assert "internal_note_added" not in [
        a["activity_type"] for a in seen_by_customer["activities"]
    ]
    assert [m["message"] for m in seen_by_desk["messages"]] == [
        "Known bug, fix on Monday."
    ]
    # A note moves nothing.
    assert seen_by_desk["ticket"]["status"] == "open"

    assert (
        client.post(
            f"{TICKETS}/{ticket['id']}/internal-note",
            json={"message": "Between us."},
            headers=customer,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{TICKETS}/{ticket['id']}/internal-note",
            json={"message": ""},
            headers=desk,
        ).status_code
        == 422
    )


# -- The desk's workflow ----------------------------------------------------------


def test_the_desk_hands_tickets_out(client: TestClient, auth_headers: Headers) -> None:
    admin, desk = auth_headers(ADMIN), auth_headers(SUPPORT)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    agent_id, admin_id = me(client, desk), me(client, admin)
    path = f"{TICKETS}/{ticket['id']}/assign"

    first = client.patch(path, json={"assigned_to": agent_id}, params=BN, headers=admin)
    client.patch(
        path, json={"assigned_to": admin_id, "reason": "Holiday"}, headers=admin
    )
    client.patch(path, json={"assigned_to": None}, headers=admin)

    assert first.status_code == 200, first.text
    assert first.json()["message"] == "টিকিটের বরাদ্দ সংরক্ষণ করা হয়েছে।"
    assert first.json()["data"]["assignee"]["id"] == agent_id
    # Picked up: no longer untouched.
    assert first.json()["data"]["status"] == "in_progress"

    history = client.get(
        f"{TICKETS}/{ticket['id']}/assignments", params=BN, headers=admin
    )
    assert history.status_code == 200, history.text
    assert history.json()["message"] == "বরাদ্দের ইতিহাস আনা হয়েছে।"
    assert [(h["assigned_from"], h["assigned_to"]) for h in history.json()["data"]] == [
        (None, agent_id),
        (agent_id, admin_id),
        (admin_id, None),
    ]

    customer_id = ticket["requester_id"]
    not_an_agent = client.patch(path, json={"assigned_to": customer_id}, headers=admin)
    assert not_an_agent.status_code == 422
    assert "not an active member of the support team" in (
        not_an_agent.json()["message"]
    )
    assert client.patch(path, json={}, headers=admin).status_code == 422
    assert (
        client.patch(
            path, json={"assigned_to": agent_id}, headers=auth_headers(CUSTOMER)
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"{TICKETS}/{ticket['id']}/assignments", headers=auth_headers(CUSTOMER)
        ).status_code
        == 403
    )


def test_status_moves_keep_to_the_lifecycle(
    client: TestClient, auth_headers: Headers
) -> None:
    desk = auth_headers(SUPPORT)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))

    held = move(client, desk, ticket["id"], "on_hold", remarks="Waiting on supplier")
    resolved = move(client, desk, ticket["id"], "resolved")
    backwards = move(client, desk, ticket["id"], "on_hold")

    assert held.status_code == 200, held.text
    assert resolved.json()["data"]["resolved_at"] is not None
    assert backwards.status_code == 400
    assert backwards.json()["message"] == (
        "A ticket cannot move from Resolved to On hold."
    )
    assert move(client, desk, ticket["id"], "closed").status_code == 200

    history = client.get(
        f"{TICKETS}/{ticket['id']}/status-history", params=BN, headers=desk
    )
    assert history.status_code == 200, history.text
    assert history.json()["message"] == "অবস্থার ইতিহাস আনা হয়েছে।"
    moves = [(h["old_status"], h["new_status"]) for h in history.json()["data"]]
    assert moves == [
        (None, "open"),
        ("open", "on_hold"),
        ("on_hold", "resolved"),
        ("resolved", "closed"),
    ]
    assert history.json()["data"][1]["remarks"] == "Waiting on supplier"
    assert history.json()["data"][1]["new_status_label"] == "স্থগিত"

    assert move(client, desk, ticket["id"], "lost").status_code == 422
    assert move(
        client, auth_headers(CUSTOMER), ticket["id"], "on_hold"
    ).status_code == (403)
    assert (
        client.get(
            f"{TICKETS}/{ticket['id']}/status-history", headers=auth_headers(CUSTOMER)
        ).status_code
        == 403
    )


def test_a_status_move_says_so_in_bengali(
    client: TestClient, auth_headers: Headers
) -> None:
    ticket = raise_ticket(client, auth_headers(CUSTOMER))

    response = client.patch(
        f"{TICKETS}/{ticket['id']}/status",
        json={"status": "in_progress"},
        params=BN,
        headers=auth_headers(SUPPORT),
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "টিকিটের অবস্থা হালনাগাদ করা হয়েছে।"
    assert response.json()["data"]["status_label"] == "চলমান"


def test_the_desk_sets_priority_and_category(
    client: TestClient, auth_headers: Headers
) -> None:
    desk = auth_headers(SUPPORT)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    billing = topic(client, desk, "payment-issue")

    priority = client.patch(
        f"{TICKETS}/{ticket['id']}/priority",
        json={"priority": "urgent", "reason": "Cannot pay"},
        params=BN,
        headers=desk,
    )
    category = client.patch(
        f"{TICKETS}/{ticket['id']}/category",
        json={"category_id": billing},
        params=BN,
        headers=desk,
    )

    assert priority.status_code == 200, priority.text
    assert priority.json()["message"] == "টিকিটের অগ্রাধিকার হালনাগাদ করা হয়েছে।"
    assert priority.json()["data"]["priority_label"] == "জরুরি"
    assert category.status_code == 200, category.text
    assert category.json()["message"] == "টিকিটের ক্যাটাগরি হালনাগাদ করা হয়েছে।"
    assert category.json()["data"]["category"]["slug"] == "payment-issue"

    cleared = client.patch(
        f"{TICKETS}/{ticket['id']}/category", json={"category_id": None}, headers=desk
    )
    assert cleared.json()["data"]["category"] is None
    lines = [
        a["activity_description"]
        for a in detail(client, desk, ticket["id"])["activities"]
    ]
    assert "Priority changed from Medium to Urgent." in lines
    assert "Category removed." in lines

    assert (
        client.patch(
            f"{TICKETS}/{ticket['id']}/priority", json={"priority": "x"}, headers=desk
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"{TICKETS}/{ticket['id']}/category",
            json={"category_id": str(uuid.uuid4())},
            headers=desk,
        ).status_code
        == 400
    )
    assert (
        client.patch(
            f"{TICKETS}/{ticket['id']}/category",
            json={"category_id": "not-an-id"},
            headers=desk,
        ).status_code
        == 422
    )
    for route, body in (
        ("priority", {"priority": "low"}),
        ("category", {"category_id": None}),
    ):
        assert (
            client.patch(
                f"{TICKETS}/{ticket['id']}/{route}",
                json=body,
                headers=auth_headers(CUSTOMER),
            ).status_code
            == 403
        ), route


def test_a_ticket_is_escalated_once(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    path = f"{TICKETS}/{ticket['id']}/escalate"

    first = client.patch(
        path,
        json={"reason": "Third time this week", "assigned_to": me(client, admin)},
        params=BN,
        headers=admin,
    )
    again = client.patch(path, json={"reason": "Again"}, headers=admin)

    assert first.status_code == 200, first.text
    assert first.json()["message"] == "টিকিটটি এসকেলেট করা হয়েছে।"
    escalated = first.json()["data"]
    assert (escalated["status"], escalated["is_escalated"]) == ("escalated", True)
    assert escalated["escalation_reason"] == "Third time this week"
    assert escalated["assigned_to"] == me(client, admin)
    assert again.status_code == 409
    assert client.patch(path, json={"reason": " "}, headers=admin).status_code == 422
    assert (
        client.patch(
            path, json={"reason": "Please"}, headers=auth_headers(CUSTOMER)
        ).status_code
        == 403
    )


# -- Closing, reopening, rating ---------------------------------------------------


def test_the_requester_closes_and_reopens(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)
    close = f"{TICKETS}/{ticket['id']}/close"
    reopen = f"{TICKETS}/{ticket['id']}/reopen"

    closed = client.post(close, json={"remarks": "Sorted"}, params=BN, headers=customer)
    twice = client.post(close, headers=customer)
    silent = client.post(
        f"{TICKETS}/{ticket['id']}/reply", json={"message": "Hi"}, headers=customer
    )
    reopened = client.post(
        reopen, json={"reason": "It broke again"}, params=BN, headers=customer
    )

    assert closed.status_code == 200, closed.text
    assert closed.json()["message"] == "টিকিটটি বন্ধ করা হয়েছে।"
    assert closed.json()["data"]["status"] == "closed"
    assert twice.status_code == 409
    assert silent.status_code == 400
    assert silent.json()["message"] == "This ticket is closed. Reopen it to reply."
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["message"] == "টিকিটটি আবার খোলা হয়েছে।"
    assert reopened.json()["data"]["status"] == "reopened"
    assert reopened.json()["data"]["closed_at"] is None

    assert client.post(reopen, headers=customer).status_code == 400
    assert (
        client.post(close, json={"remarks": "x" * 600}, headers=customer).status_code
        == 422
    )
    assert (
        client.post(reopen, json={"reason": "x" * 600}, headers=customer).status_code
        == 422
    )
    for path in (close, reopen):
        assert client.post(path, headers=auth_headers(EDITOR)).status_code == 403


async def test_a_ticket_closed_long_ago_stays_closed(
    client: TestClient, auth_headers: Headers, session: AsyncSession
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)
    client.post(f"{TICKETS}/{ticket['id']}/close", headers=customer)
    await session.execute(
        text(
            "UPDATE support_tickets SET closed_at = now() - interval '30 days' "
            "WHERE id = :id"
        ),
        {"id": ticket["id"]},
    )
    await session.commit()

    response = client.post(f"{TICKETS}/{ticket['id']}/reopen", headers=customer)

    assert response.status_code == 400
    assert response.json()["message"].startswith(
        "It is too late to reopen this ticket: a ticket can be reopened within 7 day(s)"
    )


def test_the_requester_rates_a_finished_ticket_once(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, desk = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    ticket = raise_ticket(client, customer)
    path = f"{TICKETS}/{ticket['id']}/feedback"

    early = client.post(path, json={"rating": 5}, headers=customer)
    move(client, desk, ticket["id"], "resolved")
    rated = client.post(
        path, json={"rating": 4, "feedback": "Quick."}, params=BN, headers=customer
    )
    again = client.post(path, json={"rating": 5}, headers=customer)

    assert early.status_code == 400
    assert rated.status_code == 201, rated.text
    assert rated.json()["message"] == "আপনার মতামতের জন্য ধন্যবাদ।"
    assert (rated.json()["data"]["rating"], rated.json()["data"]["feedback"]) == (
        4,
        "Quick.",
    )
    assert again.status_code == 409
    page = detail(client, desk, ticket["id"])
    assert page["ticket"]["satisfaction_rating"] == 4
    assert page["feedback"]["rating"] == 4

    assert client.post(path, json={"rating": 6}, headers=customer).status_code == 422
    assert client.post(path, json={"rating": 5}, headers=desk).status_code == 403
    assert (
        client.post(path, json={"rating": 5}, headers=auth_headers(EDITOR)).status_code
        == 403
    )


def test_a_duplicate_is_merged_into_the_ticket_that_carries_on(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, admin = auth_headers(CUSTOMER), auth_headers(ADMIN)
    duplicate = raise_ticket(client, customer)
    original = raise_ticket(client, customer)
    client.post(
        f"{TICKETS}/{duplicate['id']}/reply",
        json={"message": "Same problem as before."},
        headers=customer,
    )
    attach(client, customer, duplicate["id"])
    path = f"{TICKETS}/{duplicate['id']}/merge"

    response = client.post(
        path,
        json={"target_ticket_id": original["id"], "reason": "Same problem"},
        params=BN,
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "টিকিটগুলো একত্র করা হয়েছে।"
    target = response.json()["data"]
    assert target["id"] == original["id"]
    assert (target["total_replies"], target["attachment_count"]) == (1, 1)
    folded = detail(client, admin, duplicate["id"])["ticket"]
    assert folded["merged_into_id"] == original["id"]
    assert folded["status"] == "closed"
    assert (folded["total_replies"], folded["attachment_count"]) == (0, 0)
    thread = detail(client, customer, original["id"])["messages"]
    assert "Same problem as before." in [m["message"] for m in thread]

    reopened = client.post(f"{TICKETS}/{duplicate['id']}/reopen", headers=customer)
    assert reopened.status_code == 400
    assert (
        client.post(
            path, json={"target_ticket_id": duplicate["id"]}, headers=admin
        ).status_code
        == 400
    )
    assert client.post(path, json={}, headers=admin).status_code == 422
    assert (
        client.post(
            path,
            json={"target_ticket_id": original["id"]},
            headers=auth_headers(SUPPORT),
        ).status_code
        == 409
    )
    assert (
        client.post(
            path, json={"target_ticket_id": original["id"]}, headers=customer
        ).status_code
        == 403
    )


# -- Attachments ------------------------------------------------------------------


def test_a_file_is_attached_served_and_removed(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)
    _, stranger = fresh_customer(client, auth_headers(ADMIN))

    uploaded = attach(client, customer, ticket["id"], lang="bn")

    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["message"] == "ফাইল সংযুক্ত করা হয়েছে।"
    attachment = uploaded.json()["data"]
    assert attachment["original_name"] == "qa-invoice.pdf"
    assert attachment["file_size"] == len(PDF)
    assert "file_path" not in attachment

    listed = client.get(
        f"{TICKETS}/{ticket['id']}/attachments", params=BN, headers=customer
    )
    assert listed.json()["message"] == "টিকিটের সংযুক্তিগুলো আনা হয়েছে।"
    assert [a["id"] for a in listed.json()["data"]] == [attachment["id"]]

    download = f"{DESK}/attachments/{attachment['id']}/download"
    served = client.get(download, headers=customer)
    assert served.status_code == 200
    assert served.content == PDF
    assert served.headers["content-type"] == "application/pdf"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "qa-invoice.pdf" in served.headers["content-disposition"]
    assert client.get(download, headers=stranger).status_code == 404
    assert client.get(download, headers=auth_headers(EDITOR)).status_code == 403

    removed = client.delete(
        f"{DESK}/attachments/{attachment['id']}", params=BN, headers=customer
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["message"] == "সংযুক্তিটি সরানো হয়েছে।"
    assert client.get(download, headers=customer).status_code == 404
    assert detail(client, customer, ticket["id"])["ticket"]["attachment_count"] == 0


def test_only_checked_files_are_attached(
    client: TestClient, auth_headers: Headers
) -> None:
    customer = auth_headers(CUSTOMER)
    ticket = raise_ticket(client, customer)

    program = attach(client, customer, ticket["id"], name="qa-tool.exe", data=b"MZ")
    disguised = attach(client, customer, ticket["id"], name="qa-a.pdf", data=png(2, 2))
    image = attach(client, customer, ticket["id"], name="qa-screen.png", data=png(4, 4))

    assert program.status_code == 422
    assert program.json()["message"].startswith(
        "Files of type .exe cannot be attached."
    )
    assert disguised.status_code == 422
    assert image.status_code == 201, image.text
    assert image.json()["data"]["mime_type"] == "image/png"
    assert attach(client, auth_headers(EDITOR), ticket["id"]).status_code == 403
    assert (
        client.get(
            f"{TICKETS}/{ticket['id']}/attachments", headers=auth_headers(EDITOR)
        ).status_code
        == 403
    )


def test_a_file_goes_with_a_reply_not_a_note(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, desk = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    ticket = raise_ticket(client, customer)
    reply = client.post(
        f"{TICKETS}/{ticket['id']}/reply",
        json={"message": "Here is the invoice."},
        headers=customer,
    ).json()["data"]
    note = client.post(
        f"{TICKETS}/{ticket['id']}/internal-note",
        json={"message": "Checked it."},
        headers=desk,
    ).json()["data"]

    with_reply = attach(client, customer, ticket["id"], message_id=reply["id"])
    with_note = attach(client, desk, ticket["id"], message_id=note["id"])

    assert with_reply.status_code == 201, with_reply.text
    assert with_reply.json()["data"]["message_id"] == reply["id"]
    assert with_note.status_code == 422


def test_the_requester_cannot_remove_the_desks_file(
    client: TestClient, auth_headers: Headers
) -> None:
    customer, desk = auth_headers(CUSTOMER), auth_headers(SUPPORT)
    ticket = raise_ticket(client, customer)
    attachment = attach(client, desk, ticket["id"]).json()["data"]

    response = client.delete(f"{DESK}/attachments/{attachment['id']}", headers=customer)

    assert response.status_code == 403
    assert (
        client.delete(
            f"{DESK}/attachments/{attachment['id']}", headers=auth_headers(EDITOR)
        ).status_code
        == 403
    )
    assert client.delete(f"{DESK}/attachments/nope", headers=desk).status_code == 422


# -- The agent's own queue --------------------------------------------------------


def test_my_tickets_are_the_ones_handed_to_me(
    client: TestClient, auth_headers: Headers
) -> None:
    desk, admin = auth_headers(SUPPORT), auth_headers(ADMIN)
    mine = raise_ticket(client, auth_headers(CUSTOMER))
    other = raise_ticket(client, auth_headers(CUSTOMER))
    client.patch(
        f"{TICKETS}/{mine['id']}/assign",
        json={"assigned_to": me(client, desk)},
        headers=admin,
    )

    response = client.get(
        f"{DESK}/my-tickets", params={"search": "qa-", **BN}, headers=desk
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "আপনাকে বরাদ্দ করা টিকিটগুলো আনা হয়েছে।"
    ids = {t["id"] for t in response.json()["data"]["items"]}
    assert mine["id"] in ids and other["id"] not in ids
    customer_queue = client.get(f"{DESK}/my-tickets", headers=auth_headers(CUSTOMER))
    assert customer_queue.json()["data"]["items"] == []
    assert (
        client.get(f"{DESK}/my-tickets", params={"status": "x"}, headers=desk)
    ).status_code == 422
    assert (
        client.get(f"{DESK}/my-tickets", headers=auth_headers(EDITOR)).status_code
        == 403
    )


def test_my_statistics_count_my_queue(
    client: TestClient, auth_headers: Headers
) -> None:
    desk = auth_headers(SUPPORT)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    client.patch(
        f"{TICKETS}/{ticket['id']}/assign",
        json={"assigned_to": me(client, desk)},
        headers=auth_headers(ADMIN),
    )

    response = client.get(f"{DESK}/my-statistics", params=BN, headers=desk)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটের পরিসংখ্যান আনা হয়েছে।"
    stats = response.json()["data"]
    assert stats["in_progress_tickets"] >= 1
    labels = {entry["key"]: entry["label"] for entry in stats["by_status"]}
    assert labels["in_progress"] == "চলমান"
    assert (
        client.get(f"{DESK}/my-statistics", headers=auth_headers(EDITOR)).status_code
        == 403
    )


# -- The desk's administration ----------------------------------------------------


def test_the_whole_queue_is_the_desks(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    requester_id, stranger = fresh_customer(client, admin)
    ticket = raise_ticket(client, stranger)

    response = client.get(
        ADMIN_TICKETS,
        params={"requester_id": requester_id, "unassigned": True, **BN},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট টিকিটগুলো আনা হয়েছে।"
    assert [t["id"] for t in response.json()["data"]["items"]] == [ticket["id"]]
    assert response.json()["data"]["items"][0]["requester"]["email"].endswith(
        "@tests.webify.example.com"
    )
    assert (
        client.get(ADMIN_TICKETS, params={"date_from": "soon"}, headers=admin)
    ).status_code == 422
    assert client.get(ADMIN_TICKETS, headers=auth_headers(CUSTOMER)).status_code == 403


def test_the_desk_raises_a_ticket_for_a_customer(
    client: TestClient, auth_headers: Headers
) -> None:
    admin, desk = auth_headers(ADMIN), auth_headers(SUPPORT)
    requester_id, requester = fresh_customer(client, admin)
    payload = {
        "subject": f"qa-{tag()} Phoned in",
        "description": "Cannot pay by card.",
        "requester_id": requester_id,
        "priority": "high",
        "assigned_to": me(client, desk),
    }

    response = client.post(ADMIN_TICKETS, json=payload, params=BN, headers=desk)

    assert response.status_code == 201, response.text
    ticket = response.json()["data"]
    assert response.json()["message"] == f"টিকিট {ticket['ticket_no']} তৈরি করা হয়েছে।"
    assert (ticket["source"], ticket["priority"]) == ("admin", "high")
    assert ticket["status"] == "in_progress"
    assert ticket["requester_id"] == requester_id
    # Theirs now: the customer sees it.
    assert detail(client, requester, ticket["id"])["ticket"]["id"] == ticket["id"]

    unknown = client.post(
        ADMIN_TICKETS,
        json={**payload, "requester_id": str(uuid.uuid4()), "assigned_to": None},
        headers=desk,
    )
    assert unknown.status_code == 422
    missing = {key: value for key, value in payload.items() if key != "requester_id"}
    assert client.post(ADMIN_TICKETS, json=missing, headers=desk).status_code == 422
    assert (
        client.post(ADMIN_TICKETS, json=payload, headers=auth_headers(CUSTOMER))
    ).status_code == 403


def test_a_ticket_is_deleted_and_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    path = f"{TICKETS}/{ticket['id']}"

    # The desk runs tickets but does not delete them.
    assert client.delete(path, headers=auth_headers(SUPPORT)).status_code == 403
    deleted = client.delete(path, params=BN, headers=admin)
    gone = client.get(path, headers=admin)
    restored = client.post(f"{path}/restore", params=BN, headers=admin)

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "টিকিটটি মুছে ফেলা হয়েছে।"
    assert gone.status_code == 404
    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "টিকিটটি পুনরুদ্ধার করা হয়েছে।"
    assert detail(client, admin, ticket["id"])["ticket"]["id"] == ticket["id"]
    assert client.delete(f"{TICKETS}/{uuid.uuid4()}", headers=admin).status_code == 404
    assert client.post(f"{TICKETS}/nope/restore", headers=admin).status_code == 422
    assert (
        client.post(f"{path}/restore", headers=auth_headers(SUPPORT)).status_code == 403
    )


def test_the_report_counts_the_whole_desk(
    client: TestClient, auth_headers: Headers
) -> None:
    raise_ticket(client, auth_headers(CUSTOMER))
    admin = auth_headers(ADMIN)

    response = client.get(f"{DESK}/reports", params=BN, headers=admin)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাপোর্ট রিপোর্ট তৈরি হয়েছে।"
    stats = response.json()["data"]
    assert stats["total_tickets"] >= 1
    assert stats["open_tickets"] >= 1
    assert [p["label"] for p in stats["by_priority"]] == [
        "নিম্ন",
        "মাঝারি",
        "উচ্চ",
        "জরুরি",
    ]
    assert (
        client.get(f"{DESK}/reports", params={"date_to": "later"}, headers=admin)
    ).status_code == 422
    assert client.get(
        f"{DESK}/reports", headers=auth_headers(CUSTOMER)
    ).status_code == (403)


def test_the_queue_is_exported_as_csv(
    client: TestClient, auth_headers: Headers
) -> None:
    ticket = raise_ticket(client, auth_headers(CUSTOMER))
    admin = auth_headers(ADMIN)

    response = client.get(
        f"{DESK}/reports/export",
        params={"search": ticket["ticket_no"], **BN},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert "support-tickets.csv" in response.headers["content-disposition"]
    heading, row = list(csv.reader(io.StringIO(response.text)))
    assert heading[0] == "টিকিট নম্বর"
    assert row[0] == ticket["ticket_no"]
    assert row[1] == ticket["subject"]
    assert (
        client.get(
            f"{DESK}/reports/export", params={"status": "lost"}, headers=admin
        ).status_code
        == 422
    )
    assert (
        client.get(f"{DESK}/reports/export", headers=auth_headers(CUSTOMER))
    ).status_code == 403
