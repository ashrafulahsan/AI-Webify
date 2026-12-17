"""The ticket routes everyone with `ticket.view` shares.

Ported from bwin's `support/routers/ticket.py`. One handler serves a customer
looking at their own ticket and an administrator looking at anyone's: the
data scope and the service decide what each may see, so the visibility
rules live in one place. `ticket.view` is a dependency of the whole router;
writing adds its own code on top.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.core.constants import SortOrder
from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.categories.schemas.category import CategorySummary
from app.modules.support.constants import (
    TICKET_NO_MAX_LENGTH,
    TicketPriority,
    TicketStatus,
)
from app.modules.support.permissions import can_create, can_reply, can_view
from app.modules.support.schemas.ticket import (
    ActivityRead,
    AssignmentRead,
    AttachmentRead,
    FeedbackCreate,
    FeedbackRead,
    MessageCreate,
    MessageRead,
    StatusHistoryRead,
    TicketClose,
    TicketCreate,
    TicketDetail,
    TicketRead,
    TicketReopen,
    TicketRules,
    TicketSummary,
    TicketUpdate,
)
from app.modules.support.services.attachment import SupportAttachmentService
from app.modules.support.services.ticket import SupportTicketService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/support", tags=["Support"], dependencies=[can_view()])

TicketId = Annotated[uuid.UUID, Path(description="Ticket identifier.")]
AttachmentId = Annotated[uuid.UUID, Path(description="Attachment identifier.")]


@router.get(
    "/tickets",
    response_model=APIResponse[Page[TicketSummary]],
    summary="List the tickets the caller may see",
    description=(
        "Scoped by the caller's `ticket.view` grant: a customer sees the "
        "tickets raised by or for them, an agent at `assigned` the ones "
        "handed to them as well, the desk every one. Filters narrow that "
        "slice and never widen it; `raised_by_me=true` keeps the caller's "
        "own. Newest first unless `sort_by` says otherwise; search matches "
        "the number, the subject and the description."
    ),
)
async def list_tickets(
    db: DbSession,
    user: CurrentUser,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    ticket_status: Annotated[
        TicketStatus | None, Query(alias="status", description="Lifecycle state.")
    ] = None,
    priority: Annotated[TicketPriority | None, Query()] = None,
    category_id: Annotated[uuid.UUID | None, Query()] = None,
    assigned_to: Annotated[uuid.UUID | None, Query()] = None,
    raised_by_me: Annotated[
        bool, Query(description="Only the tickets raised by or for the caller.")
    ] = False,
    is_escalated: Annotated[bool | None, Query()] = None,
    date_from: Annotated[
        datetime | None, Query(description="Raised on or after this.")
    ] = None,
    date_to: Annotated[
        datetime | None, Query(description="Raised on or before this.")
    ] = None,
) -> APIResponse[Page[TicketSummary]]:
    items, total = await SupportTicketService(db).list_tickets(
        pagination,
        actor=user,
        search=search.search,
        status=ticket_status,
        priority=priority,
        category_id=category_id,
        requester_id=user.id if raised_by_me else None,
        assigned_to=assigned_to,
        is_escalated=is_escalated,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order or SortOrder.DESC,
    )
    return paginated_response(
        [TicketSummary.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("support.tickets_fetched"),
    )


@router.get(
    "/categories",
    response_model=APIResponse[list[CategorySummary]],
    summary="The categories a ticket can be filed under",
    description=(
        "The Support Ticket type's categories, in tree order, inactive ones "
        "too (`status`), so tickets filed under a retired one can still be "
        "filtered by it; only an active one takes new tickets. For anyone "
        "with `ticket.view`: no `category.view` is needed."
    ),
)
async def list_ticket_categories(db: DbSession) -> APIResponse[list[CategorySummary]]:
    categories = await SupportTicketService(db).ticket_categories()
    return success_response(
        data=[CategorySummary.model_validate(category) for category in categories],
        message=Message("support.categories_fetched"),
    )


@router.get(
    "/ticket-rules",
    response_model=APIResponse[TicketRules],
    summary="What a ticket allows",
    description=(
        "From the settings table: how long a closed ticket may be reopened, "
        "and the size, number and types of attachments. Uploads are checked "
        "against the same values."
    ),
)
async def ticket_rules(db: DbSession) -> APIResponse[TicketRules]:
    attachments = SupportAttachmentService(db)
    return success_response(
        data=TicketRules(
            reopen_days=await attachments.ticket_service.reopen_window_days(),
            max_upload_mb=await attachments.max_upload_mb(),
            max_attachments_per_ticket=await attachments.max_per_ticket(),
            allowed_extensions=await attachments.allowed_extensions(),
        ),
        message=Message("support.rules_fetched"),
    )


@router.post(
    "/tickets",
    response_model=APIResponse[TicketRead],
    status_code=status.HTTP_201_CREATED,
    dependencies=[can_create()],
    summary="Raise a ticket",
    description=(
        "The ticket opens at medium priority, `open`, under the next number "
        "of the year, e.g. `TKT-2026-000001`."
    ),
)
async def create_ticket(
    db: DbSession, user: CurrentUser, payload: TicketCreate
) -> APIResponse[TicketRead]:
    ticket = await SupportTicketService(db).create(payload, actor=user)
    return created_response(
        data=TicketRead.model_validate(ticket),
        message=Message("support.ticket_created", ticket_no=ticket.ticket_no),
    )


@router.get(
    "/tickets/by-no/{ticket_no}",
    response_model=APIResponse[TicketRead],
    summary="Get a ticket by its number",
)
async def get_ticket_by_no(
    db: DbSession,
    user: CurrentUser,
    ticket_no: Annotated[
        str, Path(max_length=TICKET_NO_MAX_LENGTH, description="E.g. TKT-2026-000001.")
    ],
) -> APIResponse[TicketRead]:
    ticket = await SupportTicketService(db).get_by_ticket_no(ticket_no, actor=user)
    return success_response(
        data=TicketRead.model_validate(ticket),
        message=Message("support.ticket_fetched"),
    )


@router.get(
    "/tickets/{ticket_id}",
    response_model=APIResponse[TicketDetail],
    summary="Get a ticket with its thread and history",
    description=(
        "Internal notes, and the timeline's lines about them, come only to "
        "callers holding `ticket.internal_note`; the assignment history only "
        "to the desk."
    ),
)
async def get_ticket(
    db: DbSession, user: CurrentUser, ticket_id: TicketId
) -> APIResponse[TicketDetail]:
    detail = await SupportTicketService(db).get_detail(ticket_id, actor=user)
    return success_response(
        data=TicketDetail(
            ticket=TicketRead.model_validate(detail["ticket"]),
            messages=[MessageRead.model_validate(m) for m in detail["messages"]],
            attachments=[
                AttachmentRead.model_validate(a) for a in detail["attachments"]
            ],
            activities=[ActivityRead.model_validate(a) for a in detail["activities"]],
            status_history=[
                StatusHistoryRead.model_validate(s) for s in detail["status_history"]
            ],
            assignments=[
                AssignmentRead.model_validate(a) for a in detail["assignments"]
            ],
            feedback=(
                FeedbackRead.model_validate(detail["feedback"])
                if detail["feedback"] is not None
                else None
            ),
        ),
        message=Message("support.ticket_fetched"),
    )


@router.patch(
    "/tickets/{ticket_id}",
    response_model=APIResponse[TicketRead],
    summary="Edit a ticket's subject, description or category",
    description=(
        "The requester while the ticket is being worked, the desk at any "
        "point. Only the fields sent change; resending one as it reads "
        "changes nothing."
    ),
)
async def update_ticket(
    db: DbSession, user: CurrentUser, ticket_id: TicketId, payload: TicketUpdate
) -> APIResponse[TicketRead]:
    ticket = await SupportTicketService(db).update(ticket_id, payload, actor=user)
    return success_response(
        data=TicketRead.model_validate(ticket),
        message=Message("support.ticket_updated"),
    )


@router.get(
    "/tickets/{ticket_id}/messages",
    response_model=APIResponse[list[MessageRead]],
    summary="Read a ticket's thread",
    description="Oldest first; internal notes only with `ticket.internal_note`.",
)
async def list_messages(
    db: DbSession, user: CurrentUser, ticket_id: TicketId
) -> APIResponse[list[MessageRead]]:
    messages = await SupportTicketService(db).list_messages(ticket_id, actor=user)
    return success_response(
        data=[MessageRead.model_validate(message) for message in messages],
        message=Message("support.messages_fetched"),
    )


@router.post(
    "/tickets/{ticket_id}/reply",
    response_model=APIResponse[MessageRead],
    status_code=status.HTTP_201_CREATED,
    dependencies=[can_reply()],
    summary="Reply to a ticket",
    description=(
        "Sets `last_reply_at`, adds to `total_replies`, and turns the ticket "
        "round: the desk answering leaves it `waiting_for_customer`, the "
        "requester answering hands it back (`in_progress`), and the "
        "requester writing back on a resolved ticket reopens it. A closed "
        "ticket takes no reply."
    ),
)
async def reply_to_ticket(
    db: DbSession, user: CurrentUser, ticket_id: TicketId, payload: MessageCreate
) -> APIResponse[MessageRead]:
    message = await SupportTicketService(db).reply(
        ticket_id, payload.message, actor=user
    )
    return created_response(
        data=MessageRead.model_validate(message),
        message=Message("support.reply_added"),
    )


@router.post(
    "/tickets/{ticket_id}/close",
    response_model=APIResponse[TicketRead],
    summary="Close a ticket",
    description="For its requester, its assignee and the whole desk.",
)
async def close_ticket(
    db: DbSession,
    user: CurrentUser,
    ticket_id: TicketId,
    payload: TicketClose | None = None,
) -> APIResponse[TicketRead]:
    ticket = await SupportTicketService(db).close(
        ticket_id, actor=user, remarks=payload.remarks if payload else None
    )
    return success_response(
        data=TicketRead.model_validate(ticket),
        message=Message("support.ticket_closed"),
    )


@router.post(
    "/tickets/{ticket_id}/reopen",
    response_model=APIResponse[TicketRead],
    summary="Reopen a resolved or closed ticket",
    description=(
        "Within `support_ticket_reopen_days` of closing, a setting; for the "
        "same people who may close it. A merged ticket stays closed."
    ),
)
async def reopen_ticket(
    db: DbSession,
    user: CurrentUser,
    ticket_id: TicketId,
    payload: TicketReopen | None = None,
) -> APIResponse[TicketRead]:
    ticket = await SupportTicketService(db).reopen(
        ticket_id, actor=user, reason=payload.reason if payload else None
    )
    return success_response(
        data=TicketRead.model_validate(ticket),
        message=Message("support.ticket_reopened"),
    )


@router.post(
    "/tickets/{ticket_id}/feedback",
    response_model=APIResponse[FeedbackRead],
    status_code=status.HTTP_201_CREATED,
    summary="Rate a finished ticket",
    description="Once per ticket, by its requester, once it is resolved or closed.",
)
async def submit_feedback(
    db: DbSession, user: CurrentUser, ticket_id: TicketId, payload: FeedbackCreate
) -> APIResponse[FeedbackRead]:
    feedback = await SupportTicketService(db).submit_feedback(
        ticket_id, payload, actor=user
    )
    return created_response(
        data=FeedbackRead.model_validate(feedback),
        message=Message("support.feedback_recorded"),
    )


# -- Attachments ---------------------------------------------------------------


@router.post(
    "/tickets/{ticket_id}/attachments",
    response_model=APIResponse[AttachmentRead],
    status_code=status.HTTP_201_CREATED,
    summary="Attach a file to a ticket",
    description=(
        "For whoever may reply, and the desk. The accepted types, the size "
        "and the number per ticket come from the settings table "
        "(`/support/ticket-rules`), and the file's first bytes must match "
        "its type. Kept out of the media library: only the download route "
        "hands it out."
    ),
)
async def upload_attachment(
    db: DbSession,
    user: CurrentUser,
    ticket_id: TicketId,
    file: Annotated[UploadFile, File(description="The file to attach.")],
    message_id: Annotated[
        uuid.UUID | None,
        Query(description="Attach it to this reply rather than the ticket."),
    ] = None,
) -> APIResponse[AttachmentRead]:
    attachment = await SupportAttachmentService(db).upload(
        ticket_id, file, actor=user, message_id=message_id
    )
    return created_response(
        data=AttachmentRead.model_validate(attachment),
        message=Message("support.attachment_uploaded"),
    )


@router.get(
    "/tickets/{ticket_id}/attachments",
    response_model=APIResponse[list[AttachmentRead]],
    summary="List a ticket's attachments",
)
async def list_attachments(
    db: DbSession, user: CurrentUser, ticket_id: TicketId
) -> APIResponse[list[AttachmentRead]]:
    attachments = await SupportAttachmentService(db).list_for_ticket(
        ticket_id, actor=user
    )
    return success_response(
        data=[AttachmentRead.model_validate(item) for item in attachments],
        message=Message("support.attachments_fetched"),
    )


@router.get(
    "/attachments/{attachment_id}/download",
    response_class=FileResponse,
    summary="Download an attachment",
    description=(
        "Served by the API, never from a public folder, so the caller's "
        "right to the ticket is checked on every fetch."
    ),
)
async def download_attachment(
    db: DbSession, user: CurrentUser, attachment_id: AttachmentId
) -> FileResponse:
    attachment, path = await SupportAttachmentService(db).open_for_download(
        attachment_id, actor=user
    )
    return FileResponse(
        path,
        filename=attachment.original_name,
        media_type=attachment.mime_type or "application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete(
    "/attachments/{attachment_id}",
    response_model=APIResponse[None],
    summary="Remove an attachment",
    description="The desk's, or the requester's for a file they attached.",
)
async def delete_attachment(
    db: DbSession, user: CurrentUser, attachment_id: AttachmentId
) -> APIResponse[None]:
    await SupportAttachmentService(db).delete(attachment_id, actor=user)
    return success_response(message=Message("support.attachment_removed"))
