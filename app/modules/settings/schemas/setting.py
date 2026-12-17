"""Request and response schemas for settings.

The response schemas are built straight from a `Setting` row by a `before`
validator, which is the one place a secret's value is masked and a
translatable value read in the request language: no route can skip either.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.modules.media.schemas.media_file import MediaBrief, MediaPublicRead
from app.modules.settings.constants import (
    DEFAULT_SETTING_GROUP,
    RESERVED_SETTING_KEYS,
    SECRET_MASK,
    SECRET_TYPES,
    SETTING_DESCRIPTION_MAX_LENGTH,
    SETTING_GROUP_MAX_LENGTH,
    SETTING_KEY_MAX_LENGTH,
    SETTING_KEY_PATTERN,
    SETTING_LABEL_MAX_LENGTH,
    TRANSLATABLE_TYPES,
    SettingType,
)
from app.modules.settings.labels import (
    current_value,
    group_title,
    setting_text,
    type_title,
)
from app.modules.settings.models.setting import Setting
from app.modules.settings.values import as_text, typed_value

#: What a client may send as a value: text, or what text would spell.
SettingInput = str | bool | int | float | list[Any] | dict[str, Any] | None


def _refuse_mask(value: str | None) -> str | None:
    # The admin screen shows `********` for a secret. Saving the form
    # unchanged would otherwise overwrite the real credential with it.
    if value == SECRET_MASK:
        # Translated through `validation.secret_placeholder`.
        raise PydanticCustomError(
            "secret_placeholder",
            "That is the placeholder shown for a secret, not its value.",
        )
    return value


def _input_text(value: Any) -> str | None:
    return _refuse_mask(as_text(value))


# -- Requests ---------------------------------------------------------------


class SettingValueUpdate(BaseModel):
    """One setting's new value. `null` or blank clears it.

    A translatable value is written in the request language. An image takes
    a library file's id; a navigation, a Menu Category category's slug.
    """

    value: SettingInput = None

    @field_validator("value", mode="after")
    @classmethod
    def _text(cls, value: Any) -> str | None:
        return _input_text(value)


class SettingBulkUpdate(BaseModel):
    """Several settings at once, as a settings form saves them."""

    values: dict[str, SettingInput] = Field(
        min_length=1,
        description="`{key: value}`. An unknown key refuses the whole request.",
        examples=[{"site_name": "My Website", "maintenance_mode": False}],
    )

    @field_validator("values", mode="after")
    @classmethod
    def _text(cls, values: dict[str, Any]) -> dict[str, str | None]:
        return {key: _input_text(value) for key, value in values.items()}


class SettingVisibilityUpdate(BaseModel):
    """Show a setting to website visitors, or stop showing it."""

    is_public: bool


class SettingReorder(BaseModel):
    """Every setting of a group, in the order they should appear."""

    keys: list[str] = Field(
        min_length=1, description="Every key of the group, each once, in order."
    )

    @field_validator("keys")
    @classmethod
    def _no_duplicates(cls, keys: list[str]) -> list[str]:
        if len(set(keys)) != len(keys):
            # Translated through `validation.keys_repeated`.
            raise PydanticCustomError("keys_repeated", "A key is listed twice.")
        return keys


class SettingCreate(BaseModel):
    """A setting of your own, alongside the ones that ship.

    The label and description are written in the request language, and so
    is the value when `is_translatable`.
    """

    key: str = Field(
        min_length=1,
        max_length=SETTING_KEY_MAX_LENGTH,
        pattern=SETTING_KEY_PATTERN,
        examples=["support_email"],
    )
    value_type: SettingType = SettingType.STRING
    group: str = Field(
        default=DEFAULT_SETTING_GROUP.value,
        min_length=1,
        max_length=SETTING_GROUP_MAX_LENGTH,
        pattern=SETTING_KEY_PATTERN,
        description="A built-in group, or a new one of your own.",
    )
    label: str = Field(min_length=1, max_length=SETTING_LABEL_MAX_LENGTH)
    description: str | None = Field(
        default=None, max_length=SETTING_DESCRIPTION_MAX_LENGTH
    )
    value: SettingInput = None
    is_secret: bool = Field(
        default=False, description="Masked when read; text settings only."
    )
    is_public: bool = Field(
        default=False, description="Shown to website visitors; never a secret."
    )
    is_translatable: bool = Field(
        default=False,
        description="Written separately for each language; text settings only.",
    )

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value: str) -> str:
        label = " ".join(value.split())
        if not label:
            # Translated through `validation.name_blank`.
            raise PydanticCustomError("name_blank", "The name cannot be blank.")
        return label

    @field_validator("description")
    @classmethod
    def _clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("value", mode="after")
    @classmethod
    def _text(cls, value: Any) -> str | None:
        return _input_text(value)

    @model_validator(mode="after")
    def _consistent(self) -> "SettingCreate":
        if self.key in RESERVED_SETTING_KEYS:
            # Translated through `validation.setting_key_reserved`.
            raise PydanticCustomError("setting_key_reserved", "That key is reserved.")
        if self.is_secret:
            if self.value_type not in SECRET_TYPES:
                # Translated through `validation.secret_type`.
                raise PydanticCustomError(
                    "secret_type", "Only a text setting can be a secret."
                )
            if self.is_public:
                # Translated through `validation.secret_public`.
                raise PydanticCustomError("secret_public", "A secret cannot be public.")
            if self.is_translatable:
                # Translated through `validation.secret_translatable`.
                raise PydanticCustomError(
                    "secret_translatable", "A secret cannot be translated."
                )
        if self.is_translatable and self.value_type not in TRANSLATABLE_TYPES:
            # Translated through `validation.type_not_translatable`.
            raise PydanticCustomError(
                "type_not_translatable", "Only a text setting can be translated."
            )
        return self


# -- Responses --------------------------------------------------------------


def _is_set(value: str | None) -> bool:
    return value is not None and value.strip() != ""


class SettingRead(BaseModel):
    """A setting as the admin panel edits it.

    A secret's value is replaced with a mask rather than left out, so the
    screen can show that a credential is filled in without receiving it.
    """

    id: uuid.UUID
    key: str
    value: str | None = Field(
        description="Masked for a secret; the request language's for a "
        "translatable setting; the library file's id for an image."
    )
    value_type: str
    value_type_label: str = Field(description="The type, in the request language.")
    group: str
    group_label: str = Field(description="The group, in the request language.")
    label: str
    description: str | None
    sort_order: int
    is_secret: bool
    is_system: bool = Field(description="Shipped with the platform: not deletable.")
    is_public: bool
    is_translatable: bool
    is_set: bool = Field(description="Whether a value is filled in.")
    media: MediaBrief | None = Field(description="An image setting's file.")
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if not isinstance(data, Setting):
            return data
        value = current_value(data)
        is_set = _is_set(value)
        return {
            "id": data.id,
            "key": data.key,
            "value": (SECRET_MASK if is_set else None) if data.is_secret else value,
            "value_type": data.value_type,
            "value_type_label": type_title(data.value_type),
            "group": data.group,
            "group_label": group_title(data.group),
            "label": setting_text(data, "label") or data.label,
            "description": setting_text(data, "description"),
            "sort_order": data.sort_order,
            "is_secret": data.is_secret,
            "is_system": data.is_system,
            "is_public": data.is_public,
            "is_translatable": data.is_translatable,
            "is_set": is_set,
            "media": (
                MediaBrief.model_validate(data.media_file)
                if data.media_file is not None
                else None
            ),
            "updated_at": data.updated_at,
        }


class SettingGroupRead(BaseModel):
    """A section of the settings screen."""

    group: str
    label: str = Field(description="In the request language.")
    total: int = Field(description="How many settings it holds.")


def public_value(setting: Setting) -> Any:
    """The value as the website uses it: typed, translated, an image's URL.

    A secret never reaches here (it cannot be public), and is masked if one
    somehow does.
    """
    if setting.is_secret:
        return SECRET_MASK if setting.value else None
    if setting.value_type == SettingType.IMAGE:
        return setting.media_file.url if setting.media_file is not None else None
    return typed_value(setting.value_type, current_value(setting))


class SettingPublicRead(BaseModel):
    """One setting as the website reads it: no label, no bookkeeping."""

    key: str
    value: Any = Field(
        description="Typed: a boolean, a number, parsed JSON, an image's URL, "
        "or text in the request language."
    )
    value_type: str
    is_set: bool
    media: MediaPublicRead | None = Field(
        description="An image setting's file, with its alt text."
    )

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, data: Any) -> Any:
        if not isinstance(data, Setting):
            return data
        value = public_value(data)
        return {
            "key": data.key,
            "value": value,
            "value_type": data.value_type,
            "is_set": value is not None and value != "",
            "media": (
                MediaPublicRead.model_validate(data.media_file)
                if data.media_file is not None and not data.is_secret
                else None
            ),
        }


def public_settings_by_group(settings: list[Setting]) -> dict[str, dict[str, Any]]:
    """`{group: {key: value}}`, in display order: everything the website
    reads, in one response."""
    grouped: dict[str, dict[str, Any]] = {}
    for setting in settings:
        grouped.setdefault(setting.group, {})[setting.key] = public_value(setting)
    return grouped
