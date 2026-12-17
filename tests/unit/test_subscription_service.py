"""The newsletter's rules, with the repository, settings and sender faked.

A signup is pending until its link is followed, and the reply never says
which addresses are known: a subscribed address is sent nothing, a repeat
within a minute is sent nothing, and every signup counts towards the rate
limit alike. The administration writes nothing that changes nothing, and
each move between states is its own logged step.
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings as config
from app.core.constants import Language
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
    TooManyRequestsException,
)
from app.core.i18n import reset_language, set_current_language
from app.core.security import token_fingerprint
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.subscriptions.constants import (
    DEFAULT_RATE_LIMIT_MAX,
    SUBSCRIPTION_CONFIRMATION_TTL,
    NewsletterSettingKey,
    SubscriptionStatus,
)
from app.modules.subscriptions.models.subscription import Subscription
from app.modules.subscriptions.schemas.subscription import (
    SubscribeRequest,
    SubscriptionCreate,
    SubscriptionUpdate,
)
from app.modules.subscriptions.services.subscription import (
    SIGNUP_ACTIVITY_KEYS,
    SubscriptionService,
)
from app.modules.subscriptions.tokens import (
    build_unsubscribe_token,
    parse_unsubscribe_token,
)
from app.shared.repositories.filters import Filter
from app.shared.services.activity_log_service import REDACTED
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message

STAFF = make_user(make_role("admin", grants=["subscription.update"]))
SITE = "https://site.example"
VISITOR_IP = "203.0.113.7"


def make_subscription(**values) -> Subscription:
    return Subscription(
        id=values.pop("id", uuid.uuid4()),
        email=values.pop("email", "reader@example.com"),
        name=values.pop("name", "Reader"),
        status=values.pop("status", SubscriptionStatus.PENDING.value),
        source=values.pop("source", "website"),
        language=values.pop("language", "en"),
        deleted_at=values.pop("deleted_at", None),
        **values,
    )


def signup(**values) -> SubscribeRequest:
    return SubscribeRequest.model_validate({"email": "reader@example.com", **values})


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


def ago(**delta) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


class CapturingSender:
    """Keeps the links instead of sending them: the only place the raw
    confirmation token exists, as it would be in a real mailer."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    async def send(self, email: str, link: str, *, language: str) -> None:
        self.sent.append((email, link, language))

    @property
    def last_token(self) -> str:
        return self.sent[-1][1].rsplit("token=", 1)[1]


@pytest.fixture
def stored() -> dict[str, object]:
    """The settings the service reads, by key; a missing one uses its
    default."""
    return {}


@pytest.fixture
def sender() -> CapturingSender:
    return CapturingSender()


@pytest.fixture(autouse=True)
def frontend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "frontend_url", SITE)


@pytest.fixture
def service(stored, sender) -> SubscriptionService:
    service = SubscriptionService(AsyncMock(), sender=sender)
    service.repository = AsyncMock()
    service.activity = AsyncMock()
    service.settings = MagicMock()
    service.settings.integer = AsyncMock(
        side_effect=lambda key, default: stored.get(key, default)
    )
    service.settings.text = AsyncMock(
        side_effect=lambda key, default: stored.get(key, default)
    )
    service.repository.add_pending.side_effect = lambda **values: make_subscription(
        **values
    )
    service.repository.create.side_effect = lambda **values: make_subscription(**values)
    service.repository.update.side_effect = _apply
    service.repository.soft_delete.side_effect = lambda row: _apply(
        row, deleted_at=datetime.now(UTC)
    )
    service.repository.restore.side_effect = lambda row: _apply(row, deleted_at=None)
    service.repository.get_by_email.return_value = None
    service.repository.email_holder.return_value = None
    service.repository.count_signups_from_address_since.return_value = 0
    return service


def logged(service) -> list[str]:
    """The description keys the service logged, in order."""
    return [
        call.kwargs["description"].key
        for call in service.activity.record.call_args_list
    ]


# -- Signing up -----------------------------------------------------------------


