"""A setting's text as the reader sees it.

Exceptions render at once and use `setting_name`; activity entries are
stored and rendered again for each reader, so they keep the key, through
`setting_label` and `group_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.settings.constants import (
    SettingType,
    group_label_key,
    humanize,
    setting_label_key,
    type_label_key,
)

if TYPE_CHECKING:
    from app.modules.settings.models.setting import Setting


def setting_text(setting: "Setting", field: str) -> str | None:
    """One translated field, in the request language: its label, else the
    default-language column."""
    return lookup_or(setting_label_key(setting.key, field), getattr(setting, field))


def setting_name(setting: "Setting") -> str:
    """The setting's label in the request language."""
    return setting_text(setting, "label") or setting.label


def setting_label(setting: "Setting") -> Message:
    """The setting's label for a message that is stored and read again later."""
    return Message.label(setting_label_key(setting.key), setting.label)


def current_value(setting: "Setting") -> str | None:
    """The value as stored, unmasked: a translatable one in the request
    language, an image's file id as text."""
    if setting.value_type == SettingType.IMAGE:
        return str(setting.media_file_id) if setting.media_file_id else None
    if setting.is_translatable:
        return setting_text(setting, "value")
    return setting.value


def group_title(group: str) -> str:
    """A group's name in the request language; a custom group's from its key."""
    return lookup_or(group_label_key(group), humanize(group)) or group


def group_label(group: str) -> Message:
    return Message.label(group_label_key(group), humanize(group))


def type_title(value_type: str) -> str:
    return lookup_or(type_label_key(value_type), value_type) or value_type
