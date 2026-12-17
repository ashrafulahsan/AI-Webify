"""Announcement models: the announcement and the roles it is shown to."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.announcements.constants import (
    ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH,
    ANNOUNCEMENT_ENUM_MAX_LENGTH,
    ANNOUNCEMENT_LINK_MAX_LENGTH,
    ANNOUNCEMENT_TITLE_MAX_LENGTH,
    AnnouncementContentType,
)
from app.modules.media.models.media_file import MediaFile
from app.modules.roles.models.role import Role


class AnnouncementRole(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A role an announcement is shown to."""

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("announcements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("roles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    role: Mapped[Role] = relationship(lazy="selectin")

    __table_args__ = (
        UniqueConstraint(
            "announcement_id",
            "role_id",
            name="uq_announcement_roles_announcement_role",
        ),
    )


class Announcement(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A popup, header bar or footer bar shown on the website.

    `placement` says where it appears and `content_type` whether `content`
    or the library image `image_media_id` is what it shows. The audience is
    `for_guests` (visitors who are not signed in) plus the roles in
    `announcement_roles`. The title, content and button text are the
    default language's; other languages are labels.

    Each audience sees at most one active announcement per placement. A
    constraint cannot say that across two tables, so the service enforces it:
    activating an announcement switches off the active ones it overlaps.
    """

    title: Mapped[str] = mapped_column(
        String(ANNOUNCEMENT_TITLE_MAX_LENGTH), nullable=False
    )
    placement: Mapped[str] = mapped_column(
        String(ANNOUNCEMENT_ENUM_MAX_LENGTH), nullable=False, index=True
    )
    content_type: Mapped[str] = mapped_column(
        String(ANNOUNCEMENT_ENUM_MAX_LENGTH),
        default=AnnouncementContentType.TEXT.value,
        server_default=AnnouncementContentType.TEXT.value,
        nullable=False,
    )
    content: Mapped[str | None] = mapped_column(Text, default=None)
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        # A file is deleted for good only once no live announcement shows it,
        # so this clears the picture of deleted ones alone.
        ForeignKey("media_files.id", ondelete="SET NULL"),
        default=None,
        index=True,
        doc="The library image an `image` announcement shows; bwin's `image`.",
    )
    image_link: Mapped[str | None] = mapped_column(
        String(ANNOUNCEMENT_LINK_MAX_LENGTH),
        default=None,
        doc="Where clicking the image goes: an internal path or a full URL.",
    )

    button_text: Mapped[str | None] = mapped_column(
        String(ANNOUNCEMENT_BUTTON_TEXT_MAX_LENGTH), default=None
    )
    button_link: Mapped[str | None] = mapped_column(
        String(ANNOUNCEMENT_LINK_MAX_LENGTH),
        default=None,
        doc="Where the button goes: an internal path or a full URL.",
    )

    is_dismissible: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=true(),
        nullable=False,
        doc="Whether a visitor may close it.",
    )
    for_guests: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=false(),
        nullable=False,
        doc="Shown to visitors who are not signed in.",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, doc="When it was last switched on."
    )

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )

    audience_roles: Mapped[list[AnnouncementRole]] = relationship(
        lazy="selectin", cascade="all, delete-orphan"
    )
    image_media: Mapped[MediaFile | None] = relationship(
        lazy="selectin", foreign_keys=lambda: [Announcement.image_media_id]
    )

    __table_args__ = (
        # "The active announcements in this placement": every website read
        # and every activation asks for it.
        Index("ix_announcements_placement_is_active", "placement", "is_active"),
    )

    @property
    def roles(self) -> list[Role]:
        """The audience's roles, highest first. A deleted role grants
        nothing, so it reaches nobody and is left out."""
        return sorted(
            (item.role for item in self.audience_roles if item.role.deleted_at is None),
            key=lambda role: (-role.level, role.name),
        )

    @property
    def role_ids(self) -> list[uuid.UUID]:
        return [role.id for role in self.roles]

    def __repr__(self) -> str:
        return f"<Announcement {self.placement} {self.title!r}>"
