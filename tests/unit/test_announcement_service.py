"""The rules of announcements, with the repositories faked.

An announcement needs an audience and a whole button; once active it needs
what it shows. Activating one switches off whatever held its placement for
any of the same audience. Text is written in the request language, the
columns holding the default language's, and emptying a field empties it in
every language. The website gets one announcement per placement: guests the
guests' ones, a signed-in account its highest role's.
"""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.core.constants import Language
from app.core.exceptions import (
    ConflictException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message, reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.announcements.constants import announcement_label_key
from app.modules.announcements.models.announcement import (
    Announcement,
    AnnouncementRole,
)
from app.modules.announcements.repositories.announcement import shown_to
from app.modules.announcements.schemas.announcement import (
    AnnouncementCreate,
    AnnouncementUpdate,
)
from app.modules.announcements.services import announcement as module
from app.modules.announcements.services.announcement import (
    AnnouncementService,
    check_announcement,
)
from app.modules.media.constants import MediaType
from tests.unit.factories import make_media, make_role, make_user
from tests.unit.helpers import raises_message

ADMIN = make_role("admin", level=90)
CUSTOMER = make_role("customer", level=10)
SUPPORT = make_role("support", level=60)
KNOWN_ROLES = [ADMIN, CUSTOMER, SUPPORT]
AUTHOR = make_user(ADMIN)


def make_announcement(roles: list | None = None, **values) -> Announcement:
    defaults = {
        "id": uuid.uuid4(),
        "title": "Spring offer",
        "placement": "header",
        "content_type": "text",
        "content": "Twenty percent off.",
        "image_media_id": None,
        "image_link": None,
        "button_text": None,
        "button_link": None,
        "is_dismissible": True,
        "for_guests": True,
        "is_active": False,
        "activated_at": None,
        "updated_at": datetime(2026, 12, 1, tzinfo=UTC),
        "deleted_at": None,
    }
    announcement = Announcement(**{**defaults, **values})
    if "audience_roles" not in values:
        announcement.audience_roles = [
            AnnouncementRole(role_id=role.id, role=role) for role in roles or []
        ]
    return announcement


def values(**overrides) -> dict:
    """The announcement as `check_announcement` reads it."""
    return {
        "for_guests": True,
        "button_text": None,
        "button_link": None,
        "is_active": False,
        "content_type": "text",
        "content": None,
        "image_media_id": None,
        **overrides,
    }


def create(**fields) -> AnnouncementCreate:
    return AnnouncementCreate.model_validate(
        {
            "title": "Spring offer",
            "placement": "header",
            "content": "Twenty percent off.",
            "for_guests": True,
            **fields,
        }
    )


def update(**fields) -> AnnouncementUpdate:
    return AnnouncementUpdate.model_validate(fields)


def _apply(row, **changes):
    for name, value in changes.items():
        setattr(row, name, value)
    return row


def written_labels(service) -> dict:
    """Every label written, by language."""
    labels: dict = {}
    for call in service.labels.write.call_args_list:
        labels.setdefault(call.args[0], {}).update(call.args[1])
    return labels


def _known(filters) -> list:
    wanted = set(filters[0].value)
    return [role for role in KNOWN_ROLES if role.id in wanted]


@pytest.fixture
def rows() -> dict:
    return {}


@pytest.fixture
def stored(rows) -> Announcement:
    announcement = make_announcement()
    rows[announcement.id] = announcement
    return announcement


@pytest.fixture
def service(rows, stored) -> AnnouncementService:
    service = AnnouncementService(AsyncMock())
    service.repository = AsyncMock()
    service.roles = AsyncMock()
    service.activity = AsyncMock()
    service.picker = AsyncMock()
    service.labels = MagicMock(
        write=AsyncMock(), remove_prefix=AsyncMock(), publish=MagicMock()
    )

    def _create(**fields):
        row = make_announcement(**fields)
        rows[row.id] = row
        return row

    service.repository.create.side_effect = _create
    service.repository.get_or_raise.return_value = stored
    service.repository.update.side_effect = _apply
    service.repository.soft_delete.side_effect = lambda row: _apply(
        row, deleted_at=datetime.now(UTC)
    )
    service.repository.restore.side_effect = lambda row: _apply(row, deleted_at=None)
    service.repository.reload.side_effect = lambda row_id: rows[row_id]
    service.repository.active_overlapping.return_value = []
    service.roles.list.side_effect = lambda filters: _known(filters)
    service.picker.pick_one.side_effect = lambda media_id, **_: make_media(id=media_id)
    return service


@pytest.fixture
def in_bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


# -- What an announcement must be -------------------------------------------


def test_an_announcement_needs_an_audience() -> None:
    with raises_message(ValidationException, "announcements.invalid") as _:
        check_announcement(values(for_guests=False), [])


def test_the_audience_problem_is_reported_against_role_ids() -> None:
    with pytest.raises(ValidationException) as caught:
        check_announcement(values(for_guests=False), [])

    assert [error.field for error in caught.value.errors] == ["role_ids"]


def test_guests_or_a_role_are_each_an_audience() -> None:
    check_announcement(values(for_guests=True), [])
    check_announcement(values(for_guests=False), [CUSTOMER])


@pytest.mark.parametrize(
    ("button", "field"),
    [
        ({"button_text": "Go"}, "button_link"),
        ({"button_link": "/offers"}, "button_text"),
    ],
)
def test_a_button_needs_both_halves(button: dict, field: str) -> None:
    with pytest.raises(ValidationException) as caught:
        check_announcement(values(**button), [])

    assert [error.field for error in caught.value.errors] == [field]


def test_an_inactive_announcement_may_show_nothing_yet() -> None:
    check_announcement(values(content_type="image"), [])
    check_announcement(values(content_type="text"), [])


@pytest.mark.parametrize(
    ("content_type", "field"),
    [("text", "content"), ("image", "image_media_id")],
)
def test_an_active_announcement_needs_what_it_shows(
    content_type: str, field: str
) -> None:
    with pytest.raises(ValidationException) as caught:
        check_announcement(values(is_active=True, content_type=content_type), [])

    assert [error.field for error in caught.value.errors] == [field]


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(ValidationException) as caught:
        check_announcement(
            values(for_guests=False, button_text="Go", is_active=True), []
        )

    assert [error.field for error in caught.value.errors] == [
        "role_ids",
        "button_link",
        "content",
    ]
    assert all(error.message for error in caught.value.errors)


# -- Reads ------------------------------------------------------------------


async def test_the_list_filters_on_what_is_asked(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_announcements(
        MagicMock(),
        placement=module.AnnouncementPlacement.POPUP,
        content_type=module.AnnouncementContentType.IMAGE,
        is_active=True,
        for_guests=False,
        include_deleted=True,
    )

    kwargs = service.repository.paginate.call_args.kwargs
    assert [(f.field, f.value) for f in kwargs["filters"]] == [
        ("placement", "popup"),
        ("content_type", "image"),
        ("is_active", True),
        ("for_guests", False),
    ]
    assert kwargs["include_deleted"] is True


async def test_the_list_without_filters_filters_nothing(service) -> None:
    service.repository.paginate.return_value = ([], 0)

    await service.list_announcements(MagicMock())

    assert service.repository.paginate.call_args.kwargs["filters"] == []


async def test_a_guest_gets_the_announcements_for_guests(service) -> None:
    header = make_announcement(placement="header", is_active=True)
    popup = make_announcement(placement="popup", is_active=True)
    service.repository.active_for.return_value = [header, popup]

    current = await service.current_for(None)

    service.repository.active_for.assert_awaited_once_with(for_guests=True, role_ids=[])
    assert current == {"header": header, "popup": popup}


async def test_a_signed_in_account_gets_its_roles_announcements_only(
    service,
) -> None:
    service.repository.active_for.return_value = []

    await service.current_for(make_user(CUSTOMER))

    kwargs = service.repository.active_for.call_args.kwargs
    assert kwargs["for_guests"] is False
    assert list(kwargs["role_ids"]) == [CUSTOMER.id]


async def test_the_highest_role_wins_a_placement(service) -> None:
    for_support = make_announcement(
        [SUPPORT],
        for_guests=False,
        is_active=True,
        activated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    for_customers = make_announcement(
        [CUSTOMER],
        for_guests=False,
        is_active=True,
        activated_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    service.repository.active_for.return_value = [for_support, for_customers]

    current = await service.current_for(make_user(CUSTOMER, SUPPORT))

    assert current == {"header": for_support}


async def test_between_equals_the_latest_activation_wins(service) -> None:
    earlier = make_announcement(
        [CUSTOMER],
        for_guests=False,
        activated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    later = make_announcement(
        [CUSTOMER],
        for_guests=False,
        activated_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    service.repository.active_for.return_value = [later, earlier]

    current = await service.current_for(make_user(CUSTOMER))

    assert current == {"header": later}


# -- Creating ---------------------------------------------------------------


async def test_an_announcement_is_written_labelled_and_logged(service) -> None:
    announcement = await service.create(
        create(button_text="Shop", button_link="/offers"), actor=AUTHOR
    )

    fields = service.repository.create.call_args.kwargs
    assert fields["created_by"] == fields["updated_by"] == AUTHOR.id
    assert fields["placement"] == "header"
    assert fields["is_active"] is False
    assert "activated_at" not in fields
    assert written_labels(service) == {
        Language.EN: {
            announcement_label_key(announcement.id, "title"): "Spring offer",
            announcement_label_key(announcement.id, "content"): "Twenty percent off.",
            announcement_label_key(announcement.id, "button_text"): "Shop",
        }
    }
    action = service.activity.record.call_args.args[0]
    description = service.activity.record.call_args.kwargs["description"]
    assert action is ActivityAction.CREATE
    assert description.key == "activity.announcements.created"
    service.session.commit.assert_awaited_once()
    service.labels.publish.assert_called_once()
    service.repository.lock_placement.assert_not_awaited()


async def test_an_announcement_written_in_bengali_is_labelled_in_bengali(
    service, in_bengali
) -> None:
    announcement = await service.create(create(title="বসন্তের অফার"))

    labels = written_labels(service)
    assert list(labels) == [Language.BN]
    assert labels[Language.BN][announcement_label_key(announcement.id)] == (
        "বসন্তের অফার"
    )


async def test_the_audience_is_saved_with_the_roles(service) -> None:
    announcement = await service.create(
        create(for_guests=False, role_ids=[str(CUSTOMER.id), str(SUPPORT.id)])
    )

    assert announcement.role_ids == [SUPPORT.id, CUSTOMER.id]
    logged = service.activity.record.call_args.kwargs["new_values"]
    assert logged["role_ids"] == [str(CUSTOMER.id), str(SUPPORT.id)]


async def test_an_unknown_role_is_refused_before_anything_is_written(
    service,
) -> None:
    unknown = uuid.uuid4()

    with pytest.raises(ValidationException) as caught:
        await service.create(create(role_ids=[str(CUSTOMER.id), str(unknown)]))

    assert caught.value.text.key == "announcements.unknown_roles"
    assert [error.field for error in caught.value.errors] == ["role_ids.1"]
    service.repository.create.assert_not_awaited()


async def test_the_image_is_picked_from_the_library_as_an_image(service) -> None:
    media_id = uuid.uuid4()

    await service.create(create(content_type="image", image_media_id=str(media_id)))

    service.picker.pick_one.assert_awaited_once_with(
        media_id, actor=None, accept=frozenset({MediaType.IMAGE})
    )


async def test_creating_it_active_takes_the_placement(service) -> None:
    holder = make_announcement(is_active=True, title="Old offer")
    service.repository.active_overlapping.return_value = [holder]

    announcement = await service.create(create(is_active=True))

    assert announcement.activated_at is not None
    service.repository.lock_placement.assert_awaited_once_with("header")
    kwargs = service.repository.active_overlapping.call_args.kwargs
    assert kwargs == {
        "for_guests": True,
        "role_ids": [],
        "exclude_id": announcement.id,
    }
    assert holder.is_active is False
    replaced = service.activity.record.call_args_list[0]
    assert replaced.args[0] is ActivityAction.UNPUBLISH
    assert replaced.kwargs["description"].key == "activity.announcements.replaced"
    assert replaced.kwargs["entity"] is holder


async def test_creating_it_active_without_content_is_refused(service) -> None:
    with raises_message(ValidationException, "announcements.invalid"):
        await service.create(create(is_active=True, content=None))

    service.repository.create.assert_not_awaited()


# -- Updating ---------------------------------------------------------------


async def test_an_update_that_changes_nothing_writes_nothing(service, stored) -> None:
    result = await service.update(
        stored.id, update(title="Spring offer", placement="header")
    )

    assert result is stored
    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_null_leaves_the_required_fields_alone(service, stored) -> None:
    await service.update(
        stored.id, update(title=None, placement=None, is_active=None, role_ids=None)
    )

    service.repository.update.assert_not_awaited()


async def test_an_edit_in_the_default_language_writes_the_column_too(
    service, stored
) -> None:
    await service.update(stored.id, update(title="Summer offer"), actor=AUTHOR)

    assert stored.title == "Summer offer"
    assert stored.updated_by == AUTHOR.id
    assert written_labels(service) == {
        Language.EN: {announcement_label_key(stored.id): "Summer offer"}
    }
    logged = service.activity.record.call_args.kwargs
    assert logged["old_values"] == {"title": "Spring offer"}
    assert logged["new_values"] == {"title": "Summer offer"}
    assert logged["description"].key == "activity.announcements.updated"
    service.labels.publish.assert_called_once()


async def test_an_edit_in_another_language_leaves_the_column(
    service, stored, in_bengali
) -> None:
    await service.update(stored.id, update(title="বসন্তের অফার"))

    assert stored.title == "Spring offer"
    assert written_labels(service) == {
        Language.BN: {announcement_label_key(stored.id): "বসন্তের অফার"}
    }


async def test_text_first_written_in_another_language_fills_an_empty_column(
    service, stored, in_bengali
) -> None:
    await service.update(stored.id, update(button_text="কিনুন", button_link="/shop"))

    assert stored.button_text == "কিনুন"
    assert stored.button_link == "/shop"


async def test_emptying_a_field_empties_it_in_every_language(service, stored) -> None:
    stored.button_text, stored.button_link = "Shop", "/offers"

    await service.update(stored.id, update(button_text=None, button_link=None))

    assert stored.button_text is None
    assert stored.button_link is None
    service.labels.remove_prefix.assert_awaited_once_with(
        announcement_label_key(stored.id, "button_text")
    )
    service.labels.write.assert_not_awaited()


async def test_an_update_is_checked_as_the_announcement_would_be(
    service, stored
) -> None:
    with raises_message(ValidationException, "announcements.invalid"):
        await service.update(stored.id, update(button_text="Shop"))

    service.repository.update.assert_not_awaited()


async def test_taking_every_audience_away_is_refused(service, stored) -> None:
    with pytest.raises(ValidationException) as caught:
        await service.update(stored.id, update(for_guests=False))

    assert [error.field for error in caught.value.errors] == ["role_ids"]


async def test_role_ids_replace_the_audience(service, stored) -> None:
    stored.audience_roles = [AnnouncementRole(role_id=CUSTOMER.id, role=CUSTOMER)]

    await service.update(stored.id, update(role_ids=[str(SUPPORT.id)]))

    assert stored.role_ids == [SUPPORT.id]
    logged = service.activity.record.call_args.kwargs
    assert logged["old_values"] == {"role_ids": [str(CUSTOMER.id)]}
    assert logged["new_values"] == {"role_ids": [str(SUPPORT.id)]}


async def test_the_same_roles_again_are_no_change(service, stored) -> None:
    stored.audience_roles = [AnnouncementRole(role_id=CUSTOMER.id, role=CUSTOMER)]

    await service.update(stored.id, update(role_ids=[str(CUSTOMER.id)]))

    service.repository.update.assert_not_awaited()


async def test_switching_it_on_by_update_stamps_and_takes_the_placement(
    service, stored
) -> None:
    await service.update(stored.id, update(is_active=True))

    assert stored.is_active is True
    assert stored.activated_at is not None
    service.repository.active_overlapping.assert_awaited_once()


async def test_moving_an_active_one_takes_the_new_placement(service, stored) -> None:
    activated = datetime(2026, 1, 1, tzinfo=UTC)
    stored.is_active, stored.activated_at = True, activated

    await service.update(stored.id, update(placement="footer"))

    assert stored.activated_at == activated
    service.repository.lock_placement.assert_awaited_once_with("footer")


async def test_switching_it_off_by_update_replaces_nothing(service, stored) -> None:
    stored.is_active = True

    await service.update(stored.id, update(is_active=False))

    assert stored.is_active is False
    service.repository.active_overlapping.assert_not_awaited()


async def test_a_new_image_is_picked_from_the_library(service, stored) -> None:
    media_id = uuid.uuid4()

    await service.update(stored.id, update(image_media_id=str(media_id)))

    assert stored.image_media_id == media_id
    service.picker.pick_one.assert_awaited_once()


# -- Switching on and off ---------------------------------------------------


async def test_activating_an_active_one_is_refused(service, stored) -> None:
    stored.is_active = True

    with raises_message(ConflictException, "announcements.already_active"):
        await service.activate(stored.id)


async def test_activating_checks_what_it_shows(service, stored) -> None:
    stored.content = None

    with raises_message(ValidationException, "announcements.invalid"):
        await service.activate(stored.id)

    service.repository.update.assert_not_awaited()


async def test_activating_switches_on_and_takes_the_placement(service, stored) -> None:
    await service.activate(stored.id, actor=AUTHOR)

    assert stored.is_active is True
    assert stored.activated_at is not None
    service.repository.lock_placement.assert_awaited_once_with("header")
    action = service.activity.record.call_args.args[0]
    assert action is ActivityAction.PUBLISH
    service.session.commit.assert_awaited_once()


async def test_deactivating_an_inactive_one_is_refused(service, stored) -> None:
    with raises_message(ConflictException, "announcements.not_active"):
        await service.deactivate(stored.id)


async def test_deactivating_switches_off(service, stored) -> None:
    stored.is_active = True

    await service.deactivate(stored.id)

    assert stored.is_active is False
    assert service.activity.record.call_args.args[0] is ActivityAction.UNPUBLISH


# -- The image --------------------------------------------------------------


async def test_choosing_the_image_it_has_changes_nothing(service, stored) -> None:
    stored.image_media_id = uuid.uuid4()

    await service.choose_image(stored.id, stored.image_media_id)

    service.picker.pick_one.assert_not_awaited()
    service.repository.update.assert_not_awaited()


async def test_choosing_an_image_records_the_change(service, stored) -> None:
    previous, chosen = uuid.uuid4(), uuid.uuid4()
    stored.image_media_id = previous

    await service.choose_image(stored.id, chosen, actor=AUTHOR)

    assert stored.image_media_id == chosen
    logged = service.activity.record.call_args.kwargs
    assert logged["description"].key == "activity.announcements.image_updated"
    assert logged["old_values"] == {"image_media_id": str(previous)}
    assert logged["new_values"] == {"image_media_id": str(chosen)}


async def test_clearing_no_image_changes_nothing(service, stored) -> None:
    await service.clear_image(stored.id)

    service.repository.update.assert_not_awaited()


async def test_an_active_image_announcement_keeps_its_image(service, stored) -> None:
    stored.is_active, stored.content_type = True, "image"
    stored.image_media_id = uuid.uuid4()

    with raises_message(ConflictException, "announcements.image_in_use"):
        await service.clear_image(stored.id)


async def test_an_active_text_announcement_lets_its_image_go(service, stored) -> None:
    previous = uuid.uuid4()
    stored.is_active, stored.image_media_id = True, previous

    await service.clear_image(stored.id)

    assert stored.image_media_id is None
    logged = service.activity.record.call_args.kwargs
    assert logged["old_values"] == {"image_media_id": str(previous)}


@pytest.fixture
def media(monkeypatch) -> MagicMock:
    """The media service an upload goes through."""
    instance = MagicMock(
        add_upload=AsyncMock(return_value=make_media()),
        discard_pending=AsyncMock(),
        publish=MagicMock(),
    )
    monkeypatch.setattr(module, "MediaService", MagicMock(return_value=instance))
    return instance


async def test_an_uploaded_image_becomes_the_announcements(
    service, stored, media
) -> None:
    await service.set_image(stored.id, MagicMock(), MagicMock(), actor=AUTHOR)

    assert stored.image_media_id == media.add_upload.return_value.id
    assert media.add_upload.call_args.kwargs["accept"] == frozenset({MediaType.IMAGE})
    media.publish.assert_called_once()
    media.discard_pending.assert_not_awaited()


async def test_a_failed_upload_save_discards_the_file(service, stored, media) -> None:
    service.session.commit.side_effect = RuntimeError("database gone")

    with pytest.raises(RuntimeError):
        await service.set_image(stored.id, MagicMock(), MagicMock())

    media.discard_pending.assert_awaited_once()
    media.publish.assert_not_called()


# -- Delete and restore -----------------------------------------------------


async def test_a_deleted_announcement_is_switched_off(service, stored) -> None:
    stored.is_active = True

    await service.delete(stored.id, actor=AUTHOR)

    assert stored.is_active is False
    assert stored.deleted_at is not None
    logged = service.activity.record.call_args
    assert logged.args[0] is ActivityAction.DELETE
    assert logged.kwargs["old_values"]["is_active"] is True
    service.labels.remove_prefix.assert_not_awaited()


async def test_a_restore_lets_go_of_an_image_trashed_meanwhile(service, stored) -> None:
    trashed = make_media(deleted_at=datetime.now(UTC) - timedelta(days=1))
    stored.image_media_id, stored.image_media = trashed.id, trashed
    stored.deleted_at = datetime.now(UTC)

    restored = await service.restore(stored.id)

    assert restored.deleted_at is None
    assert restored.image_media_id is None
    assert service.activity.record.call_args.args[0] is ActivityAction.RESTORE


async def test_a_restore_keeps_a_live_image(service, stored) -> None:
    image = make_media()
    stored.image_media_id, stored.image_media = image.id, image
    stored.deleted_at = datetime.now(UTC)

    restored = await service.restore(stored.id)

    assert restored.image_media_id == image.id


async def test_an_unknown_announcement_is_not_found(service) -> None:
    service.repository.get_or_raise.side_effect = NotFoundException("announcement")

    with pytest.raises(NotFoundException):
        await service.activate(uuid.uuid4())


# -- The audience -----------------------------------------------------------


def test_the_audience_is_highest_role_first_without_deleted_roles() -> None:
    gone = make_role("gone", level=95)
    gone.deleted_at = datetime.now(UTC)
    announcement = make_announcement([CUSTOMER, gone, ADMIN])

    assert announcement.roles == [ADMIN, CUSTOMER]
    assert announcement.role_ids == [ADMIN.id, CUSTOMER.id]


def test_setting_the_roles_keeps_the_rows_already_there() -> None:
    announcement = make_announcement([CUSTOMER, SUPPORT])
    kept = announcement.audience_roles[0]

    AnnouncementService._set_roles(announcement, [CUSTOMER, ADMIN])

    assert announcement.audience_roles[0] is kept
    assert {item.role_id for item in announcement.audience_roles} == {
        CUSTOMER.id,
        ADMIN.id,
    }


def _sql(clause) -> str:
    return str(
        clause.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def test_an_empty_audience_matches_nothing() -> None:
    assert _sql(shown_to(False, [])) == "false"


def test_an_audience_matches_guests_or_its_roles() -> None:
    sql = _sql(shown_to(True, [CUSTOMER.id]))

    assert "announcements.for_guests IS true" in sql
    assert "announcement_roles.role_id IN" in sql


def test_activity_names_the_announcement_by_its_label() -> None:
    announcement = make_announcement()

    label = module.announcement_label(announcement)

    assert isinstance(label, Message)
    assert label.key == announcement_label_key(announcement.id)
