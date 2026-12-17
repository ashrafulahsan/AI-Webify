"""The newsletter: the website's signup, confirm and unsubscribe, and the
list staff run.

Every address a test uses is a `unique_email()`, which the cleanup removes,
and every signup comes from a connection of its own (`X-Forwarded-For`), so
the rate limit counts each test's signups alone. Webify sends no mail, so
the confirmation links are caught by swapping the service's sender.
"""

import uuid
from collections.abc import AsyncIterator, Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.subscriptions.tokens import build_unsubscribe_token
from tests.integration.support import (
    ADMIN,
    API,
    CUSTOMER,
    EDITOR,
    SUPPORT,
    remove_test_subscriptions,
    unique_email,
)

Headers = Callable[[str], dict[str, str]]

LIST = f"{API}/subscriptions"
NEWSLETTER = f"{API}/newsletter"
REQUESTED = "Thanks. If that address still needs confirming, a link is on its way."


@pytest.fixture(autouse=True)
async def cleanup(session: AsyncSession) -> AsyncIterator[None]:
    yield
    await remove_test_subscriptions(session)


class Outbox:
    """Keeps the confirmation links the service would have mailed."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    async def send(self, email: str, link: str, *, language: str) -> None:
        self.sent.append((email, link, language))

    def to(self, email: str) -> list[tuple[str, str]]:
        return [(link, language) for to, link, language in self.sent if to == email]

    def token_for(self, email: str) -> str:
        return self.to(email)[-1][0].rsplit("token=", 1)[1]


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    box = Outbox()
    monkeypatch.setattr(
        "app.modules.subscriptions.services.subscription.default_sender", box
    )
    return box


def visitor() -> dict[str, str]:
    """A visitor at a connection no other test uses."""
    return {
        "X-Forwarded-For": f"2001:db8::{uuid.uuid4().hex[:4]}:{uuid.uuid4().hex[:4]}"
    }


def sign_up(client: TestClient, email: str | None = None, **extra) -> str:
    """Sign an address up from the website; returns it as stored."""
    email = email or unique_email("reader")
    response = client.post(
        f"{NEWSLETTER}/subscribe", json={"email": email, **extra}, headers=visitor()
    )
    assert response.status_code == 200, response.text
    return email.lower()


def add(client: TestClient, headers: dict, **extra) -> dict:
    """Add an address from the admin panel; returns it as the API reads."""
    payload = {"email": unique_email("listed"), **extra}
    response = client.post(LIST, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def by_email(client: TestClient, headers: dict, email: str, **params) -> dict:
    response = client.get(f"{LIST}/by-email/{email}", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


# -- The website ------------------------------------------------------------------


def test_a_visitor_signs_up_and_confirms(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    admin = auth_headers(ADMIN)
    email = unique_email("Reader")
    address = visitor()

    response = client.post(
        f"{NEWSLETTER}/subscribe",
        json={"email": email.upper(), "name": "  Jane ", "source": "footer"},
        headers=address,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == REQUESTED
    assert response.json()["data"] is None
    email = email.lower()
    pending = by_email(client, admin, email)
    assert (pending["status"], pending["status_label"]) == (
        "pending",
        "Awaiting confirmation",
    )
    assert (pending["name"], pending["source"], pending["language"]) == (
        "Jane",
        "footer",
        "en",
    )
    assert pending["signup_ip"] == address["X-Forwarded-For"]
    assert pending["is_mailable"] is False
    assert pending["confirmation_expires_at"] is not None
    assert "confirmation_token_hash" not in pending

    confirmed = client.post(
        f"{NEWSLETTER}/confirm", json={"token": outbox.token_for(email)}
    )

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["message"] == "Your subscription is confirmed."
    assert confirmed.json()["data"] == {
        "email": email,
        "status": "subscribed",
        "status_label": "Subscribed",
        "confirmed_at": confirmed.json()["data"]["confirmed_at"],
        "unsubscribed_at": None,
    }
    assert by_email(client, admin, email)["is_mailable"] is True


def test_a_confirmation_link_works_once(client: TestClient, outbox: Outbox) -> None:
    email = sign_up(client)
    token = outbox.token_for(email)
    assert client.post(f"{NEWSLETTER}/confirm", json={"token": token}).is_success

    again = client.post(
        f"{NEWSLETTER}/confirm", json={"token": token}, params={"lang": "bn"}
    )
    empty = client.post(f"{NEWSLETTER}/confirm", json={"token": ""})

    assert again.status_code == 404, again.text
    assert again.json()["message"] == (
        "এই নিশ্চিতকরণ লিংকটি সঠিক নয়, অথবা আগেই ব্যবহার করা হয়েছে।"
    )
    assert empty.status_code == 422
    assert empty.json()["errors"][0]["field"] == "body.token"


async def test_an_expired_link_is_refused(
    client: TestClient, outbox: Outbox, session: AsyncSession
) -> None:
    email = sign_up(client)
    await session.execute(
        text("""
            UPDATE subscriptions
            SET confirmation_expires_at = now() - interval '1 day'
            WHERE email = :email
            """),
        {"email": email},
    )
    await session.commit()

    response = client.post(
        f"{NEWSLETTER}/confirm",
        json={"token": outbox.token_for(email)},
        params={"lang": "bn"},
    )

    assert response.status_code == 400, response.text
    assert response.json()["message"] == (
        "এই নিশ্চিতকরণ লিংকটির মেয়াদ শেষ হয়ে গেছে। অনুগ্রহ করে আবার সাইন-আপ করুন।"
    )


def test_the_signup_answers_in_the_visitors_language(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    email = unique_email("bangla")

    response = client.post(
        f"{NEWSLETTER}/subscribe",
        json={"email": email},
        params={"lang": "bn"},
        headers=visitor(),
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == (
        "ধন্যবাদ। ঠিকানাটি নিশ্চিত করার প্রয়োজন থাকলে একটি লিংক পাঠানো হচ্ছে।"
    )
    assert by_email(client, auth_headers(ADMIN), email)["language"] == "bn"
    assert outbox.to(email)[0][1] == "bn"


def test_the_signup_says_the_same_whoever_is_on_the_list(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    listed = add(client, auth_headers(ADMIN))
    new = unique_email("new")

    replies = [
        client.post(
            f"{NEWSLETTER}/subscribe", json={"email": email}, headers=visitor()
        ).json()
        for email in (listed["email"], new, new)
    ]

    assert all(reply == replies[0] for reply in replies), replies
    # Only the new address got a link, and only once.
    assert outbox.to(listed["email"]) == []
    assert len(outbox.to(new)) == 1


def test_the_signup_refuses_a_bad_address(client: TestClient) -> None:
    response = client.post(
        f"{NEWSLETTER}/subscribe",
        json={"email": "not-an-address"},
        params={"lang": "bn"},
        headers=visitor(),
    )

    assert response.status_code == 422, response.text
    error = response.json()["errors"][0]
    assert (error["field"], error["message"]) == (
        "body.email",
        "সঠিক ইমেইল ঠিকানা দিন।",
    )


def test_the_signup_is_rate_limited_per_connection(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    address = visitor()
    listed = add(client, auth_headers(ADMIN))
    # A signup for an address already on the list counts like any other.
    emails = [listed["email"], *(unique_email("flood") for _ in range(4))]
    for email in emails:
        reply = client.post(
            f"{NEWSLETTER}/subscribe", json={"email": email}, headers=address
        )
        assert reply.status_code == 200, reply.text

    refused = client.post(
        f"{NEWSLETTER}/subscribe",
        json={"email": unique_email("flood")},
        params={"lang": "bn"},
        headers=address,
    )
    elsewhere = client.post(
        f"{NEWSLETTER}/subscribe",
        json={"email": unique_email("other")},
        headers=visitor(),
    )

    assert refused.status_code == 429, refused.text
    assert refused.json()["message"] == (
        "এই সংযোগ থেকে অনেকবার সাইন-আপ করা হয়েছে। একটু পরে আবার চেষ্টা করুন।"
    )
    assert elsewhere.status_code == 200


def test_a_reader_unsubscribes_by_link(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    listed = add(client, admin)
    token = build_unsubscribe_token(uuid.UUID(listed["id"]))

    response = client.post(
        f"{NEWSLETTER}/unsubscribe",
        json={"token": token, "reason": " Too many emails "},
        params={"lang": "bn"},
    )
    again = client.post(f"{NEWSLETTER}/unsubscribe", json={"token": token})

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "আপনাকে আনসাবস্ক্রাইব করা হয়েছে।"
    data = response.json()["data"]
    assert (data["status"], data["status_label"]) == (
        "unsubscribed",
        "আনসাবস্ক্রাইব করা",
    )
    assert again.status_code == 200
    assert again.json()["data"]["unsubscribed_at"] == data["unsubscribed_at"]
    stored = by_email(client, admin, listed["email"])
    assert stored["unsubscribe_reason"] == "Too many emails"
    assert stored["is_mailable"] is False


def test_a_forged_unsubscribe_link_is_refused(client: TestClient) -> None:
    forged = client.post(
        f"{NEWSLETTER}/unsubscribe",
        json={"token": f"{uuid.uuid4()}.{'0' * 64}"},
        params={"lang": "bn"},
    )
    too_long = client.post(f"{NEWSLETTER}/unsubscribe", json={"token": "x" * 300})

    assert forged.status_code == 404, forged.text
    assert forged.json()["message"] == "এই আনসাবস্ক্রাইব লিংকটি সঠিক নয়।"
    assert too_long.status_code == 422


def test_a_deleted_address_signing_up_comes_back_pending(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    admin = auth_headers(ADMIN)
    listed = add(client, admin)
    assert client.delete(f"{LIST}/{listed['id']}", headers=admin).is_success

    sign_up(client, listed["email"])

    revived = by_email(client, admin, listed["email"])
    assert revived["id"] == listed["id"]
    assert (revived["status"], revived["deleted_at"]) == ("pending", None)
    assert len(outbox.to(listed["email"])) == 1


# -- The list ---------------------------------------------------------------------


def test_staff_add_an_address_already_confirmed(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    admin = auth_headers(ADMIN)
    email = unique_email("Added")

    response = client.post(
        LIST,
        json={"email": email, "name": "Jane", "language": "bn"},
        params={"lang": "bn"},
        headers=admin,
    )

    assert response.status_code == 201, response.text
    assert response.json()["message"] == "সাবস্ক্রিপশনটি যোগ করা হয়েছে।"
    data = response.json()["data"]
    assert data["email"] == email.lower()
    assert (data["status"], data["status_label"]) == ("subscribed", "সাবস্ক্রাইব করা")
    assert (data["source"], data["language"], data["is_mailable"]) == (
        "admin",
        "bn",
        True,
    )
    me = client.get(f"{API}/auth/me", headers=admin).json()["data"]["id"]
    assert data["created_by"] == data["updated_by"] == me
    assert data["confirmed_at"] is not None
    assert outbox.sent == []

    twice = client.post(
        LIST, json={"email": email}, params={"lang": "bn"}, headers=admin
    )
    assert twice.status_code == 409, twice.text
    assert twice.json()["message"] == (
        f"'{email.lower()}' ঠিকানাটি আগে থেকেই তালিকায় আছে।"
    )
    bad = client.post(LIST, json={"email": "nope"}, headers=admin)
    assert bad.status_code == 422


def test_the_list_is_for_the_staff_who_run_it(
    client: TestClient, auth_headers: Headers
) -> None:
    payload = {"email": unique_email("editor")}

    assert client.get(LIST).status_code == 401
    assert client.get(LIST, headers=auth_headers(CUSTOMER)).status_code == 403
    assert client.get(LIST, headers=auth_headers(SUPPORT)).status_code == 200
    assert (
        client.post(LIST, json=payload, headers=auth_headers(SUPPORT)).status_code
        == 403
    )
    # bwin's content manager runs the newsletter, and so does the editor.
    created = client.post(LIST, json=payload, headers=auth_headers(EDITOR))
    assert created.status_code == 201, created.text
    gone = client.delete(
        f"{LIST}/{created.json()['data']['id']}", headers=auth_headers(EDITOR)
    )
    assert gone.status_code == 200


def test_the_list_is_searched_and_filtered(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    source = f"qa-{uuid.uuid4().hex[:8]}"
    confirmed = add(client, admin, source=source, language="bn")
    pending_email = sign_up(client, source=source)

    def emails(**params) -> list[str]:
        response = client.get(LIST, params={"source": source, **params}, headers=admin)
        assert response.status_code == 200, response.text
        return sorted(item["email"] for item in response.json()["data"]["items"])

    assert emails() == sorted([confirmed["email"], pending_email])
    assert emails(status="pending") == [pending_email]
    assert emails(mailable_only=True) == [confirmed["email"]]
    assert emails(language="bn") == [confirmed["email"]]
    assert emails(search=pending_email.split("@")[0]) == [pending_email]
    bn = client.get(
        LIST,
        params={"source": source, "status": "pending", "lang": "bn"},
        headers=admin,
    )
    assert bn.json()["message"] == "সাবস্ক্রিপশনগুলো আনা হয়েছে।"
    assert bn.json()["data"]["items"][0]["status_label"] == "নিশ্চিতকরণের অপেক্ষায়"
    assert client.get(LIST, params={"status": "gone"}, headers=admin).status_code == 422
    customer = client.get(f"{LIST}/statistics", headers=auth_headers(CUSTOMER))
    assert customer.status_code == 403


def test_the_list_is_counted(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    source = f"qa-{uuid.uuid4().hex[:8]}"
    before = client.get(f"{LIST}/statistics", headers=admin).json()["data"]
    add(client, admin, source=source)
    sign_up(client, source=source)

    response = client.get(f"{LIST}/statistics", params={"lang": "bn"}, headers=admin)

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাবস্ক্রিপশনের হিসাব আনা হয়েছে।"
    after = response.json()["data"]
    assert after["total"] == before["total"] + 2
    assert after["mailable"] == before["mailable"] + 1
    assert after["pending"] == before["pending"] + 1
    assert after["by_source"][source] == 2


def test_a_subscription_is_found_by_id_and_by_address(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    listed = add(client, admin)

    by_id = client.get(f"{LIST}/{listed['id']}", params={"lang": "bn"}, headers=admin)
    found = client.get(
        f"{LIST}/by-email/{listed['email'].upper()}",
        params={"lang": "bn"},
        headers=admin,
    )
    missing = client.get(
        f"{LIST}/by-email/{unique_email('missing')}",
        params={"lang": "bn"},
        headers=admin,
    )

    assert by_id.status_code == 200, by_id.text
    assert by_id.json()["message"] == "সাবস্ক্রিপশনটি আনা হয়েছে।"
    assert found.json()["data"]["id"] == listed["id"]
    assert missing.status_code == 404
    assert missing.json()["message"] == "সাবস্ক্রিপশন পাওয়া যায়নি।"
    assert client.get(f"{LIST}/not-an-id", headers=admin).status_code == 422
    customer = client.get(f"{LIST}/{listed['id']}", headers=auth_headers(CUSTOMER))
    assert customer.status_code == 403


def test_a_subscription_is_corrected(client: TestClient, auth_headers: Headers) -> None:
    admin = auth_headers(ADMIN)
    listed = add(client, admin, name="Jane", source="footer")
    other = add(client, admin)
    url = f"{LIST}/{listed['id']}"
    new_email = unique_email("Moved")

    response = client.patch(
        url,
        json={"email": new_email, "name": None, "language": "bn"},
        params={"lang": "bn"},
        headers=admin,
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "সাবস্ক্রিপশনটি হালনাগাদ হয়েছে।"
    data = response.json()["data"]
    assert (data["email"], data["name"], data["source"], data["language"]) == (
        new_email.lower(),
        None,
        "footer",
        "bn",
    )
    unchanged = client.patch(url, json={"source": "footer"}, headers=admin)
    assert unchanged.json()["data"]["updated_at"] == data["updated_at"]
    taken = client.patch(url, json={"email": other["email"]}, headers=admin)
    assert taken.status_code == 409
    assert client.patch(url, json={"email": "nope"}, headers=admin).status_code == 422
    support_reads_only = client.patch(url, json={}, headers=auth_headers(SUPPORT))
    assert support_reads_only.status_code == 403


def test_staff_move_an_address_by_hand(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    pending = by_email(client, admin, sign_up(client))
    url = f"{LIST}/{pending['id']}"

    confirmed = client.post(f"{url}/subscribe", params={"lang": "bn"}, headers=admin)
    twice = client.post(f"{url}/subscribe", params={"lang": "bn"}, headers=admin)
    left = client.post(
        f"{url}/unsubscribe",
        json={"reason": "Asked by phone"},
        params={"lang": "bn"},
        headers=admin,
    )
    bounced = client.post(f"{url}/bounced", params={"lang": "bn"}, headers=admin)

    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["message"] == "সাবস্ক্রিপশনটি নিশ্চিত করা হয়েছে।"
    assert confirmed.json()["data"]["status"] == "subscribed"
    assert twice.status_code == 409
    assert twice.json()["message"] == (
        f"'{pending['email']}' ইতিমধ্যে সাবস্ক্রাইব করা আছে।"
    )
    assert left.status_code == 200, left.text
    assert left.json()["message"] == "ঠিকানাটি আনসাবস্ক্রাইব করা হয়েছে।"
    assert left.json()["data"]["unsubscribe_reason"] == "Asked by phone"
    assert bounced.status_code == 200, bounced.text
    assert bounced.json()["message"] == "ঠিকানাটি বাউন্স করছে বলে চিহ্নিত করা হয়েছে।"
    assert bounced.json()["data"]["is_mailable"] is False
    too_long = client.post(
        f"{url}/unsubscribe", json={"reason": "x" * 300}, headers=admin
    )
    assert too_long.status_code == 422
    for move in ("subscribe", "unsubscribe", "bounced"):
        refused = client.post(f"{url}/{move}", json={}, headers=auth_headers(SUPPORT))
        assert refused.status_code == 403, move


def test_a_subscription_is_deleted_and_restored(
    client: TestClient, auth_headers: Headers
) -> None:
    admin = auth_headers(ADMIN)
    listed = add(client, admin)
    url = f"{LIST}/{listed['id']}"
    assert client.delete(url, headers=auth_headers(SUPPORT)).status_code == 403

    deleted = client.delete(url, params={"lang": "bn"}, headers=admin)

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "সাবস্ক্রিপশনটি মুছে ফেলা হয়েছে।"
    assert client.get(url, headers=admin).status_code == 404
    trashed = by_email(client, admin, listed["email"], include_deleted=True)
    assert trashed["deleted_at"] is not None
    again = client.post(
        LIST, json={"email": listed["email"]}, params={"lang": "bn"}, headers=admin
    )
    assert again.status_code == 409
    assert again.json()["message"] == (
        f"'{listed['email']}' ঠিকানাটি একটি মুছে ফেলা সাবস্ক্রিপশনের। নতুন করে না "
        "যোগ করে সেটি পুনরুদ্ধার করুন।"
    )

    restored = client.post(f"{url}/restore", params={"lang": "bn"}, headers=admin)

    assert restored.status_code == 200, restored.text
    assert restored.json()["message"] == "সাবস্ক্রিপশনটি পুনরুদ্ধার করা হয়েছে।"
    assert restored.json()["data"]["deleted_at"] is None
    assert client.get(url, headers=admin).status_code == 200
    unknown = client.post(f"{LIST}/{uuid.uuid4()}/restore", headers=admin)
    assert unknown.status_code == 404
    assert client.post(f"{LIST}/not-an-id/restore", headers=admin).status_code == 422


def test_the_newsletter_is_logged(
    client: TestClient, auth_headers: Headers, outbox: Outbox
) -> None:
    admin = auth_headers(ADMIN)
    email = sign_up(client)
    client.post(f"{NEWSLETTER}/confirm", json={"token": outbox.token_for(email)})
    subscription = by_email(client, admin, email)

    response = client.get(
        f"{API}/activity-logs",
        params={
            "module": "subscriptions",
            "entity_id": subscription["id"],
            "lang": "bn",
        },
        headers=admin,
    )

    assert response.status_code == 200, response.text
    descriptions = [entry["description"] for entry in response.json()["data"]["items"]]
    assert f"{email} নিউজলেটারে যোগ দিতে চেয়েছেন।" in descriptions
    assert f"{email} সাবস্ক্রিপশন নিশ্চিত করেছেন।" in descriptions
