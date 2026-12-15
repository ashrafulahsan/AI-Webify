"""Sign-in, sessions, registration and password recovery, over HTTP."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import pytest
from fastapi.testclient import TestClient

from app.modules.auth.services import password_reset
from app.modules.users.models.user import User
from tests.conftest import (
    ADMIN,
    API,
    CUSTOMER,
    PASSWORD,
    SUSPENDED,
    bearer,
    unique_email,
)

NEW_PASSWORD = "Fresh#Password2026"


def login(client: TestClient, identifier: str, password: str = PASSWORD, **extra):
    return client.post(
        f"{API}/auth/login",
        json={"identifier": identifier, "password": password, **extra},
    )


def register(client: TestClient, email: str, password: str = PASSWORD):
    return client.post(
        f"{API}/auth/register",
        json={"full_name": "Test Customer", "identifier": email, "password": password},
    )


# -- Signing in ---------------------------------------------------------


def test_sign_in_returns_tokens_the_account_and_its_permissions(
    client: TestClient,
) -> None:
    response = login(client, ADMIN)

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "Signed in."
    assert body["data"]["user"]["email"] == ADMIN
    assert body["data"]["roles"] == ["admin"]
    assert "user.view" in body["data"]["permissions"]
    assert body["data"]["tokens"]["token_type"] == "Bearer"


def test_a_phone_number_signs_in_in_any_format(client: TestClient) -> None:
    profile = client.get(
        f"{API}/auth/me",
        headers=bearer(
            login(client, CUSTOMER).json()["data"]["tokens"]["access_token"]
        ),
    ).json()["data"]
    local = "0" + profile["phone"].removeprefix("+880")

    assert login(client, local).status_code == 200


@pytest.mark.parametrize("identifier", [ADMIN, "nobody@tests.webify.example.com"])
def test_a_failed_sign_in_never_says_which_part_was_wrong(
    client: TestClient, identifier: str
) -> None:
    english = login(client, identifier, "wrong-password")
    bengali = client.post(
        f"{API}/auth/login?lang=bn",
        json={"identifier": identifier, "password": "wrong-password"},
    )

    assert english.status_code == bengali.status_code == 401
    assert english.json()["message"] == (
        "Those sign-in details are incorrect. Please check them and try again."
    )
    assert (
        bengali.json()["message"]
        == "সাইন-ইনের তথ্য সঠিক নয়। যাচাই করে আবার চেষ্টা করুন।"
    )


def test_a_suspended_account_is_refused_with_its_status(client: TestClient) -> None:
    response = login(client, SUSPENDED)

    assert response.status_code == 403
    assert (
        response.json()["message"] == "This account cannot sign in (status: Suspended)."
    )


def test_a_customer_cannot_use_the_admin_sign_in(client: TestClient) -> None:
    response = login(client, CUSTOMER, portal="admin")

    assert response.status_code == 403
    assert "Customer accounts sign in to the Webify app" in response.json()["message"]


def test_staff_cannot_use_the_customer_sign_in(client: TestClient) -> None:
    response = login(client, ADMIN, portal="app")

    assert response.status_code == 403
    assert "Staff accounts sign in to the admin panel" in response.json()["message"]


def test_the_profile_needs_a_token(client: TestClient) -> None:
    response = client.get(f"{API}/auth/me")

    assert response.status_code == 401
    assert response.json()["message"] == "Sign in to use this endpoint."


def test_a_forged_token_is_refused(client: TestClient) -> None:
    response = client.get(f"{API}/auth/me", headers=bearer("not.a.token"))

    assert response.status_code == 401
    assert response.json()["message"] == "This token is not valid."


# -- Registration -------------------------------------------------------


def test_registration_creates_a_signed_in_customer(client: TestClient) -> None:
    email = unique_email("signup")
    response = register(client, email)

    assert response.status_code == 201
    body = response.json()
    assert body["message"] == "Account created."
    assert body["data"]["roles"] == ["customer"]
    assert body["data"]["user"]["status"] == "pending"
    assert login(client, email, portal="app").status_code == 200


def test_registration_refuses_a_taken_email(client: TestClient) -> None:
    response = register(client, ADMIN)

    assert response.status_code == 409
    assert response.json()["message"].startswith(
        "An account with this email address already exists."
    )


# -- Sessions -----------------------------------------------------------


@pytest.fixture
def customer_session(client: TestClient) -> dict:
    """A fresh customer account, signed in."""
    email = unique_email("session")
    return register(client, email).json()["data"]["tokens"] | {"email": email}


def test_a_refresh_token_works_exactly_once(
    client: TestClient, customer_session: dict
) -> None:
    first = client.post(
        f"{API}/auth/refresh", json={"refresh_token": customer_session["refresh_token"]}
    )
    assert first.status_code == 200
    assert first.json()["message"] == "Session renewed."
    renewed = first.json()["data"]

    replayed = client.post(
        f"{API}/auth/refresh", json={"refresh_token": customer_session["refresh_token"]}
    )

    assert replayed.status_code == 401
    assert replayed.json()["message"] == (
        "This session was ended for security reasons. Please sign in again."
    )
    # Reuse means theft: the renewed session is ended with it.
    assert (
        client.post(
            f"{API}/auth/refresh", json={"refresh_token": renewed["refresh_token"]}
        ).status_code
        == 401
    )


def test_signing_out_retires_the_refresh_token(
    client: TestClient, customer_session: dict
) -> None:
    response = client.post(
        f"{API}/auth/logout",
        json={"refresh_token": customer_session["refresh_token"]},
        headers=bearer(customer_session["access_token"]),
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Signed out."

    again = client.post(
        f"{API}/auth/refresh", json={"refresh_token": customer_session["refresh_token"]}
    )
    assert again.status_code == 401


def test_sessions_and_devices_are_listed_in_the_request_language(
    client: TestClient, customer_session: dict
) -> None:
    headers = bearer(customer_session["access_token"]) | {"Accept-Language": "bn"}

    sessions = client.get(f"{API}/auth/sessions", headers=headers)
    devices = client.get(f"{API}/auth/devices", headers=headers)

    assert sessions.status_code == devices.status_code == 200
    assert sessions.json()["message"] == "সেশনের তালিকা আনা হয়েছে।"
    (device,) = devices.json()["data"]["devices"]
    assert device["kind_label"] == "ডেস্কটপ"


# -- Passwords ----------------------------------------------------------


def test_changing_the_password_checks_the_current_one(
    client: TestClient, customer_session: dict
) -> None:
    headers = bearer(customer_session["access_token"])

    wrong = client.post(
        f"{API}/auth/change-password",
        json={"current_password": "not-it", "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert wrong.status_code == 403
    assert wrong.json()["message"] == "The current password is incorrect."

    right = client.post(
        f"{API}/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert right.status_code == 200
    assert login(client, customer_session["email"], NEW_PASSWORD).status_code == 200
    assert login(client, customer_session["email"]).status_code == 401


@dataclass
class CapturingSender:
    """Keeps what the reset service would have emailed."""

    sent: list[dict] = field(default_factory=list)

    async def send(
        self, user: User, link: str, *, via: str, otp: str | None = None
    ) -> None:
        self.sent.append({"email": user.email, "link": link, "via": via, "otp": otp})


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[CapturingSender]:
    sender = CapturingSender()
    monkeypatch.setattr(password_reset, "default_sender", sender)
    yield sender


def test_the_reset_request_answers_the_same_for_unknown_accounts(
    client: TestClient, customer_session: dict, outbox: CapturingSender
) -> None:
    # A fresh account: requests are throttled per account, silently.
    email = customer_session["email"]
    known = client.post(f"{API}/auth/forgot-password", json={"identifier": email})
    unknown = client.post(
        f"{API}/auth/forgot-password",
        json={"identifier": "nobody@tests.webify.example.com"},
    )

    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"]
    assert [message["email"] for message in outbox.sent] == [email]


def test_a_password_can_be_reset_with_the_emailed_code(
    client: TestClient, customer_session: dict, outbox: CapturingSender
) -> None:
    email = customer_session["email"]
    client.post(f"{API}/auth/forgot-password", json={"identifier": email})
    (message,) = outbox.sent

    wrong = client.post(
        f"{API}/auth/forgot-password/verify-otp?lang=bn",
        json={
            "identifier": email,
            "otp": "000000" if message["otp"] != "000000" else "111111",
        },
    )
    assert wrong.status_code == 400
    assert wrong.json()["message"] == (
        "কোডটি সঠিক নয় অথবা মেয়াদ শেষ হয়ে গেছে। নতুন কোডের অনুরোধ করুন।"
    )

    verified = client.post(
        f"{API}/auth/forgot-password/verify-otp",
        json={"identifier": email, "otp": message["otp"]},
    )
    assert verified.status_code == 200
    token = verified.json()["data"]["reset_token"]

    reset = client.post(
        f"{API}/auth/reset-password",
        json={"token": token, "new_password": NEW_PASSWORD},
    )
    assert reset.status_code == 200
    assert reset.json()["message"] == "Password updated. You can now sign in with it."
    assert login(client, email, NEW_PASSWORD).status_code == 200

    # The token is spent, and the reset signed every old session out.
    assert (
        client.post(
            f"{API}/auth/reset-password",
            json={"token": token, "new_password": NEW_PASSWORD},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"{API}/auth/refresh",
            json={"refresh_token": customer_session["refresh_token"]},
        ).status_code
        == 401
    )


def test_profile_changes_are_saved(
    client: TestClient, auth_headers: Callable[[str], dict[str, str]]
) -> None:
    email = unique_email("profile")
    tokens = register(client, email).json()["data"]["tokens"]
    headers = bearer(tokens["access_token"])

    response = client.patch(
        f"{API}/auth/me",
        json={"last_name": "Renamed", "language": "bn"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["last_name"] == "Renamed"
    assert response.json()["data"]["language"] == "bn"
