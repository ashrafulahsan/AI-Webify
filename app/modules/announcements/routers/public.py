"""What the website shows: the caller's active announcements.

The website asks, on every page, what to put in its popup, header bar and
footer bar. A visitor has no account and a customer no `announcement.*`
grant, so this is its own router, marked `public()`, rather than an
exception carved into the guarded `/announcements` router.
"""

from fastapi import APIRouter

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.announcements.schemas.announcement import (
    ActiveAnnouncements,
    AnnouncementPublicRead,
)
from app.modules.announcements.services.announcement import AnnouncementService
from app.modules.auth.dependencies import OptionalUser
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/public/announcements",
    tags=["Public - Announcements"],
    dependencies=[public()],
)


@router.get(
    "",
    response_model=APIResponse[ActiveAnnouncements],
    summary="Active announcements for the caller",
    description=(
        "The one active announcement per placement - `popup`, `header`, "
        "`footer` - for whoever is asking, or `null` where there is none, in "
        "the request language.\n\n"
        "Without a token the caller is a guest and gets the announcements "
        "marked for guests. With one, they get the announcements addressed "
        "to a role they hold (the highest role wins when several match), and "
        "not the guest ones. An invalid token is a 401 rather than being "
        "treated as a guest.\n\n"
        "Dismissal is the client's to remember: when `is_dismissible` is "
        "true, store the `id` and `updated_at` the visitor closed, and show "
        "the announcement again once either changes."
    ),
)
async def get_active_announcements(
    db: DbSession, user: OptionalUser
) -> APIResponse[ActiveAnnouncements]:
    current = await AnnouncementService(db).current_for(user)
    return success_response(
        data=ActiveAnnouncements(
            **{
                placement: AnnouncementPublicRead.model_validate(announcement)
                for placement, announcement in current.items()
            }
        ),
        message=Message("announcements.active_fetched"),
    )
