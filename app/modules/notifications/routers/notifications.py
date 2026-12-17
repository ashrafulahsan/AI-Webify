"""Notifications as their authors manage them: write, send, measure.

Ported from bwin's `/admin/notifications`. Every route needs
`notification.view`, a dependency of the whole router, so a route added
later is guarded whether or not its author remembers; the stronger verbs
add their own code on top.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.notifications.constants import (
    DeliveryType,
    NotificationPriority,
    NotificationType,
)
from app.modules.notifications.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.notifications.schemas.notification import (
    NotificationCreate,
    NotificationDetail,
    NotificationRead,
    NotificationStatistics,
    NotificationSummary,
    NotificationUpdate,
    RecipientSummary,
)
from app.modules.notifications.services.notification import NotificationService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/notifications", tags=["Notifications"], dependencies=[can_view()]
)

NotificationId = Annotated[uuid.UUID, Path(description="Notification identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[NotificationSummary]],
    summary="List notifications",
    description=(
        "Newest first unless `sort_by` says otherwise. Search matches the "
        "title or short message as stored, in the default language. "
        "Withdrawn notifications are left out."
    ),
)
async def list_notifications(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    notification_type: Annotated[
        NotificationType | None, Query(description="`admin` or `system`.")
    ] = None,
    delivery_type: Annotated[
        DeliveryType | None, Query(description="How the audience was chosen.")
    ] = None,
    priority: Annotated[NotificationPriority | None, Query()] = None,
    created_by: Annotated[
        uuid.UUID | None, Query(description="The author's account id.")
    ] = None,
    is_active: Annotated[bool | None, Query(description="Switched on or off.")] = None,
    date_from: Annotated[
        datetime | None, Query(description="Created at or after this moment.")
    ] = None,
    date_to: Annotated[
        datetime | None, Query(description="Created at or before this moment.")
    ] = None,
) -> APIResponse[Page[NotificationSummary]]:
    notifications, total = await NotificationService(db).list_notifications(
        pagination,
        search=search.search,
        notification_type=notification_type,
        delivery_type=delivery_type,
        priority=priority,
        created_by=created_by,
        is_active=is_active,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [NotificationSummary.model_validate(item) for item in notifications],
        total,
        pagination,
        message=Message("notifications.notifications_fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[NotificationRead],
    status_code=status.HTTP_201_CREATED,
    summary="Send a notification",
    description=(
        "Writes the notification in the request language and resolves its "
        "audience in the same transaction: `global` reaches every active "
        "account, `role` the active holders of the roles in `target_ids`, "
        "`user` the accounts in `target_ids`. A role or account that does "
        "not exist is refused; an inactive account is skipped. With a "
        "future `publish_at` it is scheduled: recipients see it from then."
    ),
    dependencies=[can_create()],
)
async def create_notification(
    db: DbSession, actor: CurrentUser, payload: NotificationCreate
) -> APIResponse[NotificationRead]:
    notification = await NotificationService(db).create(payload, actor=actor)

    return created_response(
        data=NotificationRead.model_validate(notification),
        message=Message(
            "notifications.notification_sent", total=notification.total_recipients
        ),
    )


@router.get(
    "/{notification_id}",
    response_model=APIResponse[NotificationDetail],
    summary="Open a notification",
    description="The notification with its engagement, counted from its recipients.",
)
async def get_notification(
    db: DbSession, notification_id: NotificationId
) -> APIResponse[NotificationDetail]:
    service = NotificationService(db)
    notification = await service.get(notification_id)
    statistics = await service.statistics(notification_id)

    return success_response(
        data=NotificationDetail(
            notification=NotificationRead.model_validate(notification),
            statistics=statistics,
        ),
        message=Message("notifications.notification_fetched"),
    )


@router.get(
    "/{notification_id}/statistics",
    response_model=APIResponse[NotificationStatistics],
    summary="Measure a notification",
    description=(
        "Reads, details page views and archives, counted from the recipient "
        "rows rather than read off the notification's running totals."
    ),
)
async def notification_statistics(
    db: DbSession, notification_id: NotificationId
) -> APIResponse[NotificationStatistics]:
    statistics = await NotificationService(db).statistics(notification_id)

    return success_response(
        data=statistics, message=Message("notifications.statistics_fetched")
    )


@router.get(
    "/{notification_id}/recipients",
    response_model=APIResponse[Page[RecipientSummary]],
    summary="List a notification's recipients",
    description="Who received it and what each did with it, newest first.",
)
async def list_recipients(
    db: DbSession,
    pagination: PaginationDep,
    notification_id: NotificationId,
    is_read: Annotated[bool | None, Query(description="Read or unread.")] = None,
) -> APIResponse[Page[RecipientSummary]]:
    recipients, total = await NotificationService(db).list_recipients(
        notification_id, pagination, is_read=is_read
    )

    return paginated_response(
        [RecipientSummary.model_validate(recipient) for recipient in recipients],
        total,
        pagination,
        message=Message("notifications.recipients_fetched"),
    )


@router.patch(
    "/{notification_id}",
    response_model=APIResponse[NotificationRead],
    summary="Change a notification",
    description=(
        "Only the fields sent change. Before publication anything may, and "
        "a new audience is resolved again from scratch. Once published, "
        "only `is_active`, `expires_at` and `priority` may - plus the "
        "wording in a language that has none of its own yet, which "
        "translates it."
    ),
    dependencies=[can_update()],
)
async def update_notification(
    db: DbSession,
    actor: CurrentUser,
    notification_id: NotificationId,
    payload: NotificationUpdate,
) -> APIResponse[NotificationRead]:
    notification = await NotificationService(db).update(
        notification_id, payload, actor=actor
    )

    return success_response(
        data=NotificationRead.model_validate(notification),
        message=Message("notifications.notification_updated"),
    )


@router.delete(
    "/{notification_id}",
    response_model=APIResponse[None],
    summary="Withdraw a notification",
    description=(
        "Soft delete: it leaves every recipient's list at once, and the "
        "rows stay for a restore."
    ),
    dependencies=[can_delete()],
)
async def delete_notification(
    db: DbSession, actor: CurrentUser, notification_id: NotificationId
) -> APIResponse[None]:
    await NotificationService(db).delete(notification_id, actor=actor)

    return deleted_response(Message("notifications.notification_deleted"))


@router.post(
    "/{notification_id}/restore",
    response_model=APIResponse[NotificationRead],
    summary="Restore a withdrawn notification",
    description="Every recipient sees it again, read or unread as they left it.",
    dependencies=[can_delete()],
)
async def restore_notification(
    db: DbSession, actor: CurrentUser, notification_id: NotificationId
) -> APIResponse[NotificationRead]:
    notification = await NotificationService(db).restore(notification_id, actor=actor)

    return success_response(
        data=NotificationRead.model_validate(notification),
        message=Message("notifications.notification_restored"),
    )
