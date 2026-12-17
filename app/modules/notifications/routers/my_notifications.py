"""Self-service notifications: what was sent to me.

Holding a valid access token is the whole check, as for `/my-activity-logs`:
every route acts on the caller's own recipient row, and the account always
comes from the token. A notification sent to someone else is not found
here, rather than forbidden, so an id tells a stranger nothing.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.notifications.schemas.notification import (
    MarkAllReadResult,
    MyNotification,
    MyNotificationDetail,
    UnreadCount,
)
from app.modules.notifications.services.user_notification import (
    UserNotificationService,
)
from app.shared.access.markers import own_account
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/my-notifications", tags=["My Notifications"], dependencies=[own_account()]
)

NotificationId = Annotated[uuid.UUID, Path(description="The notification's id.")]


@router.get(
    "",
    response_model=APIResponse[Page[MyNotification]],
    summary="List your notifications",
    description=(
        "Newest first: those on display now - active, published, not "
        "withdrawn - and not expired unless `include_expired` is set. "
        "Archived ones are left out by default; `is_archived=true` lists "
        "only them."
    ),
)
async def list_my_notifications(
    db: DbSession,
    user: CurrentUser,
    pagination: PaginationDep,
    is_read: Annotated[bool | None, Query(description="Read or unread only.")] = None,
    is_archived: Annotated[
        bool, Query(description="List the archived ones instead.")
    ] = False,
    include_expired: Annotated[
        bool, Query(description="Include those past their expiry.")
    ] = False,
) -> APIResponse[Page[MyNotification]]:
    recipients, total = await UserNotificationService(db).list_for_user(
        user.id,
        pagination,
        is_read=is_read,
        is_archived=is_archived,
        include_expired=include_expired,
    )

    return paginated_response(
        [MyNotification.from_recipient(recipient) for recipient in recipients],
        total,
        pagination,
        message=Message("notifications.my_notifications_fetched"),
    )


@router.get(
    "/unread-count",
    response_model=APIResponse[UnreadCount],
    summary="Count your unread notifications",
    description="The badge: unread, not archived, on display and not expired.",
)
async def unread_count(db: DbSession, user: CurrentUser) -> APIResponse[UnreadCount]:
    count = await UserNotificationService(db).unread_count(user.id)

    return success_response(
        data=UnreadCount(count=count),
        message=Message("notifications.unread_count_fetched"),
    )


@router.post(
    "/mark-all-read",
    response_model=APIResponse[MarkAllReadResult],
    summary="Mark all your notifications read",
    description="Every unread one on display, archived ones included.",
)
async def mark_all_read(
    db: DbSession, user: CurrentUser
) -> APIResponse[MarkAllReadResult]:
    marked = await UserNotificationService(db).mark_all_read(user)

    return success_response(
        data=MarkAllReadResult(marked=marked),
        message=Message("notifications.all_marked_read", count=marked),
    )


@router.get(
    "/{notification_id}",
    response_model=APIResponse[MyNotificationDetail],
    summary="Open one of your notifications",
    description=(
        "Opening it marks it read. With `details_view` (the default) it "
        "also counts as a visit to its details page; pass false when only "
        "the list's preview opened it."
    ),
)
async def get_my_notification(
    db: DbSession,
    user: CurrentUser,
    notification_id: NotificationId,
    details_view: Annotated[
        bool, Query(description="Whether this opening is a details page visit.")
    ] = True,
) -> APIResponse[MyNotificationDetail]:
    recipient = await UserNotificationService(db).open(
        notification_id, user, details_view=details_view
    )

    return success_response(
        data=MyNotificationDetail.from_recipient(recipient),
        message=Message("notifications.my_notification_fetched"),
    )


@router.post(
    "/{notification_id}/mark-read",
    response_model=APIResponse[MyNotification],
    summary="Mark one of your notifications read",
    description="A read without a details page visit.",
)
async def mark_read(
    db: DbSession, user: CurrentUser, notification_id: NotificationId
) -> APIResponse[MyNotification]:
    recipient = await UserNotificationService(db).mark_read(notification_id, user)

    return success_response(
        data=MyNotification.from_recipient(recipient),
        message=Message("notifications.marked_read"),
    )


@router.post(
    "/{notification_id}/archive",
    response_model=APIResponse[MyNotification],
    summary="Archive one of your notifications",
    description="Puts it away from the list; it stays readable among the archived.",
)
async def archive(
    db: DbSession, user: CurrentUser, notification_id: NotificationId
) -> APIResponse[MyNotification]:
    recipient = await UserNotificationService(db).archive(notification_id, user)

    return success_response(
        data=MyNotification.from_recipient(recipient),
        message=Message("notifications.archived"),
    )


@router.post(
    "/{notification_id}/unarchive",
    response_model=APIResponse[MyNotification],
    summary="Unarchive one of your notifications",
    description="Brings it back to the list.",
)
async def unarchive(
    db: DbSession, user: CurrentUser, notification_id: NotificationId
) -> APIResponse[MyNotification]:
    recipient = await UserNotificationService(db).archive(
        notification_id, user, archived=False
    )

    return success_response(
        data=MyNotification.from_recipient(recipient),
        message=Message("notifications.unarchived"),
    )
