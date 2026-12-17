"""The rules of settings, with the repositories faked.

A value is checked against its type and saved only when it changes; a
translatable one is written per language; a secret is masked everywhere it
leaves the application, the activity log included; a form saves all or
nothing; and a shipped setting cannot be deleted.
"""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.constants import Language
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.i18n import reset_language, set_current_language
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.menus.constants import MENU_CATEGORY_TYPE_ID
from app.modules.settings.constants import SECRET_MASK, SettingType, group_sort_key
from app.modules.settings.models.setting import Setting
from app.modules.settings.repositories.setting import in_display_order
from app.modules.settings.schemas.setting import (
    SettingBulkUpdate,
    SettingCreate,
    SettingPublicRead,
    SettingRead,
    SettingReorder,
    SettingValueUpdate,
    public_settings_by_group,
    public_value,
)
from app.modules.settings.services.setting import SettingService
from app.shared.services.activity_log_service import REDACTED
from tests.unit.factories import make_media
from tests.unit.helpers import raises_message


def make_setting(**values) -> Setting:
    return Setting(
        id=values.pop("id", uuid.uuid4()),
        key=values.pop("key", "qa_setting"),
        value=values.pop("value", None),
        value_type=values.pop("value_type", SettingType.STRING.value),
        group=values.pop("group", "general"),
        sort_order=values.pop("sort_order", 0),
        label=values.pop("label", "QA setting"),
        description=values.pop("description", None),
        is_secret=values.pop("is_secret", False),
        is_system=values.pop("is_system", False),
        is_public=values.pop("is_public", False),
        is_translatable=values.pop("is_translatable", False),
        media_file_id=values.pop("media_file_id", None),
        updated_at=values.pop("updated_at", datetime.now(UTC)),
        **values,
    )


def _apply(row, **values):
    for name, value in values.items():
        setattr(row, name, value)
    return row


@pytest.fixture
def bengali():
    token = set_current_language(Language.BN)
    yield
    reset_language(token)


@pytest.fixture
def service() -> SettingService:
    service = SettingService(AsyncMock())
    service.repository = AsyncMock()
    service.activity = AsyncMock()
    service.picker = AsyncMock()
    service.categories = AsyncMock()
    service.category_types = AsyncMock()
    service.labels = MagicMock()
    service.labels.write = AsyncMock()
    service.labels.remove_prefix = AsyncMock()
    service.repository.update.side_effect = _apply
    service.repository.reload.side_effect = lambda setting: setting
    service.repository.create.side_effect = lambda **values: make_setting(**values)
    return service


def _found(service: SettingService, *settings: Setting) -> None:
    by_key = {setting.key: setting for setting in settings}
    service.repository.get_by_key.side_effect = by_key.get
    service.repository.get_many.side_effect = lambda keys: {
        key: by_key[key] for key in keys if key in by_key
    }


# -- Reads ----------------------------------------------------------------------


async def test_an_unknown_key_is_not_found(service) -> None:
    _found(service)

    with pytest.raises(NotFoundException):
        await service.get("qa_missing")


async def test_an_empty_group_is_not_found(service) -> None:
    service.repository.list_group.return_value = []
    service.repository.list_public.return_value = []

    with raises_message(NotFoundException, "settings.unknown_group"):
        await service.list_group("qa_nothing")
    with raises_message(NotFoundException, "settings.unknown_group"):
        await service.list_public_group("qa_nothing")


def test_built_in_groups_come_first_then_the_rest_by_name() -> None:
    rows = [
        make_setting(key="b", group="qa_zeta"),
        make_setting(key="a", group="qa_alpha"),
        make_setting(key="c", group="footer", sort_order=1),
        make_setting(key="d", group="footer", sort_order=0),
        make_setting(key="e", group="general", sort_order=5),
    ]

    assert [row.key for row in in_display_order(rows)] == ["e", "d", "c", "a", "b"]
    assert group_sort_key("general") < group_sort_key("appearance")


# -- One value ------------------------------------------------------------------


async def test_a_value_is_saved_and_logged(service) -> None:
    setting = make_setting(value_type="integer", value="1")
    _found(service, setting)

    saved = await service.set(setting.key, " 12 ")

    assert saved.value == "12"
    record = service.activity.record.await_args
    assert record.args[0] is ActivityAction.UPDATE
    assert record.kwargs["old_values"] == {setting.key: "1"}
    assert record.kwargs["new_values"] == {setting.key: "12"}
    service.session.commit.assert_awaited_once()


async def test_the_same_value_changes_nothing(service) -> None:
    setting = make_setting(value_type="boolean", value="true")
    _found(service, setting)

    await service.set(setting.key, "YES")

    service.repository.update.assert_not_awaited()
    service.activity.record.assert_not_awaited()


