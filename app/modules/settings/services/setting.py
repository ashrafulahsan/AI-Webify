"""Business logic for settings.

Ported from bwin's `SettingService`. Values are checked against their type
on every write (`values.clean_value`), a form's save is all or nothing, and
a secret never leaves the application, not even into the activity log.

What changed on the way:

- **Text is translated.** A setting's label and description, and the value
  of a translatable one (the site name, the footer's text), live in the
  `translations` table under `labels.setting.<key>.*`. The row's columns
  hold the default language and change only when the edit is made in it.
- **Images are library files.** An `image` setting holds a media file's id
  in `media_file_id`, chosen in the library or uploaded into it from here,
  so the library knows the file is in use.
- **Navigations are checked.** A `menu` setting must name an active category
  of the Menu Category type.
"""

import logging
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.core.i18n import Message, get_current_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.categories.repositories.category_type import CategoryTypeRepository
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.menus.constants import MENU_CATEGORY_TYPE_ID, MENU_CATEGORY_TYPE_SLUG
from app.modules.settings.constants import (
    SettingType,
    setting_label_key,
    setting_label_prefix,
)
from app.modules.settings.labels import (
    current_value,
    group_label,
    setting_label,
    setting_name,
)
from app.modules.settings.models.setting import Setting
from app.modules.settings.repositories.setting import (
    SettingRepository,
    in_display_order,
)
from app.modules.settings.schemas.setting import SettingCreate
from app.modules.settings.values import clean_value, typed_value
from app.modules.translations.services.labels import LabelWriter
from app.shared.services.activity_log_service import (
    REDACTED,
    ActivityLogService,
    is_sensitive,
    snapshot,
)

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: What an image setting may hold.
IMAGE_TYPES = frozenset({MediaType.IMAGE})

#: Columns a snapshot leaves out: the value is logged on its own, masked.
VALUE_COLUMNS = ("value", "media_file_id")


@dataclass
class _Change:
    """What saving one value does, and the value before and after."""

    columns: dict[str, Any] = field(default_factory=dict)
    labels: dict[str, str | None] = field(default_factory=dict)
    old: str | None = None
    new: str | None = None


def _logged(setting: Setting, value: str | None) -> str | None:
    """A value as the activity log may hold it.

    Redacted when the setting is a secret, or merely named like one: a key
    called `stripe_secret` is masked even if nobody ticked the box.
    """
    if value is None:
        return None
    if setting.is_secret or is_sensitive(setting.key):
        return REDACTED
    return value


