"""The newsletter's shapes: what a form may send, what is shown back, the
unsubscribe token, the row's derived state, and the logging sender."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import Environment
from app.core.config import settings as config
from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.subscriptions.constants import SubscriptionStatus, status_label
from app.modules.subscriptions.delivery import LoggingConfirmationLinkSender
from app.modules.subscriptions.models.subscription import Subscription
from app.modules.subscriptions.schemas.subscription import (
    AdminUnsubscribe,
    ConfirmRequest,
    NewsletterSubscription,
    SubscribeRequest,
    SubscriptionStatistics,
    SubscriptionSummary,
    UnsubscribeRequest,
)
from app.modules.subscriptions.tokens import (
    build_unsubscribe_token,
    parse_unsubscribe_token,
)


def _error_types(error: ValidationError) -> dict[str, str]:
    return {str(e["loc"][-1]): e["type"] for e in error.errors()}


def make_row(**values) -> Subscription:
    moment = datetime.now(UTC)
    return Subscription(
        id=uuid.uuid4(),
        email="reader@example.com",
        name="Reader",
        status=values.pop("status", SubscriptionStatus.SUBSCRIBED.value),
        source="footer",
        language="en",
        created_at=moment,
        updated_at=moment,
        deleted_at=values.pop("deleted_at", None),
        **values,
    )


# -- Requests -------------------------------------------------------------------


def test_a_signup_is_cleaned() -> None:
    payload = SubscribeRequest(
        email=" Reader@Example.COM ", name="  Jane ", source="   ", language="bn"
    )

    assert payload.email == "reader@example.com"
    assert (payload.name, payload.source) == ("Jane", None)
    assert payload.language is Language.BN


def test_a_signup_needs_a_real_address() -> None:
    with pytest.raises(ValidationError) as caught:
        SubscribeRequest(email="not-an-address", language="fr")

    assert _error_types(caught.value) == {"email": "email_invalid", "language": "enum"}


def test_a_token_is_trimmed_and_required() -> None:
    assert ConfirmRequest(token="  abc  ").token == "abc"
    with pytest.raises(ValidationError) as caught:
        UnsubscribeRequest(token="", reason="x" * 300)

    assert _error_types(caught.value) == {
        "token": "string_too_short",
        "reason": "string_too_long",
    }


def test_a_blank_reason_is_none() -> None:
    assert UnsubscribeRequest(token="t", reason="   ").reason is None
    assert AdminUnsubscribe(reason=" Asked by phone ").reason == "Asked by phone"


# -- Responses ------------------------------------------------------------------


def test_a_row_reads_its_status_in_the_request_language() -> None:
    row = make_row(status=SubscriptionStatus.PENDING.value)

    token = set_current_language(Language.BN)
    try:
        summary = SubscriptionSummary.model_validate(row)
    finally:
        reset_language(token)

    assert summary.status_label == "নিশ্চিতকরণের অপেক্ষায়"
    assert SubscriptionSummary.model_validate(row).status_label == (
        "Awaiting confirmation"
    )


def test_the_website_sees_only_the_address_and_its_standing() -> None:
    shown = NewsletterSubscription.model_validate(make_row()).model_dump()

    assert set(shown) == {
        "email",
        "status",
        "status_label",
        "confirmed_at",
        "unsubscribed_at",
    }
    assert shown["status_label"] == "Subscribed"


def test_an_unknown_status_still_reads_as_words() -> None:
    assert status_label("on_hold").render() == "On hold"


def test_the_statistics_fill_every_status() -> None:
    statistics = SubscriptionStatistics.from_counts({"subscribed": 3}, {})

    assert statistics.model_dump() == {
        "total": 3,
        "mailable": 3,
        "pending": 0,
        "subscribed": 3,
        "unsubscribed": 0,
        "bounced": 0,
        "by_source": {},
    }


# -- The unsubscribe token -------------------------------------------------------


def test_a_token_names_its_subscription() -> None:
    subscription_id = uuid.uuid4()
    token = build_unsubscribe_token(subscription_id)

    assert parse_unsubscribe_token(token) == subscription_id
    assert parse_unsubscribe_token(f"  {token}  ") == subscription_id
    # Derived, not random: the sender can compute it again at any time.
    assert build_unsubscribe_token(subscription_id) == token


def test_a_token_cannot_be_moved_to_another_subscription() -> None:
    _, _, signature = build_unsubscribe_token(uuid.uuid4()).partition(".")

    assert parse_unsubscribe_token(f"{uuid.uuid4()}.{signature}") is None


@pytest.mark.parametrize(
    "token", ["", "abc", "abc.def", f"{uuid.uuid4()}", f"{uuid.uuid4()}.", "."]
)
def test_a_malformed_token_is_none(token: str) -> None:
    assert parse_unsubscribe_token(token) is None


# -- The row's state -------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "deleted", "mailable"),
    [
        (SubscriptionStatus.SUBSCRIBED, False, True),
        (SubscriptionStatus.SUBSCRIBED, True, False),
        (SubscriptionStatus.PENDING, False, False),
        (SubscriptionStatus.UNSUBSCRIBED, False, False),
        (SubscriptionStatus.BOUNCED, False, False),
    ],
)
def test_only_a_live_confirmed_address_is_mailable(
    status: SubscriptionStatus, deleted: bool, mailable: bool
) -> None:
    row = make_row(
        status=status.value, deleted_at=datetime.now(UTC) if deleted else None
    )

    assert row.is_mailable is mailable
    assert row.is_confirmed is (status == SubscriptionStatus.SUBSCRIBED)


def test_a_confirmation_link_expires() -> None:
    now = datetime.now(UTC)

    assert make_row(
        confirmation_expires_at=now - timedelta(seconds=1)
    ).confirmation_expired
    assert not make_row(
        confirmation_expires_at=now + timedelta(days=1)
    ).confirmation_expired
    assert not make_row(confirmation_expires_at=None).confirmation_expired
    assert "subscribed" in repr(make_row())


# -- Delivery ---------------------------------------------------------------------


async def test_the_link_is_logged_whole_only_outside_production(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sender = LoggingConfirmationLinkSender()
    link = "https://site.example/newsletter/confirm?token=secret-token"

    with caplog.at_level(logging.INFO, logger="app.modules.subscriptions.delivery"):
        await sender.send("reader@example.com", link, language="bn")
        monkeypatch.setattr(config, "environment", Environment.PRODUCTION)
        await sender.send("reader@example.com", link, language="bn")

    development, production = caplog.messages
    assert link in development and "reader@example.com" in development
    # Production logs are widely read; the link is a credential.
    assert "secret-token" not in production
    assert "reader@example.com" not in production