@pytest.mark.parametrize(
    "setting",
    [
        make_setting(is_secret=True, value="old"),
        # Named like a credential, though nobody ticked the box.
        make_setting(key="qa_stripe_secret", value="old"),
    ],
)
async def test_a_secret_is_redacted_in_the_log(service, setting) -> None:
    _found(service, setting)

    await service.set(setting.key, "new-credential")

    record = service.activity.record.await_args.kwargs
    assert record["old_values"] == {setting.key: REDACTED}
    assert record["new_values"] == {setting.key: REDACTED}


async def test_a_translatable_value_in_another_language_is_a_label(
    service, bengali
) -> None:
    setting = make_setting(key="site_name", value="My Website", is_translatable=True)
    _found(service, setting)

    await service.set(setting.key, "আমার সাইট")

    service.repository.update.assert_not_awaited()
    service.labels.write.assert_awaited_once_with(
        Language.BN, {"labels.setting.site_name.value": "আমার সাইট"}
    )
    assert setting.value == "My Website"


async def test_a_translatable_value_in_the_default_language_is_both(service) -> None:
    setting = make_setting(key="site_name", value="My Website", is_translatable=True)
    _found(service, setting)

    await service.set(setting.key, "Our Website")

    assert setting.value == "Our Website"
    service.labels.write.assert_awaited_once_with(
        Language.EN, {"labels.setting.site_name.value": "Our Website"}
    )


async def test_a_type_this_build_does_not_know_is_kept_as_sent(service) -> None:
    setting = make_setting(value_type="uuid")
    _found(service, setting)

    saved = await service.set(setting.key, "  anything  ")

    assert saved.value == "anything"


# -- Images and navigations -----------------------------------------------------


async def test_an_image_takes_a_library_file_by_id(service) -> None:
    setting = make_setting(value_type="image")
    _found(service, setting)
    media_id = uuid.uuid4()

    saved = await service.set(setting.key, str(media_id))

    assert saved.media_file_id == media_id
    service.picker.pick_one.assert_awaited_once()
    assert service.picker.pick_one.await_args.args == (media_id,)


async def test_an_unchanged_image_is_not_picked_again(service) -> None:
    media_id = uuid.uuid4()
    setting = make_setting(value_type="image", media_file_id=media_id)
    _found(service, setting)

    await service.set(setting.key, str(media_id))
    cleared = await service.set(setting.key, None)

    service.picker.pick_one.assert_not_awaited()
    assert cleared.media_file_id is None


async def test_an_image_needs_a_file_id(service) -> None:
    setting = make_setting(value_type="image")
    _found(service, setting)

    with raises_message(BadRequestException, "settings.expects_media_id"):
        await service.set(setting.key, "logo.png")


async def test_only_an_image_setting_takes_an_upload(service) -> None:
    setting = make_setting()
    _found(service, setting)

    with raises_message(BadRequestException, "settings.not_an_image"):
        await service.set_image(setting.key, MagicMock(), MagicMock())


async def test_a_failed_upload_leaves_no_file_behind(service) -> None:
    setting = make_setting(value_type="image")
    _found(service, setting)
    media = MagicMock()
    media.add_upload = AsyncMock(side_effect=BadRequestException())
    media.discard_pending = AsyncMock()

    with (
        patch("app.modules.settings.services.setting.MediaService", return_value=media),
        pytest.raises(BadRequestException),
    ):
        await service.set_image(setting.key, MagicMock(), MagicMock())

    media.discard_pending.assert_awaited_once()
    service.session.commit.assert_not_awaited()


def _menu_taxonomy(service: SettingService, category: Category | None) -> None:
    service.category_types.get.return_value = None
    service.category_types.get_by_slug.return_value = CategoryType(
        id=MENU_CATEGORY_TYPE_ID, slug="menu-type", name="Menu Category"
    )
    service.categories.get_by_slug.return_value = category


@pytest.mark.parametrize(
    "category",
    [
        None,
        Category(slug="main", category_type_id=uuid.uuid4(), status="active"),
        Category(
            slug="main", category_type_id=MENU_CATEGORY_TYPE_ID, status="inactive"
        ),
    ],
)
async def test_a_navigation_must_be_an_active_menu_category(service, category) -> None:
    setting = make_setting(value_type="menu")
    _found(service, setting)
    _menu_taxonomy(service, category)

    with raises_message(BadRequestException, "settings.unknown_menu"):
        await service.set(setting.key, "main")


async def test_a_menu_category_is_a_navigation(service) -> None:
    setting = make_setting(value_type="menu")
    _found(service, setting)
    _menu_taxonomy(
        service,
        Category(slug="main", category_type_id=MENU_CATEGORY_TYPE_ID, status="active"),
    )

    saved = await service.set(setting.key, "main")

    assert saved.value == "main"


