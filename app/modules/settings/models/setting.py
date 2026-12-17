"""Setting model: one configurable value of the website."""

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.media.models.media_file import MediaFile
from app.modules.settings.constants import (
    DEFAULT_SETTING_GROUP,
    SETTING_GROUP_MAX_LENGTH,
    SETTING_KEY_MAX_LENGTH,
    SETTING_LABEL_MAX_LENGTH,
    SETTING_TYPE_MAX_LENGTH,
    SettingType,
)


class Setting(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One value, read by its key.

    Every type but `image` is stored as text in `value` and read back
    according to `value_type`: one column rather than one per type, so a new
    kind of setting never needs a migration. An image is a library file,
    held by `media_file_id` so the library knows it is in use.

    `label`, `description` and a translatable `value` hold the default
    language; other languages are in `translations`, under
    `labels.setting.<key>.*`.
    """

    key: Mapped[str] = mapped_column(
        String(SETTING_KEY_MAX_LENGTH),
        unique=True,
        index=True,
        nullable=False,
        doc="Stable identifier the website reads, e.g. `site_name`.",
    )
    value: Mapped[str | None] = mapped_column(
        Text, default=None, doc="Null means unset. Always null for an image."
    )
    value_type: Mapped[str] = mapped_column(
        String(SETTING_TYPE_MAX_LENGTH),
        default=SettingType.STRING.value,
        nullable=False,
    )
    media_file_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file in use cannot go to the trash, so this fires only when an
        # unused file - one no image setting holds - is purged.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="An `image` setting's file in the media library.",
    )
    group: Mapped[str] = mapped_column(
        String(SETTING_GROUP_MAX_LENGTH),
        default=DEFAULT_SETTING_GROUP.value,
        nullable=False,
        index=True,
        doc="Which section of the settings screen it belongs to.",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    label: Mapped[str] = mapped_column(String(SETTING_LABEL_MAX_LENGTH), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, default=None)

    is_secret: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Masked whenever it leaves the application; never public.",
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Shipped with the platform: it cannot be deleted, only cleared.",
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Whether `/public/settings` shows it to website visitors.",
    )
    is_translatable: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Whether the value is written separately for each language.",
    )

    media_file: Mapped[MediaFile | None] = relationship(lazy="selectin")

    __table_args__ = (Index("ix_settings_group_sort_order", "group", "sort_order"),)

    @property
    def setting_type(self) -> SettingType | None:
        """`value_type` as the enum, or None for a type this build does not know."""
        try:
            return SettingType(self.value_type)
        except ValueError:
            return None

    def __repr__(self) -> str:
        return f"<Setting {self.key}>"