async def test_a_new_address_is_pending_and_sent_a_link(service, sender) -> None:
    before = datetime.now(UTC)

    result = await service.subscribe(
        signup(name="Reader", source="footer"), ip_address=VISITOR_IP
    )

    assert result is None
    values = service.repository.add_pending.call_args.kwargs
    assert values["status"] == SubscriptionStatus.PENDING
    assert (values["name"], values["source"]) == ("Reader", "footer")
    assert values["signup_ip"] == VISITOR_IP
    assert values["language"] == "en"
    assert values["confirmation_expires_at"] >= before + SUBSCRIPTION_CONFIRMATION_TTL
    # Only the digest is stored; the link carries the token itself.
    email, link, language = sender.sent[0]
    assert (email, language) == ("reader@example.com", "en")
    assert link.startswith(f"{SITE}/newsletter/confirm?token=")
    assert values["confirmation_token_hash"] == token_fingerprint(sender.last_token)
    assert logged(service) == ["activity.subscriptions.requested"]
    assert service.activity.record.call_args.args[0] == ActivityAction.SUBSCRIBE
    service.session.commit.assert_awaited_once()


async def test_a_signup_without_a_source_is_from_the_website(service) -> None:
    await service.subscribe(signup())

    assert service.repository.add_pending.call_args.kwargs["source"] == "website"


async def test_the_signup_language_is_the_requests_unless_given(
    service, sender
) -> None:
    token = set_current_language(Language.BN)
    try:
        await service.subscribe(signup())
        await service.subscribe(signup(email="other@example.com", language="en"))
    finally:
        reset_language(token)

    assert [language for *_, language in sender.sent] == ["bn", "en"]


async def test_an_address_on_the_list_is_sent_nothing(service, sender) -> None:
    on_list = make_subscription(status=SubscriptionStatus.SUBSCRIBED.value)
    service.repository.get_by_email.return_value = on_list

    await service.subscribe(signup(), ip_address=VISITOR_IP)

    assert sender.sent == []
    service.repository.update.assert_not_awaited()
    assert on_list.status == SubscriptionStatus.SUBSCRIBED
    # Still logged, so staff see it and the rate limit counts it.
    assert logged(service) == ["activity.subscriptions.request_ignored_subscribed"]
    service.session.commit.assert_awaited_once()


async def test_a_repeat_within_the_cooldown_is_sent_nothing(service, sender) -> None:
    service.repository.get_by_email.return_value = make_subscription(
        confirmation_sent_at=ago(seconds=20)
    )

    await service.subscribe(signup())

    assert sender.sent == []
    service.repository.update.assert_not_awaited()
    assert logged(service) == ["activity.subscriptions.request_ignored_recent"]


async def test_a_pending_address_asking_later_gets_a_new_link(service, sender) -> None:
    pending = make_subscription(
        confirmation_sent_at=ago(minutes=2), confirmation_token_hash="old"
    )
    service.repository.get_by_email.return_value = pending

    await service.subscribe(signup(name="New name"), ip_address=VISITOR_IP)

    assert pending.confirmation_token_hash == token_fingerprint(sender.last_token)
    assert pending.name == "New name"
    assert pending.signup_ip == VISITOR_IP
    assert logged(service) == ["activity.subscriptions.requested_again"]


@pytest.mark.parametrize(
    "status", [SubscriptionStatus.UNSUBSCRIBED, SubscriptionStatus.BOUNCED]
)
async def test_an_address_that_left_must_confirm_again(service, sender, status) -> None:
    left = make_subscription(
        status=status.value,
        unsubscribed_at=ago(days=3),
        unsubscribe_reason="Too many",
        confirmation_sent_at=ago(days=30),
    )
    service.repository.get_by_email.return_value = left

    await service.subscribe(signup())

    assert left.status == SubscriptionStatus.PENDING
    assert (left.unsubscribed_at, left.unsubscribe_reason) == (None, None)
    assert len(sender.sent) == 1
    update = service.activity.record.call_args.kwargs
    assert update["old_values"] == {"status": status.value}


async def test_a_deleted_row_is_revived_whatever_its_last_link(service, sender) -> None:
    """The address is unique across deleted rows, so the row comes back."""
    deleted = make_subscription(
        status=SubscriptionStatus.SUBSCRIBED.value,
        deleted_at=ago(hours=1),
        confirmation_sent_at=ago(seconds=10),
    )
    service.repository.get_by_email.return_value = deleted

    await service.subscribe(signup())

    assert service.repository.get_by_email.call_args.kwargs["include_deleted"]
    assert deleted.deleted_at is None
    assert deleted.status == SubscriptionStatus.PENDING
    assert len(sender.sent) == 1


