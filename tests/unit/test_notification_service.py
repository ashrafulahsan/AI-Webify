"""The rules of notifications, with the repositories faked.

Sending checks the audience before anything is written; a published
notification keeps its wording and audience, but can still be translated
into a language that has none of its own; reads are counted once per
recipient, details page visits every time; and the manager that other
modules call writes every language and never raises into its caller.
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.constants import Language
from app.core.exceptions import (
    BadRequestException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message, reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.media.constants import MediaType
from app.modules.notifications.constants import (
    DeliveryType,
    NotificationPriority,
    NotificationType,
    SystemEvent,
    notification_label_key,
)
from app.modules.notifications.models.notification import Notification
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.notifications.schemas.notification import (
    NotificationCreate,
    NotificationUpdate,
)
from app.modules.notifications.services.manager import NotificationManager
from app.modules.notifications.services.notification import NotificationService
from app.modules.notifications.services.notification_recipient import (
    NotificationRecipientService,
)
from app.modules.notifications.services.user_notification import (
    UserNotificationService,
)
from app.shared.repositories.filters import Filter
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message

AUTHOR = make_user(make_role("admin", grants=["notification.create"]))
READER = make_user(make_role("customer"))


def make_notification(**values) -> Notification:
    defaults = {
        "id": uuid.uuid4(),
        "title": "Maintenance",
        "short_message": "Offline on Sunday.",
        "details_content": "Offline on Sunday.",
        "notification_type": "admin",
        "delivery_type": "user",
        "target_ids": [],
        "priority": "normal",
        "icon": None,
        "image_media_id": None,
        "has_details_page": True,
        "is_active": True,
        "publish_at": None,
        "expires_at": None,
        "total_recipients": 0,
        "total_reads": 0,
        "total_detail_views": 0,
        "deleted_at": None,
    }
    return Notification(**{**defaults, **values})


def make_recipient(notification: Notification | None = None, **values):
    notification = notification or make_notification()
    defaults = {
        "id": uuid.uuid4(),
        "notification_id": notification.id,
        "user_id": READER.id,
        "is_read": False,
        "read_at": None,
        "read_count": 0,
        "details_viewed": False,
        "details_view_count": 0,
        "details_viewed_at": None,
        "is_archived": False,
        "archived_at": None,
    }
    recipient = NotificationRecipient(**{**defaults, **values})
    recipient.notification = notification
    return recipient


def create(**values) -> NotificationCreate:
    return NotificationCreate.model_validate(
        {
            "title": "Maintenance",
            "short_message": "Offline on Sunday.",
            "delivery_type": "user",
            "target_ids": [str(READER.id)],
            **values,
        }
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


def written_labels(service) -> dict:
    """Every label written, by language."""
    labels: dict = {}
    for call in service.labels.write.call_args_list:
        labels.setdefault(call.args[0], {}).update(call.args[1])
    return labels


@pytest.fixture
def stored() -> Notification:
    return make_notification(target_ids=[str(READER.id)])


@pytest.fixture
def service(stored) -> NotificationService:
    service = NotificationService(AsyncMock())
    service.repository = AsyncMock()
    service.recipients = AsyncMock()
    service.audience = AsyncMock()
    service.activity = AsyncMock()
    service.picker = AsyncMock()
    service.labels = MagicMock(write=AsyncMock(), publish=MagicMock())
    service.labels.repository.get_by_key = AsyncMock(return_value=None)
    service.repository.create.side_effect = lambda **values: make_notification(**values)
    service.repository.get_or_raise.return_value = stored
    service.repository.update.side_effect = _apply
    service.repository.soft_delete.side_effect = lambda row: row
    service.repository.restore.side_effect = _apply_restore
    service.repository.reload.side_effect = lambda row: row
    service.recipients.known_user_ids.side_effect = lambda ids: set(ids)
    service.recipients.known_role_ids.side_effect = lambda ids: set(ids)
    service.audience.resolve.return_value = 1
    service.audience.rebuild.return_value = 1
    return service


def _apply_restore(row):
    row.deleted_at = None
    return row


@pytest.fixture
def in_bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


# -- Sending ----------------------------------------------------------------


async def test_a_notification_is_written_sent_and_logged_at_once(service) -> None:
    notification = await service.create(create(), actor=AUTHOR)

    values = service.repository.create.call_args.kwargs
    assert values["notification_type"] == NotificationType.ADMIN.value
    assert values["target_ids"] == [str(READER.id)]
    assert values["priority"] == "normal"
    assert values["created_by"] == AUTHOR.id
    # Without details, the short message stands in.
    assert values["details_content"] == "Offline on Sunday."
    assert written_labels(service) == {
        Language.EN: {
            notification_label_key(notification.id, "title"): "Maintenance",
            notification_label_key(
                notification.id, "short_message"
            ): "Offline on Sunday.",
            notification_label_key(
                notification.id, "details_content"
            ): "Offline on Sunday.",
        }
    }
    service.audience.resolve.assert_awaited_once_with(notification, [READER.id])
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.CREATE
    assert record.kwargs["description"].key == "activity.notifications.created"
    assert record.kwargs["description"].params["total"] == 1
    assert "details_content" not in record.kwargs["new_values"]
    service.session.commit.assert_awaited_once()
    service.labels.publish.assert_called_once()


@pytest.mark.parametrize(
    ("values", "key"),
    [
        ({"delivery_type": "role", "target_ids": []}, "notifications.targets_required"),
        ({"delivery_type": "user", "target_ids": []}, "notifications.targets_required"),
        (
            {"delivery_type": "global", "target_ids": [str(uuid.uuid4())]},
            "notifications.global_takes_no_targets",
        ),
        (
            {
                "publish_at": datetime(2027, 1, 2, tzinfo=UTC),
                "expires_at": datetime(2027, 1, 2, tzinfo=UTC),
            },
            "notifications.expiry_before_publication",
        ),
    ],
)
async def test_an_audience_or_window_that_makes_no_sense_is_refused(
    service, values, key
) -> None:
    with raises_message(ValidationException, key):
        await service.create(create(**values), actor=AUTHOR)

    service.repository.create.assert_not_awaited()


@pytest.mark.parametrize(
    ("delivery", "lookup", "key"),
    [
        ("user", "known_user_ids", "notifications.unknown_users"),
        ("role", "known_role_ids", "notifications.unknown_roles"),
    ],
)
async def test_an_unknown_target_is_refused_by_id(
    service, delivery, lookup, key
) -> None:
    known, missing = uuid.uuid4(), uuid.uuid4()
    getattr(service.recipients, lookup).side_effect = lambda ids: {known}

    with raises_message(NotFoundException, key):
        await service.create(
            create(delivery_type=delivery, target_ids=[str(known), str(missing)])
        )

    service.repository.create.assert_not_awaited()


async def test_the_picture_must_be_a_library_image(service) -> None:
    image = uuid.uuid4()

    await service.create(create(image_media_id=str(image)), actor=AUTHOR)

    service.picker.pick_one.assert_awaited_once_with(
        image, actor=AUTHOR, accept=frozenset({MediaType.IMAGE})
    )


async def test_a_global_notification_needs_no_target_check(service) -> None:
    await service.create(create(delivery_type="global", target_ids=[]))

    service.recipients.known_user_ids.assert_not_awaited()
    service.recipients.known_role_ids.assert_not_awaited()


# -- Changing -----------------------------------------------------------------


async def test_an_update_that_changes_nothing_writes_nothing(service, stored) -> None:
    result = await service.update(
        stored.id,
        NotificationUpdate(
            title="Maintenance",
            target_ids=[READER.id],
            delivery_type="user",
            is_active=None,
        ),
    )

    assert result is stored
    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_scheduled_notification_is_rewritten_in_the_default_language(
    service, stored
) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=1)

    await service.update(
        stored.id,
        NotificationUpdate(title="New title", priority="high"),
        actor=AUTHOR,
    )

    columns = service.repository.update.call_args.kwargs
    assert columns["title"] == "New title"
    assert columns["priority"] == NotificationPriority.HIGH.value
    assert columns["updated_by"] == AUTHOR.id
    assert written_labels(service) == {
        Language.EN: {notification_label_key(stored.id, "title"): "New title"}
    }
    record = service.activity.record.call_args.kwargs
    assert record["description"].key == "activity.notifications.updated"
    assert record["old_values"] == {"title": "Maintenance", "priority": "normal"}
    service.audience.rebuild.assert_not_awaited()


async def test_another_languages_wording_goes_to_its_labels_only(
    service, stored, in_bengali
) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=1)

    await service.update(stored.id, NotificationUpdate(title="নতুন শিরোনাম"))

    assert "title" not in service.repository.update.call_args.kwargs
    assert written_labels(service) == {
        Language.BN: {notification_label_key(stored.id, "title"): "নতুন শিরোনাম"}
    }


async def test_a_new_audience_is_resolved_again(service, stored) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=1)
    role = uuid.uuid4()

    await service.update(
        stored.id, NotificationUpdate(delivery_type="role", target_ids=[role])
    )

    columns = service.repository.update.call_args.kwargs
    assert columns["delivery_type"] == DeliveryType.ROLE.value
    assert columns["target_ids"] == [str(role)]
    service.audience.rebuild.assert_awaited_once_with(stored, [role])
    record = service.activity.record.call_args.kwargs
    assert record["description"].key == "activity.notifications.audience_rebuilt"


async def test_a_delivery_change_alone_keeps_the_targets_checked(
    service, stored
) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=1)

    with raises_message(ValidationException, "notifications.global_takes_no_targets"):
        await service.update(stored.id, NotificationUpdate(delivery_type="global"))


async def test_a_published_notification_keeps_its_wording(service, stored) -> None:
    with raises_message(BadRequestException, "notifications.published_frozen"):
        await service.update(stored.id, NotificationUpdate(title="Reworded"))

    with raises_message(BadRequestException, "notifications.published_frozen"):
        await service.update(stored.id, NotificationUpdate(icon="bell"))

    service.repository.update.assert_not_awaited()


async def test_a_published_notification_keeps_its_audience(service, stored) -> None:
    with raises_message(BadRequestException, "notifications.published_audience_frozen"):
        await service.update(stored.id, NotificationUpdate(target_ids=[uuid.uuid4()]))


async def test_a_published_notification_can_be_withdrawn_or_reranked(
    service, stored
) -> None:
    await service.update(
        stored.id, NotificationUpdate(is_active=False, priority="urgent")
    )

    columns = service.repository.update.call_args.kwargs
    assert (columns["is_active"], columns["priority"]) == (False, "urgent")


async def test_a_published_notification_is_translated_into_a_new_language(
    service, stored, in_bengali
) -> None:
    await service.update(
        stored.id, NotificationUpdate(title="রক্ষণাবেক্ষণ", short_message="বন্ধ।")
    )

    assert written_labels(service)[Language.BN] == {
        notification_label_key(stored.id, "title"): "রক্ষণাবেক্ষণ",
        notification_label_key(stored.id, "short_message"): "বন্ধ।",
    }


async def test_a_language_with_its_own_wording_is_not_rewritten(
    service, stored, in_bengali
) -> None:
    service.labels.repository.get_by_key.return_value = object()

    with raises_message(BadRequestException, "notifications.published_frozen"):
        await service.update(stored.id, NotificationUpdate(title="অন্য শিরোনাম"))


async def test_one_first_written_in_another_language_gains_the_default(
    service, stored
) -> None:
    """Written in Bengali, it has Bengali labels and none in English: its
    columns hold the Bengali text, and English is still a translation."""
    service.labels.repository.get_by_key.side_effect = lambda key, language: (
        object() if language is Language.BN else None
    )

    await service.update(stored.id, NotificationUpdate(title="Maintenance window"))

    columns = service.repository.update.call_args.kwargs
    assert columns["title"] == "Maintenance window"
    assert written_labels(service)[Language.EN] == {
        notification_label_key(stored.id, "title"): "Maintenance window"
    }


async def test_translating_does_not_slip_another_change_through(
    service, stored, in_bengali
) -> None:
    with raises_message(BadRequestException, "notifications.published_frozen"):
        await service.update(
            stored.id, NotificationUpdate(title="শিরোনাম", has_details_page=False)
        )


async def test_an_update_checks_the_window_against_what_is_stored(
    service, stored
) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=2)

    with raises_message(ValidationException, "notifications.expiry_before_publication"):
        await service.update(
            stored.id,
            NotificationUpdate(expires_at=datetime.now(UTC) + timedelta(days=1)),
        )


async def test_a_new_picture_is_picked_from_the_library(service, stored) -> None:
    stored.publish_at = datetime.now(UTC) + timedelta(days=1)
    image = uuid.uuid4()

    await service.update(stored.id, NotificationUpdate(image_media_id=image))

    service.picker.pick_one.assert_awaited_once()
    assert service.repository.update.call_args.kwargs["image_media_id"] == image


# -- Withdrawing, measuring --------------------------------------------------


async def test_a_withdrawn_notification_is_logged_without_its_body(
    service, stored
) -> None:
    await service.delete(stored.id, actor=AUTHOR)

    service.repository.soft_delete.assert_awaited_once_with(stored)
    record = service.activity.record.call_args
    assert record.args[0] == ActivityAction.DELETE
    assert "details_content" not in record.kwargs["old_values"]
    service.session.commit.assert_awaited_once()


async def test_a_withdrawn_notification_is_restored(service, stored) -> None:
    stored.deleted_at = datetime.now(UTC)

    restored = await service.restore(stored.id, actor=AUTHOR)

    service.repository.get_or_raise.assert_awaited_with(stored.id, include_deleted=True)
    assert restored.deleted_at is None
    assert service.activity.record.call_args.args[0] == ActivityAction.RESTORE


async def test_the_reach_is_counted_from_the_recipients(service, stored) -> None:
    service.recipients.engagement.return_value = {
        "total_recipients": 8,
        "total_reads": 6,
        "total_unread": 2,
        "unique_detail_viewers": 3,
        "total_archived": 1,
        "total_detail_views": 5,
    }

    figures = await service.statistics(stored.id)

    assert (figures.read_percentage, figures.detail_view_percentage) == (75.0, 37.5)


async def test_no_recipients_is_no_percentage(service, stored) -> None:
    service.recipients.engagement.return_value = dict.fromkeys(
        (
            "total_recipients",
            "total_reads",
            "total_unread",
            "unique_detail_viewers",
            "total_archived",
            "total_detail_views",
        ),
        0,
    )

    figures = await service.statistics(stored.id)

    assert (figures.read_percentage, figures.detail_view_percentage) == (0.0, 0.0)


async def test_the_list_filters_as_asked(service) -> None:
    service.repository.paginate.return_value = ([], 0)
    author = uuid.uuid4()
    since = datetime(2026, 1, 1, tzinfo=UTC)

    await service.list_notifications(
        MagicMock(),
        search="maint",
        notification_type=NotificationType.SYSTEM,
        delivery_type=DeliveryType.ROLE,
        priority=NotificationPriority.HIGH,
        created_by=author,
        is_active=True,
        date_from=since,
        date_to=since,
    )

    kwargs = service.repository.paginate.call_args.kwargs
    assert kwargs["filters"] == [
        Filter.eq("notification_type", "system"),
        Filter.eq("delivery_type", "role"),
        Filter.eq("priority", "high"),
        Filter.eq("created_by", author),
        Filter.eq("is_active", True),
        Filter.gte("created_at", since),
        Filter.lte("created_at", since),
    ]
    assert kwargs["search_fields"] == ["title", "short_message"]


async def test_the_recipients_of_a_missing_notification_are_not_listed(
    service,
) -> None:
    service.repository.get_or_raise.side_effect = NotFoundException("notification")

    with pytest.raises(NotFoundException):
        await service.list_recipients(uuid.uuid4(), MagicMock())

    service.recipients.paginate_recipients.assert_not_awaited()


# -- Audiences and engagement ------------------------------------------------


@pytest.fixture
def audience() -> NotificationRecipientService:
    service = NotificationRecipientService(AsyncMock())
    service.repository = AsyncMock()
    service.notifications = AsyncMock()
    service.repository.count_for_notification.return_value = 3
    return service


@pytest.mark.parametrize(
    ("delivery", "method"),
    [
        ("global", "add_all_active_users"),
        ("role", "add_users_in_roles"),
        ("user", "add_users"),
    ],
)
async def test_each_delivery_resolves_its_own_audience(
    audience, delivery, method
) -> None:
    notification = make_notification(delivery_type=delivery)

    total = await audience.resolve(notification, [READER.id])

    assert total == 3
    assert getattr(audience.repository, method).await_count == 1
    audience.notifications.set_recipient_total.assert_awaited_once_with(
        notification.id, 3
    )


async def test_a_rebuilt_audience_starts_from_nothing(audience) -> None:
    notification = make_notification(delivery_type="user")

    await audience.rebuild(notification, [READER.id])

    audience.repository.clear_for_notification.assert_awaited_once_with(notification.id)
    audience.notifications.reset_engagement.assert_awaited_once_with(notification.id)
    audience.repository.add_users.assert_awaited_once()


@pytest.mark.parametrize(
    "notification",
    [
        make_notification(is_active=False),
        make_notification(deleted_at=datetime.now(UTC)),
        make_notification(publish_at=datetime.now(UTC) + timedelta(days=1)),
    ],
)
async def test_a_notification_off_display_is_not_found(audience, notification):
    audience.repository.get_for_user.return_value = make_recipient(notification)

    with pytest.raises(NotFoundException):
        await audience.get_for_user(notification.id, READER.id)


async def test_a_notification_never_sent_is_not_found(audience) -> None:
    audience.repository.get_for_user.return_value = None

    with pytest.raises(NotFoundException):
        await audience.get_for_user(uuid.uuid4(), READER.id)


async def test_an_expired_notification_still_opens(audience) -> None:
    expired = make_notification(expires_at=datetime.now(UTC) - timedelta(hours=1))
    recipient = make_recipient(expired)
    audience.repository.get_for_user.return_value = recipient

    assert await audience.get_for_user(expired.id, READER.id) is recipient


async def test_a_read_counts_once_for_the_notification(audience) -> None:
    recipient = make_recipient()

    first = await audience.mark_read(recipient)
    second = await audience.mark_read(recipient)

    assert (first, second) == (True, False)
    assert (recipient.is_read, recipient.read_count) == (True, 2)
    assert recipient.read_at is not None
    audience.notifications.adjust_counters.assert_awaited_once_with(
        recipient.notification_id, reads=1
    )


async def test_every_details_page_visit_counts(audience) -> None:
    recipient = make_recipient()

    await audience.record_detail_view(recipient)
    first_seen = recipient.details_viewed_at
    await audience.record_detail_view(recipient)

    assert (recipient.details_viewed, recipient.details_view_count) == (True, 2)
    assert recipient.details_viewed_at == first_seen
    assert audience.notifications.adjust_counters.await_count == 2


async def test_marking_all_read_counts_each_notification_once(audience) -> None:
    changed = [uuid.uuid4(), uuid.uuid4()]
    audience.repository.mark_all_read.return_value = changed

    assert await audience.mark_all_read(READER.id) == 2
    assert [
        call.args[0] for call in audience.notifications.adjust_counters.call_args_list
    ] == changed


async def test_archiving_twice_changes_nothing_the_second_time(audience) -> None:
    recipient = make_recipient()

    assert await audience.archive(recipient) is True
    assert recipient.archived_at is not None
    assert await audience.archive(recipient) is False
    assert await audience.archive(recipient, archived=False) is True
    assert recipient.archived_at is None


# -- The recipient's side ---------------------------------------------------


@pytest.fixture
def mine() -> UserNotificationService:
    service = UserNotificationService(AsyncMock())
    service.repository = AsyncMock()
    service.recipients = AsyncMock()
    service.activity = AsyncMock()
    service.repository.reload.side_effect = lambda row: row
    return service


@pytest.mark.parametrize(
    ("details_view", "action", "key"),
    [
        (True, ActivityAction.VIEW, "activity.notifications.viewed"),
        (False, ActivityAction.READ, "activity.notifications.read"),
    ],
)
async def test_opening_a_notification_is_logged_as_a_read_or_a_view(
    mine, details_view, action, key
) -> None:
    recipient = make_recipient()
    mine.recipients.get_for_user.return_value = recipient

    await mine.open(recipient.notification_id, READER, details_view=details_view)

    assert mine.recipients.record_detail_view.await_count == int(details_view)
    record = mine.activity.record.call_args
    assert (record.args[0], record.kwargs["description"].key) == (action, key)
    mine.session.commit.assert_awaited_once()


async def test_marking_nothing_read_logs_nothing(mine) -> None:
    mine.recipients.mark_all_read.return_value = 0

    assert await mine.mark_all_read(READER) == 0
    mine.activity.record.assert_not_awaited()


async def test_marking_all_read_is_one_entry(mine) -> None:
    mine.recipients.mark_all_read.return_value = 4

    assert await mine.mark_all_read(READER) == 4
    record = mine.activity.record.call_args.kwargs
    assert record["description"].key == "activity.notifications.all_read"
    assert record["entity_id"] == READER.id


async def test_an_archive_that_changes_nothing_is_not_logged(mine) -> None:
    recipient = make_recipient(is_archived=True)
    mine.recipients.get_for_user.return_value = recipient
    mine.recipients.archive.return_value = False

    assert await mine.archive(recipient.notification_id, READER) is recipient
    mine.activity.record.assert_not_awaited()
    mine.session.commit.assert_not_awaited()


# -- The manager ------------------------------------------------------------


def savepoint() -> MagicMock:
    context = MagicMock()
    context.__aenter__ = AsyncMock()
    context.__aexit__ = AsyncMock(return_value=False)
    return context


@pytest.fixture
def manager() -> NotificationManager:
    session = MagicMock()
    session.begin_nested.return_value = savepoint()
    manager = NotificationManager(session)
    manager.repository = AsyncMock()
    manager.recipients = AsyncMock()
    manager.labels = MagicMock(write=AsyncMock(), publish=MagicMock())
    manager.repository.create.side_effect = lambda **values: make_notification(**values)
    return manager


async def test_an_event_is_written_in_every_language(manager) -> None:
    role = uuid.uuid4()

    notification = await manager.send_event(
        SystemEvent.CONTACT_INQUIRY_RECEIVED, role_ids=[role], params={"name": "Jane"}
    )

    values = manager.repository.create.call_args.kwargs
    assert values["notification_type"] == NotificationType.SYSTEM.value
    assert values["delivery_type"] == DeliveryType.ROLE.value
    assert values["title"] == "New contact inquiry"
    assert values["short_message"] == "Jane sent a message through the contact form."
    assert values["details_content"] == values["short_message"]
    assert values["priority"] == NotificationPriority.NORMAL.value
    written = written_labels(manager)
    assert set(written) == set(Language)
    title_key = notification_label_key(notification.id, "title")
    assert written[Language.BN][title_key] == "নতুন যোগাযোগের বার্তা"
    manager.recipients.resolve.assert_awaited_once_with(notification, [role])


async def test_an_events_priority_comes_with_it(manager) -> None:
    await manager.send_event(SystemEvent.PASSWORD_CHANGED, user_ids=[READER.id])

    values = manager.repository.create.call_args.kwargs
    assert values["priority"] == NotificationPriority.HIGH.value
    assert values["delivery_type"] == DeliveryType.USER.value


async def test_plain_text_is_stored_without_labels(manager) -> None:
    await manager.send(title="Hello", short_message="Just this once.")

    values = manager.repository.create.call_args.kwargs
    assert (values["title"], values["delivery_type"]) == ("Hello", "global")
    manager.labels.write.assert_not_awaited()


async def test_a_message_and_plain_text_mix(manager) -> None:
    await manager.send(
        title=Message("notifications.events.email_verified.title"),
        short_message="Plain.",
        user_ids=[READER.id],
    )

    (field,) = {
        key.rsplit(".", 1)[1]
        for labels in written_labels(manager).values()
        for key in labels
    }
    assert field == "title"


async def test_a_targeted_notice_without_targets_is_not_sent(manager) -> None:
    result = await manager.send(
        title="Hello", short_message="Nobody.", delivery_type=DeliveryType.ROLE
    )

    assert result is None
    manager.repository.create.assert_not_awaited()


async def test_a_failed_write_never_reaches_the_caller(manager) -> None:
    manager.recipients.resolve.side_effect = SQLAlchemyError("boom")

    result = await manager.send(
        title="Hello", short_message="Hi.", user_ids=[READER.id]
    )

    assert result is None
    manager.session.begin_nested.assert_called_once()


def test_publishing_applies_the_labels(manager) -> None:
    manager.publish()

    manager.labels.publish.assert_called_once()