class SettingService:
    """Reads and writes settings. Every method that writes commits."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = SettingRepository(session)
        self.categories = CategoryRepository(session)
        self.category_types = CategoryTypeRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.SETTINGS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def list_all(self) -> list[Setting]:
        """Every setting, group by group."""
        return await self.repository.list_all()

    async def groups(self) -> list[tuple[str, int]]:
        """Every group with how many settings it holds."""
        return await self.repository.group_totals()

    async def list_group(self, group: str) -> list[Setting]:
        """One group's settings, refusing a group no setting belongs to.

        A group exists only while a row carries it, so an unknown name is a
        404 rather than an empty list: a typo should fail loudly.
        """
        settings = await self.repository.list_group(group)
        if not settings:
            raise NotFoundException(
                message=Message("settings.unknown_group", group=group)
            )
        return settings

    async def get(self, key: str) -> Setting:
        setting = await self.repository.get_by_key(key)
        if setting is None:
            raise NotFoundException("setting")
        return setting

    async def integer(self, key: str, default: int) -> int:
        """An integer setting's value for the application's own use.

        `default` when the setting is missing, blank, or no longer reads as
        a whole number: a setting edited away must not break the feature
        that reads it.
        """
        setting = await self.repository.get_by_key(key)
        value = typed_value(SettingType.INTEGER, setting.value) if setting else None
        return value if isinstance(value, int) else default

    async def text(self, key: str, default: str) -> str:
        """A text setting's value for the application's own use, trimmed.

        `default` when the setting is missing or blank, for the reason
        `integer` gives.
        """
        setting = await self.repository.get_by_key(key)
        value = (setting.value or "").strip() if setting else ""
        return value or default

    async def list_public(self) -> list[Setting]:
        """Every setting visitors may see."""
        return await self.repository.list_public()

    async def list_public_group(self, group: str) -> list[Setting]:
        """One group's public settings.

        A group with none is a 404, the same as a group that does not exist,
        so a visitor cannot tell the two apart.
        """
        settings = await self.repository.list_public(group)
        if not settings:
            raise NotFoundException(
                message=Message("settings.unknown_group", group=group)
            )
        return settings

    # -- Values ---------------------------------------------------------

    async def set(
        self, key: str, value: str | None, *, actor: "User | None" = None
    ) -> Setting:
        """Change one setting's value; the same value changes nothing."""
        setting = await self.get(key)
        change = await self._prepare(setting, value, actor=actor)
        if change is None:
            return setting

        await self._apply(setting, change)
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=setting,
            description=Message(
                "activity.settings.updated", setting=setting_label(setting)
            ),
            old_values={setting.key: _logged(setting, change.old)},
            new_values={setting.key: _logged(setting, change.new)},
        )
        await self.session.commit()
        self.labels.publish()

        # Never log the value itself: some settings are credentials.
        logger.info("Setting %s updated", key)
        return await self.repository.reload(setting)

    async def set_many(
        self, values: dict[str, str | None], *, actor: "User | None" = None
    ) -> list[Setting]:
        """Change several settings as one unit, as a settings form saves them.

        Unknown keys refuse the request, and every value is checked before
        any is written, so a typo or one bad number leaves the whole form
        unsaved. One activity entry names every setting that changed.
        """
        found = await self.repository.get_many(list(values))
        unknown = sorted(set(values) - set(found))
        if unknown:
            raise NotFoundException(
                message=Message("settings.unknown_keys", keys=unknown)
            )

        changes: list[tuple[Setting, _Change]] = []
        for key, value in values.items():
            change = await self._prepare(found[key], value, actor=actor)
            if change is not None:
                changes.append((found[key], change))

        if changes:
            for setting, change in changes:
                await self._apply(setting, change)
            await self.activity.record(
                ActivityAction.UPDATE,
                entity_type=Setting.__name__,
                description=Message(
                    "activity.settings.bulk_updated",
                    settings=[setting_label(setting) for setting, _ in changes],
                ),
                old_values={s.key: _logged(s, change.old) for s, change in changes},
                new_values={s.key: _logged(s, change.new) for s, change in changes},
            )
            await self.session.commit()
            self.labels.publish()
            for setting, _ in changes:
                await self.repository.reload(setting)
            logger.info("Settings updated: %s", ", ".join(s.key for s, _ in changes))

        return in_display_order(list(found.values()))

    async def set_public(self, key: str, is_public: bool) -> Setting:
        """Show a setting to website visitors, or stop.

        A secret can never be made public: the website would get only its
        mask, and the flag invites someone to untick the secret next.
        """
        setting = await self.get(key)
        if setting.is_public == is_public:
            return setting
        if is_public and setting.is_secret:
            raise BadRequestException(
                Message(
                    "settings.secret_cannot_be_public", setting=setting_name(setting)
                )
            )

        await self.repository.update(setting, is_public=is_public)
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=setting,
            description=(
                Message("activity.settings.made_public", setting=setting_label(setting))
                if is_public
                else Message(
                    "activity.settings.made_private", setting=setting_label(setting)
                )
            ),
            old_values={"is_public": not is_public},
            new_values={"is_public": is_public},
        )
        await self.session.commit()
        return setting

    async def set_image(
        self,
        key: str,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> Setting:
        """Upload a picture into the media library and make it the setting's.

        The file and the setting are saved together: if either fails,
        neither changes, and the stored file is removed again. The picture
        it replaces stays in the library.
        """
        setting = await self.get(key)
        if setting.value_type != SettingType.IMAGE:
            raise BadRequestException(
                Message("settings.not_an_image", setting=setting_name(setting))
            )

        previous = current_value(setting)
        media = MediaService(self.session, storage)
        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            await self.repository.update(setting, media_file_id=image.id)
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=setting,
                description=Message(
                    "activity.settings.updated", setting=setting_label(setting)
                ),
                old_values={setting.key: previous},
                new_values={setting.key: str(image.id)},
            )
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return await self.repository.reload(setting)

    async def reorder(self, group: str, keys: list[str]) -> list[Setting]:
        """Put a group's settings in the order of `keys`, which names each once."""
        settings = await self.repository.list_group(group, lock=True)
        if not settings:
            raise NotFoundException(
                message=Message("settings.unknown_group", group=group)
            )
        by_key = {setting.key: setting for setting in settings}
        if len(keys) != len(by_key) or set(keys) != set(by_key):
            raise BadRequestException(Message("settings.reorder_mismatch"))

        previous = [setting.key for setting in settings]
        ordered = [by_key[key] for key in keys]
        changed = [
            setting
            for position, setting in enumerate(ordered)
            if setting.sort_order != position
        ]
        if not changed:
            return ordered

        for position, setting in enumerate(ordered):
            setting.sort_order = position
        await self.session.flush()

        await self.activity.record(
            ActivityAction.UPDATE,
            entity_type=Setting.__name__,
            description=Message(
                "activity.settings.reordered", group=group_label(group)
            ),
            old_values={"order": previous},
            new_values={"order": keys},
        )
        await self.session.commit()

        # The flush expired each changed row's `updated_at`.
        for setting in changed:
            await self.session.refresh(setting)
        return ordered

    # -- Definitions ----------------------------------------------------

    async def create(
        self, payload: SettingCreate, *, actor: "User | None" = None
    ) -> Setting:
        """Add a setting of one's own, at the end of its group."""
        if await self.repository.key_exists(payload.key):
            raise ConflictException(Message("settings.key_taken", key=payload.key))

        created = await self.repository.create(
            key=payload.key,
            value=None,
            value_type=payload.value_type.value,
            group=payload.group,
            sort_order=await self.repository.next_sort_order(payload.group),
            label=payload.label,
            description=payload.description,
            is_secret=payload.is_secret,
            is_public=payload.is_public,
            is_translatable=payload.is_translatable,
            is_system=False,
        )
        change = await self._prepare(created, payload.value, actor=actor, creating=True)
        if change is not None:
            await self._apply(created, change)

        # A new setting has no labels to clear: only what was filled in.
        texts = {"label": payload.label, "description": payload.description}
        await self.labels.write(
            get_current_language(),
            {
                setting_label_key(created.key, name): text
                for name, text in texts.items()
                if text
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.settings.created", setting=setting_label(created)
            ),
            new_values=snapshot(created, exclude=VALUE_COLUMNS)
            | {"value": _logged(created, change.new if change else None)},
        )
        await self.session.commit()
        self.labels.publish()

        logger.info("Created setting %s", created.key)
        return await self.repository.reload(created)

    async def delete(self, key: str) -> None:
        """Remove a setting of one's own, with its labels in every language.

        A setting that ships with the platform is refused: the website reads
        it by name, and its value can be cleared instead.
        """
        setting = await self.get(key)
        if setting.is_system:
            raise ForbiddenException(
                Message("settings.system_undeletable", setting=setting_name(setting))
            )

        before = snapshot(setting, exclude=VALUE_COLUMNS) | {
            "value": _logged(setting, current_value(setting))
        }
        label = setting_label(setting)
        setting_id = setting.id

        await self.repository.delete(setting)
        await self.labels.remove_prefix(setting_label_prefix(key))
        await self.activity.record(
            ActivityAction.DELETE,
            entity_type=Setting.__name__,
            entity_id=setting_id,
            description=Message("activity.settings.deleted", setting=label),
            old_values=before,
        )
        await self.session.commit()
        self.labels.publish()
        logger.info("Deleted setting %s", key)

    # -- Checks ---------------------------------------------------------

    async def _prepare(
        self,
        setting: Setting,
        raw: str | None,
        *,
        actor: "User | None",
        creating: bool = False,
    ) -> _Change | None:
        """Check `raw` for `setting`, and work out what saving it changes.

        None when it changes nothing. A translatable value goes to the
        request language's label, and to the column too in the default
        language - or when the setting is new, so its column is never empty
        while a language has a value.
        """
        name = setting_name(setting)
        old = current_value(setting)
        setting_type = setting.setting_type

        if setting_type is SettingType.IMAGE:
            media_id = self._media_id(name, raw)
            if media_id == setting.media_file_id:
                return None
            if media_id is not None:
                await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
            return _Change(
                columns={"media_file_id": media_id},
                old=old,
                new=str(media_id) if media_id else None,
            )

        if setting_type is None:
            # A type this build does not know, from a newer one: kept as sent.
            new = (raw.strip() or None) if raw is not None else None
        else:
            new = clean_value(setting_type, name, raw)
        if new == old:
            return None
        if setting_type is SettingType.MENU and new is not None:
            await self._check_menu(name, new)

        if not setting.is_translatable:
            return _Change(columns={"value": new}, old=old, new=new)

        change = _Change(
            labels={setting_label_key(setting.key, "value"): new}, old=old, new=new
        )
        if creating or get_current_language() is DEFAULT_LANGUAGE:
            change.columns["value"] = new
        return change

    async def _apply(self, setting: Setting, change: _Change) -> None:
        if change.columns:
            await self.repository.update(setting, **change.columns)
        if change.labels:
            await self.labels.write(get_current_language(), change.labels)

    @staticmethod
    def _media_id(name: str, raw: str | None) -> uuid.UUID | None:
        """An image setting's value: a library file's id, or blank for none."""
        if raw is None or not raw.strip():
            return None
        try:
            return uuid.UUID(raw.strip())
        except ValueError:
            raise BadRequestException(
                Message("settings.expects_media_id", field=name)
            ) from None

    async def _check_menu(self, name: str, slug: str) -> None:
        """Insist `slug` names an active category of the Menu Category type."""
        taxonomy = await self.category_types.get(MENU_CATEGORY_TYPE_ID)
        if taxonomy is None:
            taxonomy = await self.category_types.get_by_slug(MENU_CATEGORY_TYPE_SLUG)
        category = await self.categories.get_by_slug(slug)
        if (
            taxonomy is None
            or category is None
            or category.category_type_id != taxonomy.id
            or not category.is_active
        ):
            raise BadRequestException(
                Message("settings.unknown_menu", field=name, value=slug)
            )