async def test_a_signup_beaten_by_a_simultaneous_one_is_a_repeat(
    service, sender
) -> None:
    service.repository.add_pending.side_effect = None
    service.repository.add_pending.return_value = None

    await service.subscribe(signup())

    assert sender.sent == []
    assert logged(service) == ["activity.subscriptions.request_ignored_recent"]
    assert service.activity.record.call_args.kwargs["entity_type"] == "Subscription"
    service.session.commit.assert_awaited_once()


async def test_every_kind_of_signup_is_counted_by_the_rate_limit(service) -> None:
    """A subscribed address costs a caller as much as a new one, so the limit
    cannot be used to tell them apart."""
    cases = [
        None,
        make_subscription(status=SubscriptionStatus.SUBSCRIBED.value),
        make_subscription(confirmation_sent_at=ago(seconds=5)),
        make_subscription(confirmation_sent_at=ago(days=1)),
    ]
    for existing in cases:
        service.repository.get_by_email.return_value = existing
        await service.subscribe(signup())

    assert set(logged(service)) == set(SIGNUP_ACTIVITY_KEYS)


# -- The rate limit ---------------------------------------------------------------


async def test_a_signup_is_refused_at_the_limit(service) -> None:
    service.repository.count_signups_from_address_since.return_value = (
        DEFAULT_RATE_LIMIT_MAX
    )

    with raises_message(TooManyRequestsException, "subscriptions.rate_limited"):
        await service.subscribe(signup(), ip_address=VISITOR_IP)

    service.repository.get_by_email.assert_not_awaited()
    service.activity.record.assert_not_awaited()


async def test_the_limit_reads_the_settings_and_the_signup_entries(
    service, stored
) -> None:
    stored[NewsletterSettingKey.RATE_LIMIT_MAX] = 2
    stored[NewsletterSettingKey.RATE_LIMIT_WINDOW_MINUTES] = 60
    service.repository.count_signups_from_address_since.return_value = 1
    before = datetime.now(UTC)

    await service.subscribe(signup(), ip_address=VISITOR_IP)

    address, since, keys = (
        service.repository.count_signups_from_address_since.call_args.args
    )
    assert address == VISITOR_IP
    assert 59 * 60 <= (before - since).total_seconds() <= 61 * 60
    assert keys == SIGNUP_ACTIVITY_KEYS


async def test_a_window_under_a_minute_counts_one_minute(service, stored) -> None:
    stored[NewsletterSettingKey.RATE_LIMIT_WINDOW_MINUTES] = 0
    before = datetime.now(UTC)

    await service.subscribe(signup(), ip_address=VISITOR_IP)

    _, since, _ = service.repository.count_signups_from_address_since.call_args.args
    assert 50 <= (before - since).total_seconds() <= 70


async def test_a_limit_of_zero_turns_it_off(service, stored) -> None:
    stored[NewsletterSettingKey.RATE_LIMIT_MAX] = 0

    await service.subscribe(signup(), ip_address=VISITOR_IP)

    service.repository.count_signups_from_address_since.assert_not_awaited()
    service.repository.add_pending.assert_awaited_once()


async def test_a_signup_without_an_address_is_not_counted(service) -> None:
    await service.subscribe(signup(), ip_address=None)

    service.repository.count_signups_from_address_since.assert_not_awaited()


# -- Links ------------------------------------------------------------------------


async def test_without_a_frontend_the_link_is_the_bare_token(
    service, sender, monkeypatch
) -> None:
    monkeypatch.setattr(config, "frontend_url", None)

    await service.subscribe(signup())

    assert sender.sent[0][1].startswith("(no FRONTEND_URL configured) token=")


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        ("join/confirm", f"{SITE}/join/confirm?token="),
        ("/join/confirm", f"{SITE}/join/confirm?token="),
        (
            "https://other.example/ok?from=mail",
            "https://other.example/ok?from=mail&token=",
        ),
    ],
)
async def test_the_confirmation_page_is_a_setting(
    service, sender, stored, page, expected
) -> None:
    stored[NewsletterSettingKey.CONFIRM_PATH] = page

    await service.subscribe(signup())

    assert sender.sent[0][1].startswith(expected)


