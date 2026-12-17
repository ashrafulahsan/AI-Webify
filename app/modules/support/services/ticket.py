"""Business logic for support tickets.

Ported from bwin's `SupportTicketService`. The service owns the transaction:
every method that changes something commits once, after the change, its
history rows and its activity entry have all been written. Authorization is
checked here too, against the ticket in hand: a route guard can say what a
role may do in general, not whether *this* ticket is the caller's.

A ticket the caller may not see is not found (404), never forbidden (403):
a 403 would confirm that a ticket with that id exists.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from app.core.i18n import Message
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.labels import category_label
from app.modules.categories.models.category import Category
from app.modules.settings.services.setting import SettingService
from app.modules.support import policy
from app.modules.support.constants import (
    DEFAULT_REOPEN_WINDOW_DAYS,
    TERMINAL_STATUSES,
    TICKET_SEARCH_FIELDS,
    SupportSettingKey,
    TicketActivityType,
    TicketPriority,
    TicketStatus,
    can_transition,
    priority_label,
    status_label,
)
from app.modules.support.models.support_ticket import SupportTicket
from app.modules.support.models.support_ticket_activity import SupportTicketActivity
from app.modules.support.models.support_ticket_feedback import SupportTicketFeedback
from app.modules.support.models.support_ticket_message import SupportTicketMessage
from app.modules.support.policy import TicketScope
from app.modules.support.repositories.history import (
    SupportTicketActivityRepository,
    SupportTicketAssignmentRepository,
    SupportTicketAttachmentRepository,
    SupportTicketFeedbackRepository,
    SupportTicketMessageRepository,
    SupportTicketStatusHistoryRepository,
)
from app.modules.support.repositories.ticket import SupportTicketRepository
from app.modules.support.schemas.ticket import (
    AdminTicketCreate,
    FeedbackCreate,
    TicketAssign,
    TicketCategoryChange,
    TicketCreate,
    TicketEscalate,
    TicketMerge,
    TicketPriorityChange,
    TicketStatusChange,
    TicketUpdate,
)
from app.modules.support.scopes import TICKET_SCOPE
from app.modules.support.services.taxonomy import SupportTaxonomy
from app.modules.support.services.timeline import TicketTimeline
from app.modules.users.models.user import User
from app.modules.users.repositories.user import UserRepository
from app.shared.repositories.filters import Filter, FilterOperator
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.dates import utc_now

#: What the activity log keeps of a ticket on create and delete: not the
#: description, which may be long and personal.
LOGGED_FIELDS = (
    "ticket_no",
    "subject",
    "category_id",
    "requester_id",
    "assigned_to",
    "priority",
    "status",
    "source",
)

#: The fields a ticket's text edit may change.
EDITABLE_FIELDS = ("subject", "description", "category_id")

#: The relationships every ticket response names.
TICKET_RELATIONSHIPS = ["category", "requester", "assignee"]


def _id_text(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


class SupportTicketService:
    """Raising, working and closing tickets."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = SupportTicketRepository(session)
        self.messages = SupportTicketMessageRepository(session)
        self.attachments = SupportTicketAttachmentRepository(session)
        self.assignments = SupportTicketAssignmentRepository(session)
        self.status_history = SupportTicketStatusHistoryRepository(session)
        self.activities = SupportTicketActivityRepository(session)
        self.feedback = SupportTicketFeedbackRepository(session)
        self.taxonomy = SupportTaxonomy(session)
        self.users = UserRepository(session)
        self.settings = SettingService(session)
        self.timeline = TicketTimeline(session)
        self.activity = ActivityLogService(session, ActivityModule.SUPPORT)

    # -- Reads ------------------------------------------------------------

    async def get(self, ticket_id: uuid.UUID, *, actor: User) -> SupportTicket:
        """A ticket the caller may see, else not found."""
        ticket = await self.repository.get(ticket_id)
        if ticket is None or not policy.can_view_ticket(actor, ticket):
            raise NotFoundException("support_ticket")
        return ticket

    async def get_by_ticket_no(self, ticket_no: str, *, actor: User) -> SupportTicket:
        ticket = await self.repository.get_by_ticket_no(ticket_no)
        if ticket is None or not policy.can_view_ticket(actor, ticket):
            raise NotFoundException("support_ticket")
        return ticket

    async def list_tickets(
        self,
        pagination: SupportsPagination,
        *,
        actor: User,
        search: str | None = None,
        status: TicketStatus | None = None,
        priority: TicketPriority | None = None,
        category_id: uuid.UUID | None = None,
        requester_id: uuid.UUID | None = None,
        assigned_to: uuid.UUID | None = None,
        is_escalated: bool | None = None,
        unassigned: bool = False,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        scope: TicketScope | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[SupportTicket], int]:
        """One listing, narrowed to the caller's reach before any filter.

        A filter narrows within what the caller may see; `requester_id` of
        somebody else's never widens it.
        """
        filters = self._scope_filters(actor, scope)
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if priority is not None:
            filters.append(Filter.eq("priority", priority.value))
        if category_id is not None:
            filters.append(Filter.eq("category_id", category_id))
        if requester_id is not None:
            filters.append(Filter.eq("requester_id", requester_id))
        if assigned_to is not None:
            filters.append(Filter.eq("assigned_to", assigned_to))
        if is_escalated is not None:
            filters.append(Filter.eq("is_escalated", is_escalated))
        if unassigned:
            filters.append(Filter.is_null("assigned_to"))
        if date_from is not None:
            filters.append(Filter.gte("created_at", date_from))
        if date_to is not None:
            filters.append(Filter.lte("created_at", date_to))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=list(TICKET_SEARCH_FIELDS),
            sort_by=sort_by or "created_at",
            sort_order=sort_order,
        )

    @staticmethod
    def _scope_filters(actor: User, scope: TicketScope | None = None) -> list[Filter]:
        """The caller's reach as filters.

        `scope` may ask for less than the caller has (an agent's "my
        tickets"), never for more than `policy.scope_for` allows.
        """
        allowed = policy.scope_for(actor)
        effective = scope or allowed
        if allowed is TicketScope.OWN:
            effective = TicketScope.OWN
        elif allowed is TicketScope.ASSIGNED and effective is TicketScope.ALL:
            effective = TicketScope.ASSIGNED

        if effective is TicketScope.ALL:
            return []
        if effective is TicketScope.ASSIGNED:
            reachable = select(SupportTicket.id).where(
                or_(TICKET_SCOPE.assigned(actor.id), TICKET_SCOPE.own(actor.id))
            )
            return [Filter("id", reachable, FilterOperator.IN)]
        return [Filter.eq("requester_id", actor.id)]

    async def get_detail(self, ticket_id: uuid.UUID, *, actor: User) -> dict[str, Any]:
        """Everything one ticket's page shows, internal notes filtered.

        Whether the caller sees notes is decided once and applied to the
        thread and the timeline alike: two decisions is how a note leaks.
        """
        ticket = await self.get(ticket_id, actor=actor)
        include_internal = policy.can_see_internal_notes(actor)
        return {
            "ticket": ticket,
            "messages": await self.messages.list_for_ticket(
                ticket.id, include_internal=include_internal
            ),
            "attachments": await self.attachments.list_for_ticket(ticket.id),
            "activities": self._visible_activities(
                await self.activities.list_for_ticket(ticket.id), include_internal
            ),
            "status_history": await self.status_history.list_for_ticket(ticket.id),
            "assignments": (
                await self.assignments.list_for_ticket(ticket.id)
                if policy.is_staff(actor)
                else []
            ),
            "feedback": await self.feedback.get_for_ticket(ticket.id),
        }

    @staticmethod
    def _visible_activities(
        activities: list[SupportTicketActivity], include_internal: bool
    ) -> list[SupportTicketActivity]:
        """The timeline without its internal-note lines, for those who may
        not read the notes: even that one was written is the desk's."""
        if include_internal:
            return activities
        return [
            entry
            for entry in activities
            if entry.activity_type != TicketActivityType.INTERNAL_NOTE_ADDED
        ]

    async def list_messages(
        self, ticket_id: uuid.UUID, *, actor: User
    ) -> list[SupportTicketMessage]:
        ticket = await self.get(ticket_id, actor=actor)
        return await self.messages.list_for_ticket(
            ticket.id, include_internal=policy.can_see_internal_notes(actor)
        )

    async def ticket_categories(self) -> list[Category]:
        return await self.taxonomy.categories_of()

    async def reopen_window_days(self) -> int:
        """Days after closing a ticket may be reopened: 0 never, negative
        without a limit."""
        return await self.settings.integer(
            SupportSettingKey.REOPEN_WINDOW_DAYS, DEFAULT_REOPEN_WINDOW_DAYS
        )

    # -- Raising ----------------------------------------------------------

    async def create(
        self,
        payload: TicketCreate,
        *,
        actor: User,
        requester_id: uuid.UUID | None = None,
    ) -> SupportTicket:
        """Raise a ticket, open at medium priority whoever files it.

        The priority a requester gives their own problem is always urgent;
        the desk sets it afterwards, and that move is recorded.
        """
        owner_id = requester_id or actor.id
        if owner_id != actor.id:
            await self._require_user(owner_id)
        if payload.category_id is not None:
            await self.taxonomy.resolve(payload.category_id)

        ticket_no = await self.repository.next_ticket_no(utc_now().year)
        ticket = await self.repository.create(
            ticket_no=ticket_no,
            subject=payload.subject,
            description=payload.description,
            category_id=payload.category_id,
            requester_id=owner_id,
            priority=TicketPriority.MEDIUM.value,
            status=TicketStatus.OPEN.value,
            source=payload.source.value,
            created_by=actor.id,
            updated_by=actor.id,
        )

        await self.timeline.status_change(
            ticket, old_status=None, new_status=ticket.status, actor_id=actor.id
        )
        await self.timeline.activity(
            ticket,
            TicketActivityType.CREATED,
            Message("support.timeline.created", ticket_no=ticket.ticket_no),
            actor_id=actor.id,
            metadata={"source": ticket.source},
        )
        await self.activity.record(
            ActivityAction.CREATE,
            entity=ticket,
            description=Message("activity.support.created", ticket_no=ticket_no),
            new_values=snapshot(ticket, fields=LOGGED_FIELDS),
        )
        await self.session.commit()
        # A new instance has never been loaded, so its `selectin`
        # relationships are not there yet; rendering one would be lazy IO.
        await self.session.refresh(ticket, attribute_names=TICKET_RELATIONSHIPS)
        return ticket

    async def create_for_requester(
        self, payload: AdminTicketCreate, *, actor: User
    ) -> SupportTicket:
        """The desk raising a ticket on someone's behalf.

        The priority and the assignment are applied after the ticket exists,
        through the same methods as any later change, so both are recorded
        like one. The assignee is checked first, so a wrong one creates
        nothing.
        """
        if payload.assigned_to is not None:
            await self._require_agent(payload.assigned_to)

        ticket = await self.create(
            payload, actor=actor, requester_id=payload.requester_id
        )
        if payload.priority is not TicketPriority.MEDIUM:
            ticket = await self.change_priority(
                ticket.id, TicketPriorityChange(priority=payload.priority), actor=actor
            )
        if payload.assigned_to is not None:
            ticket = await self.assign(
                ticket.id, TicketAssign(assigned_to=payload.assigned_to), actor=actor
            )
        return ticket

    async def update(
        self, ticket_id: uuid.UUID, payload: TicketUpdate, *, actor: User
    ) -> SupportTicket:
        """Edit the ticket's own text.

        The requester may correct their wording while the ticket is being
        worked; the desk at any point. A field resent as it reads is no
        change, and a request that changes nothing writes and logs nothing.
        """
        ticket = await self.get(ticket_id, actor=actor)
        if not policy.can_edit(actor, ticket):
            raise BadRequestException(Message("support.ticket_finished"))

        sent = payload.model_dump(exclude_unset=True)
        changes = {
            field: value
            for field, value in sent.items()
            if field in EDITABLE_FIELDS
            # Subject and description cannot be emptied; null leaves them.
            and (value is not None or field == "category_id")
            and getattr(ticket, field) != value
        }
        if not changes:
            return ticket
        if changes.get("category_id") is not None:
            await self.taxonomy.resolve(changes["category_id"])

        before = snapshot(ticket, fields=changes)
        await self.repository.update(ticket, **changes, updated_by=actor.id)
        old_values, new_values = diff(before, snapshot(ticket, fields=changes))
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=ticket,
            description=Message("activity.support.updated", ticket_no=ticket.ticket_no),
            old_values=old_values,
            new_values=new_values,
        )
        await self.session.commit()
        return ticket

    # -- The thread -------------------------------------------------------

    async def reply(
        self,
        ticket_id: uuid.UUID,
        message: str,
        *,
        actor: User,
        is_internal_note: bool = False,
    ) -> SupportTicketMessage:
        """Add a message to the thread.

        A reply turns the ticket round: the desk answering leaves it waiting
        for the customer, the requester answering hands it back to the desk,
        and the requester writing back on a resolved ticket reopens it. A
        closed ticket takes no reply: reopening goes through `reopen`, which
        keeps to the window. An internal note moves nothing.
        """
        ticket = await self.get(ticket_id, actor=actor)
        if is_internal_note:
            if not policy.can_see_internal_notes(actor):
                raise ForbiddenException(Message("support.internal_note_not_allowed"))
        elif not policy.can_reply_to(actor, ticket):
            raise ForbiddenException(Message("support.reply_not_allowed"))
        if ticket.is_closed and not is_internal_note:
            raise BadRequestException(Message("support.closed_reply"))

        entry = await self.messages.create(
            ticket_id=ticket.id,
            user_id=actor.id,
            message=message,
            is_internal_note=is_internal_note,
            is_system_message=False,
            created_by=actor.id,
            updated_by=actor.id,
        )

        if is_internal_note:
            await self.timeline.activity(
                ticket,
                TicketActivityType.INTERNAL_NOTE_ADDED,
                Message("support.timeline.internal_note_added", user=actor.full_name),
                actor_id=actor.id,
                metadata={"message_id": entry.id},
            )
            await self.activity.record(
                ActivityAction.REPLY,
                entity=ticket,
                description=Message(
                    "activity.support.internal_note", ticket_no=ticket.ticket_no
                ),
                new_values={"message_id": str(entry.id), "internal": True},
            )
            await self.session.commit()
            return entry

        now = utc_now()
        is_staff_reply = not policy.is_owner(actor, ticket)
        changes: dict[str, Any] = {"last_reply_at": now, "updated_by": actor.id}
        if is_staff_reply and ticket.first_response_at is None:
            changes["first_response_at"] = now

        previous_status = ticket.status
        next_status = self.status_after_reply(ticket, is_staff_reply=is_staff_reply)
        if next_status is not None:
            changes["status"] = next_status.value
            if next_status is TicketStatus.REOPENED:
                changes["resolved_at"] = None

        await self.repository.update(ticket, **changes)
        await self.repository.bump_counters(ticket, replies=1)

        if next_status is not None and next_status.value != previous_status:
            await self._record_status_move(
                ticket,
                old_status=previous_status,
                new_status=next_status.value,
                actor=actor,
            )

        await self.timeline.activity(
            ticket,
            TicketActivityType.REPLY_ADDED,
            Message("support.timeline.reply_added", user=actor.full_name),
            actor_id=actor.id,
            metadata={"message_id": entry.id},
        )
        await self.activity.record(
            ActivityAction.REPLY,
            entity=ticket,
            description=Message("activity.support.replied", ticket_no=ticket.ticket_no),
            new_values={"message_id": str(entry.id), "internal": False},
        )
        await self.session.commit()
        return entry

    @staticmethod
    def status_after_reply(
        ticket: SupportTicket, *, is_staff_reply: bool
    ) -> TicketStatus | None:
        """Where a reply leaves the ticket, or `None` to leave it be.

        An escalated ticket is never moved by a reply: escalation is a
        deliberate flag, cleared only deliberately. Unlike bwin, a requester
        adding to a ticket nobody has picked up leaves it `open`, which is
        what it still is.
        """
        current = TicketStatus(ticket.status)
        if current is TicketStatus.ESCALATED:
            return None
        if current is TicketStatus.RESOLVED:
            return None if is_staff_reply else TicketStatus.REOPENED
        if is_staff_reply:
            return TicketStatus.WAITING_FOR_CUSTOMER
        if current in {TicketStatus.WAITING_FOR_CUSTOMER, TicketStatus.ON_HOLD}:
            return TicketStatus.IN_PROGRESS
        return None

    # -- Workflow ---------------------------------------------------------

    async def assign(
        self, ticket_id: uuid.UUID, payload: TicketAssign, *, actor: User
    ) -> SupportTicket:
        """Hand a ticket to an agent, or return it to the unassigned queue.

        Picking up an untouched ticket starts the clock on it: `open` moves
        to `in_progress`.
        """
        ticket = await self.get(ticket_id, actor=actor)
        assignee = (
            await self._require_agent(payload.assigned_to)
            if payload.assigned_to is not None
            else None
        )
        previous = ticket.assigned_to
        if previous == payload.assigned_to:
            return ticket

        previous_status = ticket.status
        changes: dict[str, Any] = {
            "assigned_to": payload.assigned_to,
            "updated_by": actor.id,
        }
        if assignee is not None and ticket.status == TicketStatus.OPEN:
            changes["status"] = TicketStatus.IN_PROGRESS.value
        await self.repository.update(ticket, **changes)

        await self.timeline.assignment(
            ticket,
            assigned_from=previous,
            assigned_to=payload.assigned_to,
            actor_id=actor.id,
            reason=payload.reason,
        )
        await self._record_handover(
            ticket, previous=previous, assignee=assignee, actor=actor
        )
        if changes.get("status", previous_status) != previous_status:
            await self._record_status_move(
                ticket,
                old_status=previous_status,
                new_status=changes["status"],
                actor=actor,
            )
        await self.session.commit()
        return ticket

    async def change_status(
        self, ticket_id: uuid.UUID, payload: TicketStatusChange, *, actor: User
    ) -> SupportTicket:
        """Move a ticket along its lifecycle, keeping to the transition map.

        `closed` and `reopened` go through `close` and `reopen`, with their
        own rules.
        """
        if payload.status is TicketStatus.CLOSED:
            return await self.close(ticket_id, actor=actor, remarks=payload.remarks)
        if payload.status is TicketStatus.REOPENED:
            return await self.reopen(ticket_id, actor=actor, reason=payload.remarks)

        ticket = await self.get(ticket_id, actor=actor)
        if not policy.is_staff(actor):
            raise ForbiddenException(Message("support.status_staff_only"))

        current = TicketStatus(ticket.status)
        target = payload.status
        if current is target:
            return ticket
        if not can_transition(current, target):
            raise BadRequestException(
                Message(
                    "support.invalid_transition",
                    current=status_label(current.value),
                    target=status_label(target.value),
                )
            )

        now = utc_now()
        changes: dict[str, Any] = {"status": target.value, "updated_by": actor.id}
        activity_type = TicketActivityType.STATUS_CHANGED
        description = None
        if target is TicketStatus.RESOLVED:
            changes["resolved_at"] = now
            activity_type = TicketActivityType.RESOLVED
            description = Message("support.timeline.resolved", user=actor.full_name)
        if target is TicketStatus.ESCALATED:
            changes.update(is_escalated=True, escalated_at=now, escalated_by=actor.id)
            activity_type = TicketActivityType.ESCALATED
            description = Message("support.timeline.escalated", user=actor.full_name)

        await self.repository.update(ticket, **changes)
        await self._record_status_move(
            ticket,
            old_status=current.value,
            new_status=target.value,
            actor=actor,
            remarks=payload.remarks,
            activity_type=activity_type,
            description=description,
        )
        await self.session.commit()
        return ticket

    async def change_priority(
        self, ticket_id: uuid.UUID, payload: TicketPriorityChange, *, actor: User
    ) -> SupportTicket:
        ticket = await self.get(ticket_id, actor=actor)
        previous = ticket.priority
        target = payload.priority.value
        if previous == target:
            return ticket

        await self.repository.update(ticket, priority=target, updated_by=actor.id)
        old, new = priority_label(previous), priority_label(target)
        await self.timeline.activity(
            ticket,
            TicketActivityType.PRIORITY_CHANGED,
            Message("support.timeline.priority_changed", old=old, new=new),
            actor_id=actor.id,
            metadata={"old": previous, "new": target, "reason": payload.reason},
        )
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=ticket,
            description=Message(
                "activity.support.priority_changed",
                ticket_no=ticket.ticket_no,
                old=old,
                new=new,
            ),
            old_values={"priority": previous},
            new_values={"priority": target},
        )
        await self.session.commit()
        return ticket

    async def change_category(
        self, ticket_id: uuid.UUID, payload: TicketCategoryChange, *, actor: User
    ) -> SupportTicket:
        ticket = await self.get(ticket_id, actor=actor)
        previous = ticket.category_id
        if previous == payload.category_id:
            return ticket
        category = (
            await self.taxonomy.resolve(payload.category_id)
            if payload.category_id is not None
            else None
        )

        await self.repository.update(
            ticket, category_id=payload.category_id, updated_by=actor.id
        )
        await self.timeline.activity(
            ticket,
            TicketActivityType.CATEGORY_CHANGED,
            (
                Message(
                    "support.timeline.category_changed",
                    category=category_label(category),
                )
                if category is not None
                else Message("support.timeline.category_cleared")
            ),
            actor_id=actor.id,
            metadata={
                "old": previous,
                "new": payload.category_id,
                "reason": payload.reason,
            },
        )
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=ticket,
            description=Message(
                "activity.support.category_changed", ticket_no=ticket.ticket_no
            ),
            old_values={"category_id": _id_text(previous)},
            new_values={"category_id": _id_text(payload.category_id)},
        )
        await self.session.commit()
        return ticket

    async def escalate(
        self, ticket_id: uuid.UUID, payload: TicketEscalate, *, actor: User
    ) -> SupportTicket:
        """Flag a ticket for attention above whoever works it, once."""
        ticket = await self.get(ticket_id, actor=actor)
        if TicketStatus(ticket.status) in TERMINAL_STATUSES:
            raise BadRequestException(Message("support.escalate_finished"))
        if ticket.is_escalated:
            raise ConflictException(Message("support.already_escalated"))
        assignee = (
            await self._require_agent(payload.assigned_to)
            if payload.assigned_to is not None
            else None
        )

        previous_status = ticket.status
        previous_assignee = ticket.assigned_to
        changes: dict[str, Any] = {
            "is_escalated": True,
            "escalated_at": utc_now(),
            "escalated_by": actor.id,
            "escalation_reason": payload.reason,
            "status": TicketStatus.ESCALATED.value,
            "updated_by": actor.id,
        }
        handover = assignee is not None and assignee.id != previous_assignee
        if handover:
            changes["assigned_to"] = assignee.id
        await self.repository.update(ticket, **changes)

        if handover:
            await self.timeline.assignment(
                ticket,
                assigned_from=previous_assignee,
                assigned_to=assignee.id,
                actor_id=actor.id,
                reason=payload.reason,
            )
            await self._record_handover(
                ticket, previous=previous_assignee, assignee=assignee, actor=actor
            )
        await self._record_status_move(
            ticket,
            old_status=previous_status,
            new_status=TicketStatus.ESCALATED.value,
            actor=actor,
            remarks=payload.reason,
            activity_type=TicketActivityType.ESCALATED,
            description=Message("support.timeline.escalated", user=actor.full_name),
            action=ActivityAction.ESCALATE,
            log=Message("activity.support.escalated", ticket_no=ticket.ticket_no),
        )
        await self.session.commit()
        return ticket

    async def close(
        self, ticket_id: uuid.UUID, *, actor: User, remarks: str | None = None
    ) -> SupportTicket:
        """Close a ticket: its requester, its assignee, or the whole desk."""
        ticket = await self.get(ticket_id, actor=actor)
        if not policy.can_close(actor, ticket):
            raise ForbiddenException(Message("support.close_not_allowed"))
        if ticket.is_closed:
            raise ConflictException(Message("support.already_closed"))

        now = utc_now()
        previous_status = ticket.status
        changes: dict[str, Any] = {
            "status": TicketStatus.CLOSED.value,
            "closed_at": now,
            "updated_by": actor.id,
        }
        # A ticket closed without being marked resolved was resolved then:
        # the resolution-time figure depends on it.
        if ticket.resolved_at is None:
            changes["resolved_at"] = now
        await self.repository.update(ticket, **changes)

        await self._record_status_move(
            ticket,
            old_status=previous_status,
            new_status=TicketStatus.CLOSED.value,
            actor=actor,
            remarks=remarks,
            activity_type=TicketActivityType.CLOSED,
            description=Message("support.timeline.closed", user=actor.full_name),
            action=ActivityAction.CLOSE,
            log=Message("activity.support.closed", ticket_no=ticket.ticket_no),
        )
        await self.session.commit()
        return ticket

    async def reopen(
        self, ticket_id: uuid.UUID, *, actor: User, reason: str | None = None
    ) -> SupportTicket:
        """Reopen a finished ticket, within the window the settings set.

        The window counts from `closed_at`, when the requester stopped being
        able to reply, not from the last update, which tidying up afterwards
        would push forward. A merged ticket stays closed: its thread is on
        the ticket it was merged into.
        """
        ticket = await self.get(ticket_id, actor=actor)
        if not policy.can_reopen(actor, ticket):
            raise ForbiddenException(Message("support.reopen_not_allowed"))
        if TicketStatus(ticket.status) not in TERMINAL_STATUSES:
            raise BadRequestException(Message("support.not_finished"))
        if ticket.is_merged:
            raise BadRequestException(Message("support.reopen_merged"))
        await self._require_within_reopen_window(ticket)

        previous_status = ticket.status
        await self.repository.update(
            ticket,
            status=TicketStatus.REOPENED.value,
            closed_at=None,
            resolved_at=None,
            updated_by=actor.id,
        )
        await self._record_status_move(
            ticket,
            old_status=previous_status,
            new_status=TicketStatus.REOPENED.value,
            actor=actor,
            remarks=reason,
            activity_type=TicketActivityType.REOPENED,
            description=Message("support.timeline.reopened", user=actor.full_name),
            action=ActivityAction.REOPEN,
            log=Message("activity.support.reopened", ticket_no=ticket.ticket_no),
        )
        await self.session.commit()
        return ticket

    async def _require_within_reopen_window(self, ticket: SupportTicket) -> None:
        """Refuse a reopen that comes too late: 0 days never allows one, a
        negative number always does."""
        days = await self.reopen_window_days()
        if days < 0:
            return
        reference = ticket.closed_at or ticket.resolved_at
        if reference is None:
            return
        if utc_now() > reference + timedelta(days=days):
            raise BadRequestException(
                Message("support.reopen_window_passed", days=days)
            )

    async def merge(
        self, ticket_id: uuid.UUID, payload: TicketMerge, *, actor: User
    ) -> SupportTicket:
        """Fold a duplicate into the ticket that carries the conversation on.

        The duplicate is kept, closed, pointing where its thread went: its
        number was quoted to the requester, and a number that leads nowhere
        is worse than one that says where to look.
        """
        source = await self.get(ticket_id, actor=actor)
        target = await self.get(payload.target_ticket_id, actor=actor)
        if source.id == target.id:
            raise BadRequestException(Message("support.merge_into_itself"))
        if source.is_merged:
            raise ConflictException(
                Message("support.already_merged", ticket_no=source.ticket_no)
            )
        if target.is_merged:
            raise BadRequestException(
                Message("support.target_merged", ticket_no=target.ticket_no)
            )

        replies = await self.messages.move_to_ticket(source.id, target.id)
        files = await self.attachments.move_to_ticket(source.id, target.id)

        now = utc_now()
        previous_status = source.status
        await self.repository.update(
            source,
            merged_into_id=target.id,
            merged_at=now,
            status=TicketStatus.CLOSED.value,
            closed_at=source.closed_at or now,
            resolved_at=source.resolved_at or now,
            total_replies=0,
            attachment_count=0,
            updated_by=actor.id,
        )
        await self.repository.bump_counters(target, replies=replies, attachments=files)

        await self.timeline.status_change(
            source,
            old_status=previous_status,
            new_status=TicketStatus.CLOSED.value,
            actor_id=actor.id,
            remarks=payload.reason,
        )
        await self.timeline.activity(
            source,
            TicketActivityType.MERGED,
            Message("support.timeline.merged_into", ticket_no=target.ticket_no),
            actor_id=actor.id,
            metadata={"target_ticket_id": target.id, "reason": payload.reason},
        )
        await self.timeline.activity(
            target,
            TicketActivityType.MERGED,
            Message("support.timeline.merged_from", ticket_no=source.ticket_no),
            actor_id=actor.id,
            metadata={
                "source_ticket_id": source.id,
                "replies_moved": replies,
                "attachments_moved": files,
            },
        )
        await self.activity.record(
            ActivityAction.MERGE,
            entity=source,
            description=Message(
                "activity.support.merged",
                ticket_no=source.ticket_no,
                target=target.ticket_no,
            ),
            new_values={
                "target_ticket_id": str(target.id),
                "replies_moved": replies,
                "attachments_moved": files,
            },
        )
        await self.session.commit()
        return target

    # -- Feedback ---------------------------------------------------------

    async def submit_feedback(
        self, ticket_id: uuid.UUID, payload: FeedbackCreate, *, actor: User
    ) -> SupportTicketFeedback:
        """The requester's rating, once, after the ticket is finished."""
        ticket = await self.get(ticket_id, actor=actor)
        if not policy.is_owner(actor, ticket):
            raise ForbiddenException(Message("support.feedback_not_requester"))
        if not policy.can_submit_feedback(actor, ticket):
            raise BadRequestException(Message("support.feedback_not_finished"))
        if await self.feedback.get_for_ticket(ticket.id) is not None:
            raise ConflictException(Message("support.feedback_given"))

        entry = await self.feedback.create(
            ticket_id=ticket.id,
            rating=payload.rating,
            feedback=payload.feedback,
            submitted_by=actor.id,
        )
        # Copied onto the ticket so a queue can show it without a join.
        await self.repository.update(
            ticket,
            satisfaction_rating=payload.rating,
            satisfaction_comment=payload.feedback,
            updated_by=actor.id,
        )
        await self.timeline.activity(
            ticket,
            TicketActivityType.FEEDBACK_SUBMITTED,
            Message("support.timeline.feedback_submitted", rating=payload.rating),
            actor_id=actor.id,
            metadata={"rating": payload.rating},
        )
        await self.activity.record(
            ActivityAction.FEEDBACK,
            entity=ticket,
            description=Message("activity.support.rated", ticket_no=ticket.ticket_no),
            new_values={"rating": payload.rating},
        )
        await self.session.commit()
        return entry

    # -- Deleting ---------------------------------------------------------

    async def delete(self, ticket_id: uuid.UUID, *, actor: User) -> None:
        """Soft delete, kept for the record and a restore."""
        ticket = await self.get(ticket_id, actor=actor)
        before = snapshot(ticket, fields=LOGGED_FIELDS)
        await self.repository.soft_delete(ticket)
        await self.activity.record(
            ActivityAction.DELETE,
            entity=ticket,
            description=Message("activity.support.deleted", ticket_no=ticket.ticket_no),
            old_values=before,
        )
        await self.session.commit()

    async def restore(self, ticket_id: uuid.UUID, *, actor: User) -> SupportTicket:
        ticket = await self.repository.get_or_raise(ticket_id, include_deleted=True)
        if not policy.can_view_ticket(actor, ticket):
            raise NotFoundException("support_ticket")
        restored = await self.repository.restore(ticket)
        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.support.restored", ticket_no=restored.ticket_no
            ),
            new_values=snapshot(restored, fields=LOGGED_FIELDS),
        )
        await self.session.commit()
        return restored

    # -- Internals --------------------------------------------------------

    async def _record_status_move(
        self,
        ticket: SupportTicket,
        *,
        old_status: str,
        new_status: str,
        actor: User,
        remarks: str | None = None,
        activity_type: TicketActivityType = TicketActivityType.STATUS_CHANGED,
        description: Message | None = None,
        action: ActivityAction = ActivityAction.STATUS_CHANGE,
        log: Message | None = None,
    ) -> None:
        """The history row, the timeline line, the line in the thread and the
        activity entry, together: a move recorded in only some of them is
        the bug this module most needs not to have."""
        old, new = status_label(old_status), status_label(new_status)
        sentence = description or Message(
            "support.timeline.status_changed", old=old, new=new
        )
        await self.timeline.status_change(
            ticket,
            old_status=old_status,
            new_status=new_status,
            actor_id=actor.id,
            remarks=remarks,
        )
        await self.timeline.activity(
            ticket,
            activity_type,
            sentence,
            actor_id=actor.id,
            metadata={"old": old_status, "new": new_status, "remarks": remarks},
        )
        await self.timeline.system_message(ticket, sentence, actor_id=actor.id)
        await self.activity.record(
            action,
            entity=ticket,
            description=log
            or Message(
                "activity.support.status_changed",
                ticket_no=ticket.ticket_no,
                old=old,
                new=new,
            ),
            old_values={"status": old_status},
            new_values={"status": new_status},
        )

    async def _record_handover(
        self,
        ticket: SupportTicket,
        *,
        previous: uuid.UUID | None,
        assignee: User | None,
        actor: User,
    ) -> None:
        """The timeline line, the line in the thread and the activity entry
        of a handover; the assignment row is the caller's."""
        if assignee is None:
            sentence = Message("support.timeline.unassigned")
            log = Message("activity.support.unassigned", ticket_no=ticket.ticket_no)
        elif previous is None:
            sentence = Message("support.timeline.assigned", assignee=assignee.full_name)
            log = Message(
                "activity.support.assigned",
                ticket_no=ticket.ticket_no,
                assignee=assignee.full_name,
            )
        else:
            sentence = Message(
                "support.timeline.reassigned", assignee=assignee.full_name
            )
            log = Message(
                "activity.support.reassigned",
                ticket_no=ticket.ticket_no,
                assignee=assignee.full_name,
            )
        new_id = assignee.id if assignee is not None else None

        await self.timeline.activity(
            ticket,
            (
                TicketActivityType.REASSIGNED
                if previous is not None
                else TicketActivityType.ASSIGNED
            ),
            sentence,
            actor_id=actor.id,
            metadata={"assigned_from": previous, "assigned_to": new_id},
        )
        await self.timeline.system_message(ticket, sentence, actor_id=actor.id)
        await self.activity.record(
            ActivityAction.REASSIGN if previous is not None else ActivityAction.ASSIGN,
            entity=ticket,
            description=log,
            old_values={"assigned_to": _id_text(previous)},
            new_values={"assigned_to": _id_text(new_id)},
        )

    async def _require_user(self, user_id: uuid.UUID) -> User:
        user = await self.users.get(user_id)
        if user is None:
            raise ValidationException(Message("support.unknown_user", id=str(user_id)))
        return user

    async def _require_agent(self, user_id: uuid.UUID) -> User:
        """Someone a ticket can be handed to: an active account that works
        the desk. bwin took any account, which let a ticket land with a
        customer."""
        user = await self._require_user(user_id)
        if not user.is_active or not policy.is_staff(user):
            raise ValidationException(
                Message("support.not_an_agent", name=user.full_name)
            )
        return user
