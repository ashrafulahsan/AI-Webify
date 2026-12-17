"""What the notification schemas accept, and how they show a notification.

Requests are cleaned (trimmed text, repeated targets dropped, times without
a zone taken as UTC); responses swap in the reader's language, both for the
notification's own text and for its type, delivery and priority.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.i18n import reset_language, set_current_language
from app.modules.notifications.constants import (
    NOTIFICATION_MAX_TARGETS,
    DeliveryType,
    NotificationPriority,
    notification_label_key,
)
from app.modules.notifications.models.notification import Notification
from app.modules.notifications.models.notification_recipient import (
    NotificationRecipient,
)
from app.modules.notifications.schemas.notification import (
    MyNotification,
    MyNotificationDetail,
    NotificationCreate,
    NotificationRead,
    NotificationSummary,
    NotificationUpdate,
)

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def make_notification(**values) -> Notification:
    defaults = {
        "id": uuid.uuid4(),
        "title": "Maintenance",
        "short_message": "Offline on Sunday.",
        "details_content": "<p>From 01:00.</p>",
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
        "total_recipients": 4,
        "total_reads": 1,
        "total_detail_views": 3,
        "created_by": None,
        "updated_by": None,
        "created_at": NOW,
        "updated_at": NOW,
        "deleted_at": None,
    }
    notification = Notification(**{**defaults, **values})
    notification.image_media = None
    notification.author = None
    return notification


def make_recipient(notification: Notification, **values) -> NotificationRecipient:
    defaults = {
        "id": uuid.uuid4(),
        "notification_id": notification.id,
        "user_id": uuid.uuid4(),
        "delivered_at": NOW,
        "is_read": False,
        "read_at": None,
        "read_count": 0,
        "details_viewed": False,
        "details_view_count": 0,
        "details_viewed_at": None,
        "last_viewed_at": None,
        "is_archived": False,
        "archived_at": None,
        "created_at": NOW - timedelta(minutes=1),
        "updated_at": NOW,
    }
    recipient = NotificationRecipient(**{**defaults, **values})
    recipient.notification = notification
    return recipient


def create(**values) -> NotificationCreate:
    return NotificationCreate.model_validate(
        {
            "title": "Maintenance",
            "short_message": "Offline on Sunday.",
            "delivery_type": "global",
            **values,
        }
    )


@pytest.fixture
def in_bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


# -- Requests -----------------------------------------------------------------


def test_a_new_notification_is_trimmed_and_given_its_defaults() -> None:
    payload = create(
        title="  Maintenance ",
        short_message=" Offline. ",
        details_content="  ",
        icon="",
    )

    assert (payload.title, payload.short_message) == ("Maintenance", "Offline.")
    assert payload.details_content is None
    assert payload.icon is None
    assert payload.priority is NotificationPriority.NORMAL
    assert payload.delivery_type is DeliveryType.GLOBAL
    assert payload.target_ids == []
    assert payload.is_active and payload.has_details_page


@pytest.mark.parametrize(
    ("field", "error"),
    [("title", "title_blank"), ("short_message", "short_message_blank")],
)
def test_blank_text_is_refused(field: str, error: str) -> None:
    with pytest.raises(ValidationError) as caught:
        create(**{field: "   "})

    assert caught.value.errors()[0]["type"] == error


def test_repeated_targets_are_dropped_in_order() -> None:
    first, second = uuid.uuid4(), uuid.uuid4()

    payload = create(delivery_type="user", target_ids=[first, second, first])

    assert payload.target_ids == [first, second]


def test_too_many_targets_are_refused() -> None:
    with pytest.raises(ValidationError):
        create(
            delivery_type="user",
            target_ids=[uuid.uuid4() for _ in range(NOTIFICATION_MAX_TARGETS + 1)],
        )


def test_a_time_without_a_zone_is_taken_as_utc() -> None:
    payload = create(publish_at="2027-01-01T09:00:00", expires_at=None)
    update = NotificationUpdate(expires_at="2027-01-02T09:00:00")

    assert payload.publish_at == datetime(2027, 1, 1, 9, 0, tzinfo=UTC)
    assert payload.expires_at is None
    assert update.expires_at == datetime(2027, 1, 2, 9, 0, tzinfo=UTC)


def test_an_update_takes_only_what_is_sent() -> None:
    target = uuid.uuid4()

    update = NotificationUpdate(title=" New ", target_ids=[target, target])

    assert update.model_dump(exclude_unset=True) == {
        "title": "New",
        "target_ids": [target],
    }
    assert NotificationUpdate(title=None).title is None
    with pytest.raises(ValidationError):
        NotificationUpdate(short_message=" ")


# -- Responses ----------------------------------------------------------------


def test_the_list_row_names_its_type_delivery_and_priority() -> None:
    row = NotificationSummary.model_validate(
        make_notification(priority="urgent", delivery_type="role")
    )

    assert (row.type_label, row.delivery_label, row.priority_label) == (
        "Announcement",
        "Roles",
        "Urgent",
    )
    assert row.read_percentage == 25.0
    assert row.is_published and not row.is_scheduled and not row.is_expired
    assert row.image_media is None


def test_a_notification_reads_in_the_request_language(translations, in_bengali) -> None:
    notification = make_notification()
    translations(
        notification_label_key(notification.id, "title"), Language.BN, "রক্ষণাবেক্ষণ"
    )
    translations(
        notification_label_key(notification.id, "details_content"),
        Language.BN,
        "<p>রাত ১টা থেকে।</p>",
    )

    read = NotificationRead.model_validate(notification)

    assert read.title == "রক্ষণাবেক্ষণ"
    # No label in this language: the stored text stands in.
    assert read.short_message == "Offline on Sunday."
    assert read.details_content == "<p>রাত ১টা থেকে।</p>"
    assert (read.type_label, read.delivery_label, read.priority_label) == (
        "ঘোষণা",
        "নির্দিষ্ট অ্যাকাউন্ট",
        "সাধারণ",
    )
    assert read.author is None


def test_a_scheduled_and_an_expired_notification_say_so() -> None:
    later = datetime.now(UTC) + timedelta(days=1)
    earlier = datetime.now(UTC) - timedelta(days=1)

    scheduled = NotificationSummary.model_validate(make_notification(publish_at=later))
    expired = NotificationSummary.model_validate(make_notification(expires_at=earlier))

    assert scheduled.is_scheduled and not scheduled.is_published
    assert expired.is_expired and expired.is_published


def test_a_recipients_copy_is_flat_and_keyed_by_the_notification(
    translations, in_bengali
) -> None:
    notification = make_notification(icon="bell")
    translations(
        notification_label_key(notification.id, "short_message"),
        Language.BN,
        "রবিবার বন্ধ।",
    )
    recipient = make_recipient(notification, is_read=True, read_count=2)

    mine = MyNotification.from_recipient(recipient)
    detail = MyNotificationDetail.from_recipient(recipient)

    assert mine.id == notification.id
    assert mine.short_message == "রবিবার বন্ধ।"
    assert (mine.is_read, mine.read_count, mine.icon) == (True, 2, "bell")
    assert mine.received_at == recipient.created_at
    assert mine.image is None
    assert mine.priority_label == "সাধারণ"
    assert "details_content" not in mine.model_dump()
    assert detail.details_content == "<p>From 01:00.</p>"
