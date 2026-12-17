"""Business logic for contact inquiries.

Ported from bwin's `ContactInquiryService`. Two audiences run through the
file. `submit` is reached by anyone on the internet, so it says as little as
possible, writes as little as possible, and is rate limited. Everything else
is reached by staff already authorized at the route, so it says plainly what
went wrong.

bwin also mailed the site's inbox and thanked the visitor after each
submission. Webify sends no email yet, so that half is not ported: the
inbox, its unread count and the activity log are how a new inquiry is seen.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.exceptions import TooManyRequestsException
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.inquiries.constants import (
    CLOSED_STATUSES,
    DEFAULT_RATE_LIMIT_MAX,
    DEFAULT_RATE_LIMIT_WINDOW_MINUTES,
    DUPLICATE_WINDOW,
    INQUIRY_SEARCH_FIELDS,
    INQUIRY_USER_AGENT_MAX_LENGTH,
    InquirySettingKey,
    InquiryStatus,
    InterestedIn,
    status_label,
)
from app.modules.inquiries.models.contact_inquiry import ContactInquiry
from app.modules.inquiries.repositories.contact_inquiry import (
    ContactInquiryRepository,
)
from app.modules.inquiries.schemas.contact_inquiry import (
    InquiryCreate,
    InquiryStatistics,
    InquiryStatusUpdate,
    InquiryUpdate,
)
from app.modules.settings.services.setting import SettingService
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: Left out of a deleted inquiry's snapshot: the visitor's own words and
#: their browser are not worth a second copy in the audit trail.
UNLOGGED_COLUMNS = ("message", "user_agent")


def _interests(values: list[InterestedIn]) -> list[str]:
    return [interest.value for interest in values]


class ContactInquiryService:
    """Takes inquiries from the website and manages them for staff.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = ContactInquiryRepository(session)
        self.settings = SettingService(session)
        self.activity = ActivityLogService(session, ActivityModule.INQUIRIES)

    # -- The public form ------------------------------------------------

    async def submit(
        self,
        payload: InquiryCreate,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> ContactInquiry:
        """Record a submission from a contact form.

        The same submission again within `DUPLICATE_WINDOW` - a
        double-clicked button - returns the first rather than writing a
        second row. The route answers with one fixed sentence either way, so
        the reply never tells a caller which addresses are already stored.
        """
        await self._enforce_rate_limit(ip_address)

        existing = await self.repository.latest_from(
            payload.email, utc_now() - DUPLICATE_WINDOW
        )
        if existing is not None and self._same_submission(existing, payload):
            logger.info("Ignoring a repeated contact inquiry within its window")
            return existing

        inquiry = await self.repository.create(
            full_name=payload.full_name,
            email=payload.email,
            phone=payload.phone,
            type=payload.type,
            interested_in=_interests(payload.interested_in),
            message=payload.message,
            status=InquiryStatus.NEW.value,
            ip_address=ip_address,
            user_agent=(
                user_agent[:INQUIRY_USER_AGENT_MAX_LENGTH] if user_agent else None
            ),
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=inquiry,
            description=Message(
                "activity.inquiries.submitted", email=inquiry.email, form=inquiry.type
            ),
            # Not a snapshot: that would copy the message and the user agent
            # into a second table for no benefit an auditor would notice.
            new_values={
                "email": inquiry.email,
                "type": inquiry.type,
                "interested_in": inquiry.interested_in,
                "status": inquiry.status,
            },
        )
        await self.session.commit()
        return inquiry

    @staticmethod
    def _same_submission(existing: ContactInquiry, payload: InquiryCreate) -> bool:
        """Whether a repeat is the same form sent again, not a second
        genuine inquiry from the same address."""
        return (
            existing.full_name == payload.full_name
            and existing.phone == payload.phone
            and existing.type == payload.type
            and list(existing.interested_in) == _interests(payload.interested_in)
            and existing.message == payload.message
        )

    async def _enforce_rate_limit(self, ip_address: str | None) -> None:
        """Refuse a caller submitting faster than a person could.

        Counted in the table rather than in memory: a counter in memory is
        per worker and empties on restart, and the table is what every
        worker agrees on. A request with no address is let through, or the
        form would break behind a proxy that strips it.
        """
        if not ip_address:
            return

        maximum = await self.settings.integer(
            InquirySettingKey.RATE_LIMIT_MAX, DEFAULT_RATE_LIMIT_MAX
        )
        if maximum <= 0:
            return
        minutes = max(
            await self.settings.integer(
                InquirySettingKey.RATE_LIMIT_WINDOW_MINUTES,
                DEFAULT_RATE_LIMIT_WINDOW_MINUTES,
            ),
            1,
        )

        since = utc_now() - timedelta(minutes=minutes)
        recent = await self.repository.count_from_address_since(ip_address, since)
        if recent >= maximum:
            logger.warning(
                "Contact form rate limit reached: %s submissions in %s minutes",
                recent,
                minutes,
            )
            # Vague about the numbers on purpose: publishing the window is
            # publishing how to pace a script under it.
            raise TooManyRequestsException(Message("inquiries.rate_limited"))

    # -- The inbox ------------------------------------------------------

    async def list_inquiries(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        status: InquiryStatus | None = None,
        interested_in: InterestedIn | None = None,
        form_type: str | None = None,
        is_read: bool | None = None,
        open_only: bool = False,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[ContactInquiry], int]:
        """One page of the inbox, newest first unless `sort_by` says
        otherwise. `interested_in` matches inquiries that picked the option
        among any others."""
        filters: list[Filter] = []
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if interested_in is not None:
            filters.append(Filter.has("interested_in", interested_in.value))
        if form_type:
            filters.append(Filter.eq("type", form_type))
        if is_read is not None:
            filters.append(Filter.eq("is_read", is_read))
        if open_only:
            filters.append(Filter.not_in("status", [s.value for s in CLOSED_STATUSES]))
        if date_from is not None:
            filters.append(Filter.gte("created_at", date_from))
        if date_to is not None:
            filters.append(Filter.lte("created_at", date_to))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=INQUIRY_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def statistics(self) -> InquiryStatistics:
        by_status = await self.repository.count_by_status()
        return InquiryStatistics(
            total=sum(by_status.values()),
            unread=await self.repository.count_unread(),
            open=await self.repository.count_open(),
            by_status=by_status,
            by_interest=await self.repository.count_by_interest(),
            by_type=await self.repository.count_by_type(),
        )

    async def open(
        self, inquiry_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ContactInquiry:
        """Open an inquiry, marking it read if it is not.

        `read_at` and `read_by` say when it was read and by whom; later
        views leave them alone. Every view is in the activity log all the
        same: the row holds a member of the public's name, phone number and
        email, and who looked at them is worth being able to answer.
        """
        inquiry = await self.repository.get_or_raise(inquiry_id)

        first_view = not inquiry.is_read
        if first_view:
            inquiry = await self.repository.update(
                inquiry,
                is_read=True,
                read_at=utc_now(),
                read_by=actor.id if actor is not None else None,
            )

        await self.activity.record(
            ActivityAction.VIEW,
            entity=inquiry,
            description=Message("activity.inquiries.viewed", email=inquiry.email),
            new_values={"first_view": first_view},
        )
        await self.session.commit()
        return inquiry

    # -- Handling -------------------------------------------------------

    async def change_status(
        self,
        inquiry_id: uuid.UUID,
        payload: InquiryStatusUpdate,
        *,
        actor: "User | None" = None,
    ) -> ContactInquiry:
        """Move an inquiry along, optionally replacing its note.

        `notes` changes only when the request carries it: left out, the
        note stays; sent as null, it is cleared. Without that difference a
        status change would wipe what the last person wrote. Nothing that
        changes nothing is written or logged.
        """
        inquiry = await self.repository.get_or_raise(inquiry_id)

        changes: dict[str, Any] = {"status": payload.status.value}
        if "notes" in payload.model_fields_set:
            changes["notes"] = payload.notes

        return await self._apply(
            inquiry,
            changes,
            actor,
            ActivityAction.STATUS_CHANGE,
            Message(
                "activity.inquiries.status_changed",
                email=inquiry.email,
                status=status_label(payload.status),
            ),
        )

    async def update(
        self,
        inquiry_id: uuid.UUID,
        payload: InquiryUpdate,
        *,
        actor: "User | None" = None,
    ) -> ContactInquiry:
        """Correct an inquiry's details, e.g. a mistyped number."""
        inquiry = await self.repository.get_or_raise(inquiry_id)

        changes = payload.model_dump(exclude_unset=True)
        if payload.interested_in is not None:
            changes["interested_in"] = _interests(payload.interested_in)

        return await self._apply(
            inquiry,
            changes,
            actor,
            ActivityAction.UPDATE,
            Message("activity.inquiries.updated", email=inquiry.email),
        )

    async def mark_unread(
        self, inquiry_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ContactInquiry:
        """Put an inquiry back on the unread pile, to come back to it.

        The next opening marks it read again, by whoever opens it.
        """
        inquiry = await self.repository.get_or_raise(inquiry_id)

        return await self._apply(
            inquiry,
            {"is_read": False},
            actor,
            ActivityAction.UPDATE,
            Message("activity.inquiries.marked_unread", email=inquiry.email),
        )

    async def delete(
        self, inquiry_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Soft delete: the row stays, so the removal itself is auditable."""
        inquiry = await self.repository.get_or_raise(inquiry_id)
        before = snapshot(inquiry, exclude=UNLOGGED_COLUMNS)

        await self.repository.soft_delete(inquiry)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=inquiry,
            description=Message("activity.inquiries.deleted", email=inquiry.email),
            old_values=before,
        )
        await self.session.commit()

    async def restore(
        self, inquiry_id: uuid.UUID, *, actor: "User | None" = None
    ) -> ContactInquiry:
        """Undo a delete; the inquiry comes back as it was."""
        inquiry = await self.repository.get_or_raise(inquiry_id, include_deleted=True)
        restored = await self.repository.restore(inquiry)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message("activity.inquiries.restored", email=restored.email),
            new_values={"status": restored.status},
        )
        await self.session.commit()
        return restored

    # -- Helpers --------------------------------------------------------

    async def _apply(
        self,
        inquiry: ContactInquiry,
        changes: dict[str, Any],
        actor: "User | None",
        action: ActivityAction,
        description: Message,
    ) -> ContactInquiry:
        """Write `changes` that differ from the row, stamp who handled it,
        and log what moved. Writes and logs nothing when nothing would
        change."""
        before = snapshot(inquiry, fields=changes.keys())
        old_values, new_values = diff(before, snapshot(changes))
        if not new_values and not old_values:
            return inquiry

        updated = await self.repository.update(
            inquiry,
            **changes,
            updated_by=actor.id if actor is not None else None,
        )
        await self.activity.record(
            action,
            entity=updated,
            description=description,
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        return updated