# -- A form ---------------------------------------------------------------------


async def test_an_unknown_key_refuses_the_whole_form(service) -> None:
    setting = make_setting(value="Before")
    _found(service, setting)

    with raises_message(NotFoundException, "settings.unknown_keys"):
        await service.set_many({setting.key: "After", "qa_unknown": "x"})

    service.repository.update.assert_not_awaited()


async def test_one_bad_value_refuses_the_whole_form(service) -> None:
    text = make_setting(key="qa_text", value="Before")
    number = make_setting(key="qa_number", value_type="integer")
    _found(service, text, number)

    with raises_message(BadRequestException, "settings.expects_integer"):
        await service.set_many({"qa_text": "After", "qa_number": "seven"})

    service.repository.update.assert_not_awaited()
    assert text.value == "Before"


async def test_a_form_is_one_entry_naming_what_changed(service) -> None:
    text = make_setting(key="qa_text", value="Before")
    flag = make_setting(key="qa_flag", value_type="boolean", value="true")
    _found(service, text, flag)

    saved = await service.set_many({"qa_text": "After", "qa_flag": "true"})

    assert [setting.key for setting in saved] == ["qa_flag", "qa_text"]
    record = service.activity.record.await_args.kwargs
    assert record["new_values"] == {"qa_text": "After"}
    assert len(record["description"].params["settings"]) == 1


async def test_an_unchanged_form_writes_nothing(service) -> None:
    text = make_setting(value="Same")
    _found(service, text)

    await service.set_many({text.key: "Same"})

    service.activity.record.assert_not_awaited()
    service.session.commit.assert_not_awaited()


# -- Visibility and order -------------------------------------------------------


async def test_a_secret_cannot_be_made_public(service) -> None:
    setting = make_setting(is_secret=True)
    _found(service, setting)

    with raises_message(BadRequestException, "settings.secret_cannot_be_public"):
        await service.set_public(setting.key, True)


async def test_visibility_is_logged_when_it_changes(service) -> None:
    setting = make_setting()
    _found(service, setting)

    await service.set_public(setting.key, False)
    service.activity.record.assert_not_awaited()
    made = await service.set_public(setting.key, True)

    assert made.is_public is True
    description = service.activity.record.await_args.kwargs["description"]
    assert description.key == "activity.settings.made_public"


async def test_a_reorder_names_every_setting_of_the_group(service) -> None:
    first = make_setting(key="qa_a", sort_order=0)
    second = make_setting(key="qa_b", sort_order=1)
    service.repository.list_group.return_value = [first, second]

    with raises_message(BadRequestException, "settings.reorder_mismatch"):
        await service.reorder("qa_group", ["qa_a"])
    unchanged = await service.reorder("qa_group", ["qa_a", "qa_b"])
    service.activity.record.assert_not_awaited()
    ordered = await service.reorder("qa_group", ["qa_b", "qa_a"])

    assert [s.key for s in unchanged] == ["qa_a", "qa_b"]
    assert [(s.key, s.sort_order) for s in ordered] == [("qa_b", 0), ("qa_a", 1)]
    service.activity.record.assert_awaited_once()


async def test_an_empty_group_cannot_be_reordered(service) -> None:
    service.repository.list_group.return_value = []

    with raises_message(NotFoundException, "settings.unknown_group"):
        await service.reorder("qa_nothing", ["qa_a"])


# -- Definitions ----------------------------------------------------------------


async def test_a_key_can_be_taken_once(service) -> None:
    service.repository.key_exists.return_value = True

    with raises_message(ConflictException, "settings.key_taken"):
        await service.create(SettingCreate(key="qa_taken", label="Taken"))


async def test_a_new_setting_writes_its_labels_and_masks_a_secret(service) -> None:
    service.repository.key_exists.return_value = False
    service.repository.next_sort_order.return_value = 3

    created = await service.create(
        SettingCreate(
            key="qa_api",
            label="API key",
            description="From the provider.",
            value="abc123",
            is_secret=True,
        )
    )

    assert (created.value, created.sort_order, created.is_system) == (
        "abc123",
        3,
        False,
    )
    service.labels.write.assert_awaited_once_with(
        Language.EN,
        {
            "labels.setting.qa_api.label": "API key",
            "labels.setting.qa_api.description": "From the provider.",
        },
    )
    record = service.activity.record.await_args
    assert record.args[0] is ActivityAction.CREATE
    assert record.kwargs["new_values"]["value"] == REDACTED
    assert "media_file_id" not in record.kwargs["new_values"]


