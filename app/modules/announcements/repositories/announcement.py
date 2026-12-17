"""Data access for announcements."""

import uuid
from collections.abc import Iterable

from sqlalchemy import ColumnElement, false, or_, select, text
from sqlalchemy.orm import selectinload

from app.modules.announcements.models.announcement import (
    Announcement,
    AnnouncementRole,
)
from app.shared.repositories.base import BaseRepository


def shown_to(for_guests: bool, role_ids: Iterable[uuid.UUID]) -> ColumnElement[bool]:
    """Announcements whose audience includes guests and/or any of the roles."""
    role_ids = list(role_ids)
    conditions: list[ColumnElement[bool]] = []
    if for_guests:
        conditions.append(Announcement.for_guests.is_(True))
    if role_ids:
        conditions.append(
            Announcement.id.in_(
                select(AnnouncementRole.announcement_id).where(
                    AnnouncementRole.role_id.in_(role_ids)
                )
            )
        )
    # An empty audience matches nothing, rather than everything.
    return or_(*conditions) if conditions else false()


class AnnouncementRepository(BaseRepository[Announcement]):
    model = Announcement

    async def reload(self, announcement_id: uuid.UUID) -> Announcement:
        """Read again with the audience, each role and the image loaded,
        replacing what the session holds: after a write that dropped an
        orphan, the rows would otherwise lazy-load while the response is
        built."""
        statement = (
            select(Announcement)
            .where(Announcement.id == announcement_id)
            .options(
                selectinload(Announcement.audience_roles).selectinload(
                    AnnouncementRole.role
                ),
                selectinload(Announcement.image_media),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()

    async def lock_placement(self, placement: str) -> None:
        """Serialize activations in one placement until the transaction ends.

        Two requests arriving together would otherwise each see no active
        announcement for an audience and both switch theirs on.
        """
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"announcement_placement:{placement}"},
        )

    async def active_overlapping(
        self,
        placement: str,
        *,
        for_guests: bool,
        role_ids: Iterable[uuid.UUID],
        exclude_id: uuid.UUID | None = None,
    ) -> list[Announcement]:
        """Active announcements in `placement` sharing any of this audience."""
        statement = select(Announcement).where(
            Announcement.deleted_at.is_(None),
            Announcement.is_active.is_(True),
            Announcement.placement == placement,
            shown_to(for_guests, role_ids),
        )
        if exclude_id is not None:
            statement = statement.where(Announcement.id != exclude_id)
        return list((await self.session.execute(statement)).scalars().all())

    async def active_for(
        self, *, for_guests: bool, role_ids: Iterable[uuid.UUID]
    ) -> list[Announcement]:
        """Every active announcement, in any placement, shown to this audience."""
        statement = select(Announcement).where(
            Announcement.deleted_at.is_(None),
            Announcement.is_active.is_(True),
            shown_to(for_guests, role_ids),
        )
        return list((await self.session.execute(statement)).scalars().all())
