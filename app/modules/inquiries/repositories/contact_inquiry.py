"""Data access for contact inquiries."""

from datetime import datetime

from sqlalchemy import func, select

from app.modules.inquiries.constants import CLOSED_STATUSES, InquiryStatus
from app.modules.inquiries.models.contact_inquiry import ContactInquiry
from app.shared.repositories.base import BaseRepository


def _live():
    return ContactInquiry.deleted_at.is_(None)


class ContactInquiryRepository(BaseRepository[ContactInquiry]):
    model = ContactInquiry

    # -- The public form ------------------------------------------------

    async def count_from_address_since(self, ip_address: str, since: datetime) -> int:
        """Submissions from one address since `since`.

        Deleted rows count too: deleting a flood is how it is cleaned up,
        and if that reset the limit, the cleanup would reopen the door.
        """
        result = await self.session.execute(
            select(func.count())
            .select_from(ContactInquiry)
            .where(
                ContactInquiry.ip_address == ip_address,
                ContactInquiry.created_at >= since,
            )
        )
        return int(result.scalar_one())

    async def latest_from(self, email: str, since: datetime) -> ContactInquiry | None:
        """The newest live inquiry from `email` since `since`, if any: what a
        repeat submission is compared with."""
        result = await self.session.execute(
            select(ContactInquiry)
            .where(
                ContactInquiry.email == email,
                ContactInquiry.created_at >= since,
                _live(),
            )
            .order_by(ContactInquiry.created_at.desc(), ContactInquiry.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    # -- Counts ---------------------------------------------------------

    async def count_by_status(self) -> dict[str, int]:
        """Live inquiries per status, every status listed."""
        result = await self.session.execute(
            select(ContactInquiry.status, func.count())
            .where(_live())
            .group_by(ContactInquiry.status)
        )
        counts = {status.value: 0 for status in InquiryStatus}
        counts.update({row[0]: int(row[1]) for row in result.all()})
        return counts

    async def count_by_interest(self) -> dict[str, int]:
        """Live inquiries per option. One that picked two options counts
        towards both, so these can add up to more than the total."""
        # Unnested in a subquery: Postgres refuses a set-returning function
        # in GROUP BY.
        picked = (
            select(func.unnest(ContactInquiry.interested_in).label("interest"))
            .where(_live())
            .subquery()
        )
        result = await self.session.execute(
            select(picked.c.interest, func.count()).group_by(picked.c.interest)
        )
        return {row[0]: int(row[1]) for row in result.all()}

    async def count_by_type(self) -> dict[str, int]:
        """Live inquiries per form."""
        result = await self.session.execute(
            select(ContactInquiry.type, func.count())
            .where(_live())
            .group_by(ContactInquiry.type)
        )
        return {row[0]: int(row[1]) for row in result.all()}

    async def count_unread(self) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(ContactInquiry)
            .where(_live(), ContactInquiry.is_read.is_(False))
        )
        return int(result.scalar_one())

    async def count_open(self) -> int:
        """Live inquiries someone still has to do something about."""
        result = await self.session.execute(
            select(func.count())
            .select_from(ContactInquiry)
            .where(
                _live(),
                ContactInquiry.status.notin_([s.value for s in CLOSED_STATUSES]),
            )
        )
        return int(result.scalar_one())