async def test_a_translatable_setting_created_in_bengali_fills_its_column(
    service, bengali
) -> None:
    service.repository.key_exists.return_value = False
    service.repository.next_sort_order.return_value = 0

    created = await service.create(
        SettingCreate(
            key="qa_motto", label="মূলমন্ত্র", value="শিখি", is_translatable=True
        )
    )

    assert created.value == "শিখি"
    written = [call.args for call in service.labels.write.await_args_list]
    assert (Language.BN, {"labels.setting.qa_motto.value": "শিখি"}) in written


async def test_a_shipped_setting_cannot_be_deleted(service) -> None:
    setting = make_setting(key="site_name", is_system=True)
    _found(service, setting)

    with raises_message(ForbiddenException, "settings.system_undeletable"):
        await service.delete(setting.key)

    service.repository.delete.assert_not_awaited()


async def test_a_setting_goes_with_its_labels(service) -> None:
    setting = make_setting(key="qa_gone", value="x")
    _found(service, setting)

    await service.delete(setting.key)

    service.repository.delete.assert_awaited_once_with(setting)
    service.labels.remove_prefix.assert_awaited_once_with("labels.setting.qa_gone.")
    record = service.activity.record.await_args
    assert record.args[0] is ActivityAction.DELETE
    assert record.kwargs["old_values"]["value"] == "x"


# -- Schemas --------------------------------------------------------------------


def _error_type(error: ValidationError) -> str:
    return error.errors()[0]["type"]


def test_the_mask_is_never_saved_as_a_value() -> None:
    with pytest.raises(ValidationError) as one:
        SettingValueUpdate(value=SECRET_MASK)
    with pytest.raises(ValidationError) as many:
        SettingBulkUpdate(values={"qa_api": SECRET_MASK})

    assert _error_type(one.value) == _error_type(many.value) == "secret_placeholder"
    assert SettingBulkUpdate(values={"qa_flag": True}).values == {"qa_flag": "true"}


def test_a_key_is_listed_once_in_a_reorder() -> None:
    with pytest.raises(ValidationError) as caught:
        SettingReorder(keys=["qa_a", "qa_a"])

    assert _error_type(caught.value) == "keys_repeated"


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"key": "groups"}, "setting_key_reserved"),
        ({"is_secret": True, "value_type": "image"}, "secret_type"),
        ({"is_secret": True, "is_public": True}, "secret_public"),
        ({"is_secret": True, "is_translatable": True}, "secret_translatable"),
        ({"is_translatable": True, "value_type": "boolean"}, "type_not_translatable"),
        ({"label": "  "}, "name_blank"),
    ],
)
def test_an_inconsistent_definition_is_refused(fields: dict, error: str) -> None:
    payload = {"key": "qa_new", "label": "New", **fields}

    with pytest.raises(ValidationError) as caught:
        SettingCreate(**payload)

    assert _error_type(caught.value) == error


def test_a_blank_description_is_none() -> None:
    assert (
        SettingCreate(key="qa_new", label="New", description="  ").description is None
    )


def test_the_admin_sees_a_secret_masked_and_text_in_its_language(
    translations, bengali
) -> None:
    translations("labels.setting.qa_name.value", Language.BN, "নাম")
    translations("labels.setting.qa_name.label", Language.BN, "সাইটের নাম")
    secret = SettingRead.model_validate(make_setting(is_secret=True, value="abc"))
    unset = SettingRead.model_validate(make_setting(is_secret=True))
    named = SettingRead.model_validate(
        make_setting(key="qa_name", value="Name", is_translatable=True, group="qa_mine")
    )

    assert (secret.value, secret.is_set) == (SECRET_MASK, True)
    assert (unset.value, unset.is_set) == (None, False)
    assert (named.value, named.label) == ("নাম", "সাইটের নাম")
    assert named.group_label == "Qa mine"


def test_an_image_reads_as_its_file() -> None:
    media = make_media()
    setting = make_setting(value_type="image", media_file_id=media.id, media_file=media)

    admin = SettingRead.model_validate(setting)
    website = SettingPublicRead.model_validate(setting)

    assert admin.value == str(media.id)
    assert admin.media is not None and admin.media.id == media.id
    assert (website.value, website.is_set) == (media.url, True)
    assert website.media is not None and website.media.url == media.url


def test_the_website_gets_typed_values_grouped() -> None:
    rows = [
        make_setting(key="qa_flag", value_type="boolean", value="false"),
        make_setting(key="qa_count", value_type="integer", value="10", group="footer"),
        make_setting(key="qa_logo", value_type="image"),
    ]

    assert public_settings_by_group(rows) == {
        "general": {"qa_flag": False, "qa_logo": None},
        "footer": {"qa_count": 10},
    }
    assert SettingPublicRead.model_validate(rows[0]).is_set is True


def test_a_secret_is_masked_even_if_it_reaches_the_website() -> None:
    assert public_value(make_setting(is_secret=True, value="abc")) == SECRET_MASK
    assert public_value(make_setting(is_secret=True)) is None