async def test_the_unsubscribe_link_carries_a_token_for_the_row(
    service, stored
) -> None:
    subscription = make_subscription()
    stored[NewsletterSettingKey.UNSUBSCRIBE_PATH] = "/leave"

    link = await service.unsubscribe_link(subscription)

    assert link.startswith(f"{SITE}/leave?token=")
    assert parse_unsubscribe_token(link.rsplit("token=", 1)[1]) == subscription.id


# -- Confirming -------------------------------------------------------------------


async def test_a_link_puts_the_address_on_the_list(service) -> None:
    pending = make_subscription(
        confirmation_token_hash=token_fingerprint("abc"),
        confirmation_expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    service.repository.get_by_confirmation_token.return_value = pending

    confirmed = await service.confirm("abc")

    service.repository.get_by_confirmation_token.assert_awaited_once_with(
        token_fingerprint("abc")
    )
    assert confirmed.status == SubscriptionStatus.SUBSCRIBED
    assert confirmed.is_mailable
    assert confirmed.confirmed_at is not None
    # Spent: the same link cannot work twice.
    assert confirmed.confirmation_token_hash is None
    assert confirmed.confirmation_expires_at is None
    assert service.activity.record.call_args.args[0] == ActivityAction.VERIFY
    assert logged(service) == ["activity.subscriptions.confirmed"]


async def test_an_unknown_or_spent_link_is_not_found(service) -> None:
    service.repository.get_by_confirmation_token.return_value = None

    with raises_message(NotFoundException, "subscriptions.confirmation_link_invalid"):
        await service.confirm("abc")


async def test_an_expired_link_is_refused(service) -> None:
    service.repository.get_by_confirmation_token.return_value = make_subscription(
        confirmation_expires_at=ago(seconds=1)
    )

    with raises_message(BadRequestException, "subscriptions.confirmation_link_expired"):
        await service.confirm("abc")

    service.repository.update.assert_not_awaited()


# -- Unsubscribing by link ---------------------------------------------------------


async def test_a_link_takes_the_address_off_the_list(service) -> None:
    subscription = make_subscription(
        status=SubscriptionStatus.SUBSCRIBED.value, confirmation_token_hash="x"
    )
    service.repository.get.return_value = subscription

    left = await service.unsubscribe(
        build_unsubscribe_token(subscription.id), reason="Too many"
    )

    assert service.repository.get.call_args.args == (subscription.id,)
    assert service.repository.get.call_args.kwargs == {"include_deleted": True}
    assert left.status == SubscriptionStatus.UNSUBSCRIBED
    assert (left.unsubscribe_reason, left.confirmation_token_hash) == ("Too many", None)
    assert left.unsubscribed_at is not None
    assert not left.is_mailable
    assert service.activity.record.call_args.args[0] == ActivityAction.UNSUBSCRIBE
    assert logged(service) == ["activity.subscriptions.unsubscribed"]


async def test_unsubscribing_twice_changes_nothing(service) -> None:
    gone = make_subscription(status=SubscriptionStatus.UNSUBSCRIBED.value)
    service.repository.get.return_value = gone

    assert await service.unsubscribe(build_unsubscribe_token(gone.id)) is gone

    service.repository.update.assert_not_awaited()
    service.session.commit.assert_not_awaited()


@pytest.mark.parametrize(
    "token",
    [
        "not-a-token",
        f"{uuid.uuid4()}.{'0' * 64}",
        f"not-a-uuid.{'0' * 64}",
        f"{uuid.uuid4()}.",
    ],
)
async def test_a_forged_link_is_not_found(service, token) -> None:
    with raises_message(NotFoundException, "subscriptions.unsubscribe_link_invalid"):
        await service.unsubscribe(token)

    service.repository.get.assert_not_awaited()


async def test_a_link_to_a_vanished_row_is_not_found(service) -> None:
    service.repository.get.return_value = None

    with raises_message(NotFoundException, "subscriptions.unsubscribe_link_invalid"):
        await service.unsubscribe(build_unsubscribe_token(uuid.uuid4()))


# -- Reading the list -------------------------------------------------------------


async def test_the_list_filters_in_sql(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_subscriptions(
        MagicMock(),
        status=SubscriptionStatus.PENDING,
        source="footer",
        language="bn",
        mailable_only=True,
    )

    filters = service.repository.paginate.call_args.kwargs["filters"]
    assert Filter.eq("status", "pending") in filters
    assert Filter.eq("source", "footer") in filters
    assert Filter.eq("language", "bn") in filters
    assert Filter.in_("status", ["subscribed"]) in filters


async def test_the_statistics_list_every_status(service) -> None:
    service.repository.count_by_status.return_value = {
        "pending": 2,
        "subscribed": 5,
        "unsubscribed": 0,
        "bounced": 1,
    }
    service.repository.count_by_source.return_value = {"website": 7}

    statistics = await service.statistics()

    assert (statistics.total, statistics.mailable) == (8, 5)
    assert (statistics.pending, statistics.bounced) == (2, 1)
    assert statistics.by_source == {"website": 7}


async def test_an_address_is_found_whatever_its_casing(service) -> None:
    service.repository.get_by_email.return_value = make_subscription()

    await service.get_by_email(" Reader@Example.COM ", include_deleted=True)

    service.repository.get_by_email.assert_awaited_once_with(
        "reader@example.com", include_deleted=True
    )


async def test_an_unknown_address_is_not_found(service) -> None:
    with raises_message(NotFoundException, "errors.resource_not_found"):
        await service.get_by_email("nobody@example.com")


# -- Adding and correcting --------------------------------------------------------


async def test_an_address_added_by_staff_is_confirmed_and_sent_nothing(
    service, sender
) -> None:
    created = await service.create(
        SubscriptionCreate(email="New@Example.com", language="bn"), actor=STAFF
    )

    values = service.repository.create.call_args.kwargs
    assert values["email"] == "new@example.com"
    assert values["status"] == SubscriptionStatus.SUBSCRIBED
    assert (values["source"], values["language"]) == ("admin", "bn")
    assert values["confirmed_at"] is not None
    assert values["created_by"] == values["updated_by"] == STAFF.id
    assert created.is_mailable
    assert sender.sent == []
    assert service.activity.record.call_args.args[0] == ActivityAction.CREATE
    assert logged(service) == ["activity.subscriptions.created"]


async def test_an_added_address_defaults_to_the_default_language(service) -> None:
    await service.create(SubscriptionCreate(email="new@example.com"))

    assert service.repository.create.call_args.kwargs["language"] == "en"


@pytest.mark.parametrize(
    ("deleted_at", "key"),
    [
        (None, "subscriptions.email_taken"),
        (ago(days=1), "subscriptions.email_in_trash"),
    ],
)
async def test_an_address_held_by_another_row_is_refused(
    service, deleted_at, key
) -> None:
    service.repository.email_holder.return_value = make_subscription(
        deleted_at=deleted_at
    )

    with raises_message(ConflictException, key):
        await service.create(SubscriptionCreate(email="reader@example.com"))

    service.repository.create.assert_not_awaited()


async def test_a_correction_writes_only_what_changed(service) -> None:
    subscription = make_subscription(name="Reader", source="footer")
    service.repository.get_or_raise.return_value = subscription

    updated = await service.update(
        subscription.id,
        SubscriptionUpdate(name="Jane", source="footer", language="bn"),
        actor=STAFF,
    )

    written = service.repository.update.call_args.kwargs
    assert written == {"name": "Jane", "language": "bn", "updated_by": STAFF.id}
    assert (updated.name, updated.language) == ("Jane", "bn")
    record = service.activity.record.call_args.kwargs
    assert record["old_values"] == {"name": "Reader", "language": "en"}
    assert record["new_values"] == {"name": "Jane", "language": "bn"}
    assert logged(service) == ["activity.subscriptions.updated"]


async def test_a_correction_that_changes_nothing_writes_nothing(service) -> None:
    subscription = make_subscription(name="Reader")
    service.repository.get_or_raise.return_value = subscription

    result = await service.update(
        subscription.id,
        SubscriptionUpdate.model_validate(
            {"name": " Reader ", "email": None, "language": None}
        ),
    )

    assert result is subscription
    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_name_and_source_can_be_cleared(service) -> None:
    subscription = make_subscription(name="Reader", source="footer")
    service.repository.get_or_raise.return_value = subscription

    await service.update(subscription.id, SubscriptionUpdate(name=None, source="   "))

    written = service.repository.update.call_args.kwargs
    assert (written["name"], written["source"]) == (None, None)


async def test_a_new_address_must_be_free(service) -> None:
    subscription = make_subscription()
    service.repository.get_or_raise.return_value = subscription
    service.repository.email_holder.return_value = make_subscription(
        email="taken@example.com"
    )

    with raises_message(ConflictException, "subscriptions.email_taken"):
        await service.update(
            subscription.id, SubscriptionUpdate(email="Taken@Example.com")
        )

    service.repository.email_holder.assert_awaited_once_with(
        "taken@example.com", exclude_id=subscription.id
    )
    service.repository.update.assert_not_awaited()


# -- Moves by hand ----------------------------------------------------------------


async def test_staff_confirm_a_pending_address(service) -> None:
    pending = make_subscription(confirmation_token_hash="x")
    service.repository.get_or_raise.return_value = pending

    confirmed = await service.mark_subscribed(pending.id, actor=STAFF)

    assert confirmed.status == SubscriptionStatus.SUBSCRIBED
    assert confirmed.confirmation_token_hash is None
    assert confirmed.updated_by == STAFF.id
    assert service.activity.record.call_args.args[0] == ActivityAction.SUBSCRIBE
    assert logged(service) == ["activity.subscriptions.confirmed_by_hand"]


async def test_confirming_again_keeps_the_first_consent(service) -> None:
    first = ago(days=100)
    gone = make_subscription(
        status=SubscriptionStatus.UNSUBSCRIBED.value,
        confirmed_at=first,
        unsubscribed_at=ago(days=10),
        unsubscribe_reason="Busy",
    )
    service.repository.get_or_raise.return_value = gone

    back = await service.mark_subscribed(gone.id)

    assert back.confirmed_at == first
    assert (back.unsubscribed_at, back.unsubscribe_reason) == (None, None)


@pytest.mark.parametrize(
    ("method", "status", "key"),
    [
        ("mark_subscribed", "subscribed", "subscriptions.already_subscribed"),
        ("mark_unsubscribed", "unsubscribed", "subscriptions.already_unsubscribed"),
        ("mark_bounced", "bounced", "subscriptions.already_bounced"),
    ],
)
async def test_a_move_to_where_it_is_already_is_refused(
    service, method, status, key
) -> None:
    service.repository.get_or_raise.return_value = make_subscription(status=status)

    with raises_message(ConflictException, key):
        await getattr(service, method)(uuid.uuid4())

    service.repository.update.assert_not_awaited()


async def test_staff_unsubscribe_an_address_on_request(service) -> None:
    subscription = make_subscription(status=SubscriptionStatus.SUBSCRIBED.value)
    service.repository.get_or_raise.return_value = subscription

    left = await service.mark_unsubscribed(
        subscription.id, reason="Asked by phone", actor=STAFF
    )

    assert left.status == SubscriptionStatus.UNSUBSCRIBED
    assert (left.unsubscribe_reason, left.updated_by) == ("Asked by phone", STAFF.id)
    assert logged(service) == ["activity.subscriptions.unsubscribed_on_request"]


async def test_staff_retire_a_bouncing_address(service) -> None:
    subscription = make_subscription(status=SubscriptionStatus.SUBSCRIBED.value)
    service.repository.get_or_raise.return_value = subscription

    bounced = await service.mark_bounced(subscription.id, actor=STAFF)

    assert bounced.status == SubscriptionStatus.BOUNCED
    assert not bounced.is_mailable
    assert service.activity.record.call_args.args[0] == ActivityAction.STATUS_CHANGE
    assert logged(service) == ["activity.subscriptions.marked_bounced"]


# -- Deleting ---------------------------------------------------------------------


async def test_a_deletion_is_soft_and_logged_without_the_token(service) -> None:
    subscription = make_subscription(confirmation_token_hash="secret-digest")
    service.repository.get_or_raise.return_value = subscription

    await service.delete(subscription.id, actor=STAFF)

    service.repository.soft_delete.assert_awaited_once_with(subscription)
    record = service.activity.record.call_args.kwargs
    assert record["old_values"]["email"] == "reader@example.com"
    assert record["old_values"]["confirmation_token_hash"] == REDACTED
    assert logged(service) == ["activity.subscriptions.deleted"]
    service.session.commit.assert_awaited_once()


async def test_a_restore_finds_the_deleted_row(service) -> None:
    subscription = make_subscription(deleted_at=ago(days=1))
    service.repository.get_or_raise.return_value = subscription

    restored = await service.restore(subscription.id)

    assert service.repository.get_or_raise.call_args.kwargs == {"include_deleted": True}
    assert restored.deleted_at is None
    assert logged(service) == ["activity.subscriptions.restored"]
