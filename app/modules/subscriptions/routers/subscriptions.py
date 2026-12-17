"""The newsletter's list, for the staff who run it.

Ported from bwin's `/subscriptions`. Every route needs `subscription.view`,
a dependency of the whole router, so a route added later is guarded whether
or not its author remembers; the stronger verbs add their own code on top.
The visitor's half lives in `newsletter.py`, behind its own prefix.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.constants import Language
from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.subscriptions.constants import (
    SUBSCRIPTION_EMAIL_MAX_LENGTH,
    SUBSCRIPTION_SOURCE_MAX_LENGTH,
    SubscriptionStatus,
)
from app.modules.subscriptions.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.subscriptions.schemas.subscription import (
    AdminUnsubscribe,
    SubscriptionCreate,
    SubscriptionRead,
    SubscriptionStatistics,
    SubscriptionSummary,
    SubscriptionUpdate,
)
from app.modules.subscriptions.services.subscription import SubscriptionService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/subscriptions",
    tags=["Subscriptions"],
    dependencies=[can_view()],
)

SubscriptionId = Annotated[uuid.UUID, Path(description="Subscription identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[SubscriptionSummary]],
    summary="List newsletter subscriptions",
    description=(
        "Newest first unless `sort_by` says otherwise; search matches the "
        "address or the name. Every filter is optional and they combine. "
        "`mailable_only=true` is the one to use before a send: confirmed "
        "addresses only, which is not every row."
    ),
)
async def list_subscriptions(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    subscription_status: Annotated[
        SubscriptionStatus | None,
        Query(alias="status", description="Only addresses in this state."),
    ] = None,
    source: Annotated[
        str | None,
        Query(
            max_length=SUBSCRIPTION_SOURCE_MAX_LENGTH,
            description="Only signups from this source.",
        ),
    ] = None,
    language: Annotated[
        Language | None, Query(description="Only addresses written to in this.")
    ] = None,
    mailable_only: Annotated[
        bool, Query(description="Only addresses a send may reach.")
    ] = False,
) -> APIResponse[Page[SubscriptionSummary]]:
    items, total = await SubscriptionService(db).list_subscriptions(
        pagination,
        search=search.search,
        status=subscription_status,
        source=source,
        language=language.value if language else None,
        mailable_only=mailable_only,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [SubscriptionSummary.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("subscriptions.subscriptions_fetched"),
    )


@router.get(
    "/statistics",
    response_model=APIResponse[SubscriptionStatistics],
    summary="Count newsletter subscriptions",
    description=(
        "Live subscriptions in total, per status and per source, counted in "
        "the database. `mailable` is the number a send would reach."
    ),
)
async def subscription_statistics(
    db: DbSession,
) -> APIResponse[SubscriptionStatistics]:
    statistics = await SubscriptionService(db).statistics()

    return success_response(
        data=statistics, message=Message("subscriptions.statistics_fetched")
    )


@router.get(
    "/by-email/{email}",
    response_model=APIResponse[SubscriptionRead],
    summary="Find a newsletter subscription by address",
    description=(
        "Matches whatever the casing. A deleted subscription still holds its "
        "address, so adding it again is refused; `include_deleted` finds "
        "that row, to restore it."
    ),
)
async def get_subscription_by_email(
    db: DbSession,
    email: Annotated[
        str,
        Path(max_length=SUBSCRIPTION_EMAIL_MAX_LENGTH, description="The address."),
    ],
    include_deleted: Annotated[
        bool, Query(description="Also match a deleted subscription.")
    ] = False,
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).get_by_email(
        email, include_deleted=include_deleted
    )

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_fetched"),
    )


@router.get(
    "/{subscription_id}",
    response_model=APIResponse[SubscriptionRead],
    summary="Get a newsletter subscription",
)
async def get_subscription(
    db: DbSession, subscription_id: SubscriptionId
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).get(subscription_id)

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[SubscriptionRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add a newsletter subscription",
    description=(
        "Adds an address already confirmed, and sends nothing: an "
        "administrator entering an address asserts that it asked to be "
        "here, and the activity log records who asserted it. An address on "
        "the list, or held by a deleted subscription, is `409`."
    ),
    dependencies=[can_create()],
)
async def create_subscription(
    db: DbSession, actor: CurrentUser, payload: SubscriptionCreate
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).create(payload, actor=actor)

    return created_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_created"),
    )


@router.patch(
    "/{subscription_id}",
    response_model=APIResponse[SubscriptionRead],
    summary="Correct a newsletter subscription",
    description=(
        "Corrects the address, name, source or language; only the fields "
        "sent change. The status is not set here: joining and leaving have "
        "their own routes, so every move is attributable."
    ),
    dependencies=[can_update()],
)
async def update_subscription(
    db: DbSession,
    actor: CurrentUser,
    subscription_id: SubscriptionId,
    payload: SubscriptionUpdate,
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).update(
        subscription_id, payload, actor=actor
    )

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_updated"),
    )


@router.post(
    "/{subscription_id}/subscribe",
    response_model=APIResponse[SubscriptionRead],
    summary="Confirm a newsletter subscription by hand",
    description=(
        "For an address that asked in person or by reply, and for a pending "
        "signup whose confirmation email never reached it. Already "
        "subscribed is `409`."
    ),
    dependencies=[can_update()],
)
async def subscribe_by_hand(
    db: DbSession, actor: CurrentUser, subscription_id: SubscriptionId
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).mark_subscribed(
        subscription_id, actor=actor
    )

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_confirmed"),
    )


@router.post(
    "/{subscription_id}/unsubscribe",
    response_model=APIResponse[SubscriptionRead],
    summary="Unsubscribe an address on request",
    description=(
        "For somebody who asked to be taken off rather than following the "
        "link. The row is kept, set to unsubscribed: deleting it would let "
        "the next import put the address back. Already unsubscribed is "
        "`409`."
    ),
    dependencies=[can_update()],
)
async def unsubscribe_by_hand(
    db: DbSession,
    actor: CurrentUser,
    subscription_id: SubscriptionId,
    payload: AdminUnsubscribe,
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).mark_unsubscribed(
        subscription_id, reason=payload.reason, actor=actor
    )

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_unsubscribed"),
    )


@router.post(
    "/{subscription_id}/bounced",
    response_model=APIResponse[SubscriptionRead],
    summary="Mark an address as bouncing",
    description=(
        "Keeps an address that mail keeps failing to reach out of every "
        "send. Already bouncing is `409`."
    ),
    dependencies=[can_update()],
)
async def mark_bounced(
    db: DbSession, actor: CurrentUser, subscription_id: SubscriptionId
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).mark_bounced(
        subscription_id, actor=actor
    )

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_bounced"),
    )


@router.delete(
    "/{subscription_id}",
    response_model=APIResponse[None],
    summary="Delete a newsletter subscription",
    description=(
        "Soft delete, for a row that should not have been created. Not how "
        "somebody leaves the list: use `/unsubscribe`, which keeps the "
        "record of their request."
    ),
    dependencies=[can_delete()],
)
async def delete_subscription(
    db: DbSession, actor: CurrentUser, subscription_id: SubscriptionId
) -> APIResponse[None]:
    await SubscriptionService(db).delete(subscription_id, actor=actor)

    return deleted_response(Message("subscriptions.subscription_deleted"))


@router.post(
    "/{subscription_id}/restore",
    response_model=APIResponse[SubscriptionRead],
    summary="Restore a deleted newsletter subscription",
    dependencies=[can_delete()],
)
async def restore_subscription(
    db: DbSession, actor: CurrentUser, subscription_id: SubscriptionId
) -> APIResponse[SubscriptionRead]:
    subscription = await SubscriptionService(db).restore(subscription_id, actor=actor)

    return success_response(
        data=SubscriptionRead.model_validate(subscription),
        message=Message("subscriptions.subscription_restored"),
    )
