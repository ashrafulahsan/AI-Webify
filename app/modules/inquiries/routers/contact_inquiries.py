"""The inbox: contact inquiries, for the staff who answer them.

Ported from bwin's `/admin/contact-inquiries`. Every route needs
`inquiry.view`, a dependency of the whole router, so a route added later is
guarded whether or not its author remembers; the stronger verbs add their
own code on top.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.inquiries.constants import (
    INQUIRY_TYPE_MAX_LENGTH,
    InquiryStatus,
    InterestedIn,
)
from app.modules.inquiries.permissions import can_delete, can_update, can_view
from app.modules.inquiries.schemas.contact_inquiry import (
    InquiryRead,
    InquiryStatistics,
    InquiryStatusUpdate,
    InquirySummary,
    InquiryUpdate,
    form_type_from_url,
)
from app.modules.inquiries.services.contact_inquiry import ContactInquiryService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/contact-inquiries", tags=["Contact Inquiries"], dependencies=[can_view()]
)

InquiryId = Annotated[uuid.UUID, Path(description="Inquiry identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[InquirySummary]],
    summary="List contact inquiries",
    description=(
        "Newest first unless `sort_by` says otherwise. Search matches the "
        "name, email or phone. `interested_in` matches every inquiry that "
        "picked that option, alone or with others; `type` is a form's page "
        "segment, e.g. `contact-us`. Internal notes are left out of the "
        "listing: open one inquiry to read them."
    ),
)
async def list_inquiries(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    inquiry_status: Annotated[
        InquiryStatus | None, Query(alias="status", description="Handling state.")
    ] = None,
    interested_in: Annotated[
        InterestedIn | None,
        Query(description="Inquiries that picked this option, among others."),
    ] = None,
    form_type: Annotated[
        str | None,
        Query(
            alias="type",
            max_length=INQUIRY_TYPE_MAX_LENGTH,
            description="Which form, e.g. `contact-us`.",
        ),
    ] = None,
    is_read: Annotated[bool | None, Query(description="Read or unread.")] = None,
    open_only: Annotated[
        bool, Query(description="Leave out converted, closed and spam.")
    ] = False,
    date_from: Annotated[
        datetime | None, Query(description="Submitted at or after this moment.")
    ] = None,
    date_to: Annotated[
        datetime | None, Query(description="Submitted at or before this moment.")
    ] = None,
) -> APIResponse[Page[InquirySummary]]:
    inquiries, total = await ContactInquiryService(db).list_inquiries(
        pagination,
        search=search.search,
        status=inquiry_status,
        interested_in=interested_in,
        form_type=form_type_from_url(form_type) if form_type else None,
        is_read=is_read,
        open_only=open_only,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [InquirySummary.model_validate(inquiry) for inquiry in inquiries],
        total,
        pagination,
        message=Message("inquiries.inquiries_fetched"),
    )


@router.get(
    "/statistics",
    response_model=APIResponse[InquiryStatistics],
    summary="Count contact inquiries",
    description=(
        "Live inquiries in total, unread and still open, and per status, "
        "option and form. An inquiry that picked several options counts "
        "towards each."
    ),
)
async def inquiry_statistics(db: DbSession) -> APIResponse[InquiryStatistics]:
    statistics = await ContactInquiryService(db).statistics()

    return success_response(
        data=statistics, message=Message("inquiries.statistics_fetched")
    )


@router.get(
    "/{inquiry_id}",
    response_model=APIResponse[InquiryRead],
    summary="Open a contact inquiry",
    description=(
        "Opening an unread inquiry marks it read, with `read_at` and "
        "`read_by`. Every opening is written to the activity log: who looked "
        "at a member of the public's contact details is worth knowing."
    ),
)
async def get_inquiry(
    db: DbSession, actor: CurrentUser, inquiry_id: InquiryId
) -> APIResponse[InquiryRead]:
    inquiry = await ContactInquiryService(db).open(inquiry_id, actor=actor)

    return success_response(
        data=InquiryRead.model_validate(inquiry),
        message=Message("inquiries.inquiry_fetched"),
    )


@router.patch(
    "/{inquiry_id}/status",
    response_model=APIResponse[InquiryRead],
    summary="Change a contact inquiry's status",
    description=(
        "Moves the inquiry along, and replaces the internal note if `notes` "
        "is sent: leave it out to keep the note, send null to clear it."
    ),
    dependencies=[can_update()],
)
async def update_inquiry_status(
    db: DbSession,
    actor: CurrentUser,
    inquiry_id: InquiryId,
    payload: InquiryStatusUpdate,
) -> APIResponse[InquiryRead]:
    inquiry = await ContactInquiryService(db).change_status(
        inquiry_id, payload, actor=actor
    )

    return success_response(
        data=InquiryRead.model_validate(inquiry),
        message=Message("inquiries.status_updated"),
    )


@router.patch(
    "/{inquiry_id}",
    response_model=APIResponse[InquiryRead],
    summary="Correct a contact inquiry",
    description=(
        "For what a visitor mistyped, once they have been asked. Only the "
        "fields sent change, cleaned as the form cleans them."
    ),
    dependencies=[can_update()],
)
async def update_inquiry(
    db: DbSession, actor: CurrentUser, inquiry_id: InquiryId, payload: InquiryUpdate
) -> APIResponse[InquiryRead]:
    inquiry = await ContactInquiryService(db).update(inquiry_id, payload, actor=actor)

    return success_response(
        data=InquiryRead.model_validate(inquiry),
        message=Message("inquiries.inquiry_updated"),
    )


@router.post(
    "/{inquiry_id}/unread",
    response_model=APIResponse[InquiryRead],
    summary="Mark a contact inquiry unread",
    dependencies=[can_update()],
)
async def mark_inquiry_unread(
    db: DbSession, actor: CurrentUser, inquiry_id: InquiryId
) -> APIResponse[InquiryRead]:
    inquiry = await ContactInquiryService(db).mark_unread(inquiry_id, actor=actor)

    return success_response(
        data=InquiryRead.model_validate(inquiry),
        message=Message("inquiries.marked_unread"),
    )


@router.delete(
    "/{inquiry_id}",
    response_model=APIResponse[None],
    summary="Delete a contact inquiry",
    description="Soft delete: the row stays, so the removal is auditable.",
    dependencies=[can_delete()],
)
async def delete_inquiry(
    db: DbSession, actor: CurrentUser, inquiry_id: InquiryId
) -> APIResponse[None]:
    await ContactInquiryService(db).delete(inquiry_id, actor=actor)

    return deleted_response(Message("inquiries.inquiry_deleted"))


@router.post(
    "/{inquiry_id}/restore",
    response_model=APIResponse[InquiryRead],
    summary="Restore a deleted contact inquiry",
    dependencies=[can_delete()],
)
async def restore_inquiry(
    db: DbSession, actor: CurrentUser, inquiry_id: InquiryId
) -> APIResponse[InquiryRead]:
    inquiry = await ContactInquiryService(db).restore(inquiry_id, actor=actor)

    return success_response(
        data=InquiryRead.model_validate(inquiry),
        message=Message("inquiries.inquiry_restored"),
    )
