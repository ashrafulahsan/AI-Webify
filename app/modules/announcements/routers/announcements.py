"""Announcements as the admin panel manages them.

Ported from bwin's `/announcements`. Every route needs `announcement.view`,
a dependency of the whole router, so a route added later is guarded whether
or not its author remembers; the stronger verbs add their own code on top.
The image comes from the media library: chosen there (which needs
`media.view`) or uploaded into it from here (which needs `media.create`).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, UploadFile, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.announcements.constants import (
    AnnouncementContentType,
    AnnouncementPlacement,
)
from app.modules.announcements.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.announcements.schemas.announcement import (
    AnnouncementCreate,
    AnnouncementImageChoice,
    AnnouncementRead,
    AnnouncementUpdate,
)
from app.modules.announcements.services.announcement import AnnouncementService
from app.modules.auth.dependencies import CurrentUser
from app.modules.media.dependencies import StorageDep
from app.modules.media.permissions import can_create as can_upload_media
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/announcements", tags=["Announcements"], dependencies=[can_view()]
)

AnnouncementId = Annotated[uuid.UUID, Path(description="Announcement identifier.")]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]
One = APIResponse[AnnouncementRead]

REPLACES = (
    "Each audience sees one active announcement per placement: any other "
    "active announcement in the same placement that shares an audience "
    "(guests, or a role) is deactivated."
)


@router.get(
    "",
    response_model=APIResponse[Page[AnnouncementRead]],
    summary="List announcements",
    description=(
        "Newest first unless `sort_by` says otherwise. Search matches the "
        "title, content or button text as stored, in the default language."
    ),
)
async def list_announcements(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    placement: Annotated[AnnouncementPlacement | None, Query()] = None,
    content_type: Annotated[AnnouncementContentType | None, Query()] = None,
    is_active: Annotated[bool | None, Query(description="Switched on or off.")] = None,
    for_guests: Annotated[
        bool | None, Query(description="Shown, or not, to visitors not signed in.")
    ] = None,
    include_deleted: Annotated[
        bool, Query(description="Include deleted announcements.")
    ] = False,
) -> APIResponse[Page[AnnouncementRead]]:
    items, total = await AnnouncementService(db).list_announcements(
        pagination,
        search=search.search,
        placement=placement,
        content_type=content_type,
        is_active=is_active,
        for_guests=for_guests,
        include_deleted=include_deleted,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )
    return paginated_response(
        [AnnouncementRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("announcements.announcements_fetched"),
    )


@router.post(
    "",
    response_model=One,
    status_code=status.HTTP_201_CREATED,
    dependencies=[can_create()],
    summary="Create an announcement",
    description=(
        "Written in the request language. The audience is `for_guests` "
        "and/or `role_ids` - at least one. `button_text` and `button_link` go "
        "together. Send `is_active: true` to activate on save; that needs "
        "`content` for a `text` announcement and `image_media_id` for an "
        "`image` one. " + REPLACES
    ),
)
async def create_announcement(
    db: DbSession, actor: CurrentUser, payload: AnnouncementCreate
) -> One:
    announcement = await AnnouncementService(db).create(payload, actor=actor)
    return created_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_created"),
    )


@router.get("/{announcement_id}", response_model=One, summary="Get an announcement")
async def get_announcement(db: DbSession, announcement_id: AnnouncementId) -> One:
    announcement = await AnnouncementService(db).get(announcement_id)
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_fetched"),
    )


@router.patch(
    "/{announcement_id}",
    response_model=One,
    dependencies=[can_update()],
    summary="Update an announcement",
    description=(
        "Only the fields sent change, in the request language. `role_ids`, "
        "when sent, replaces the whole list. " + REPLACES
    ),
)
async def update_announcement(
    db: DbSession,
    actor: CurrentUser,
    announcement_id: AnnouncementId,
    payload: AnnouncementUpdate,
) -> One:
    announcement = await AnnouncementService(db).update(
        announcement_id, payload, actor=actor
    )
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_updated"),
    )


@router.post(
    "/{announcement_id}/activate",
    response_model=One,
    dependencies=[can_update()],
    summary="Activate an announcement",
    description="Refused (409) when it is already active. " + REPLACES,
)
async def activate_announcement(
    db: DbSession, actor: CurrentUser, announcement_id: AnnouncementId
) -> One:
    announcement = await AnnouncementService(db).activate(announcement_id, actor=actor)
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_activated"),
    )


@router.post(
    "/{announcement_id}/deactivate",
    response_model=One,
    dependencies=[can_update()],
    summary="Deactivate an announcement",
    description="Refused (409) when it is not active.",
)
async def deactivate_announcement(
    db: DbSession, actor: CurrentUser, announcement_id: AnnouncementId
) -> One:
    announcement = await AnnouncementService(db).deactivate(
        announcement_id, actor=actor
    )
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_deactivated"),
    )


@router.post(
    "/{announcement_id}/image",
    response_model=One,
    dependencies=[can_update(), can_upload_media()],
    summary="Upload an announcement's image",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "announcement's, in one step; needs `media.create` as well. The image "
        "it replaces stays in the library. To use an image already there, "
        "`PUT` its id here instead."
    ),
)
async def set_announcement_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    announcement_id: AnnouncementId,
    file: ImageFile,
) -> One:
    announcement = await AnnouncementService(db).set_image(
        announcement_id, file, storage, actor=actor
    )
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.image_updated"),
    )


@router.put(
    "/{announcement_id}/image",
    response_model=One,
    dependencies=[can_update()],
    summary="Choose an announcement's image from the media library",
    description=(
        "Makes an image already in the library the announcement's, as the "
        "picker popup's choice - the popup lists them with "
        "`GET /media/picker?accept=image`. Needs `media.view` as well, at a "
        "scope that reaches the file. The image it replaces stays in the "
        "library."
    ),
)
async def choose_announcement_image(
    db: DbSession,
    actor: CurrentUser,
    announcement_id: AnnouncementId,
    payload: AnnouncementImageChoice,
) -> One:
    announcement = await AnnouncementService(db).choose_image(
        announcement_id, payload.media_id, actor=actor
    )
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.image_updated"),
    )


@router.delete(
    "/{announcement_id}/image",
    response_model=One,
    dependencies=[can_update()],
    summary="Remove an announcement's image",
    description=(
        "The file stays in the media library. Refused (409) while an active "
        "`image` announcement shows it."
    ),
)
async def clear_announcement_image(
    db: DbSession, actor: CurrentUser, announcement_id: AnnouncementId
) -> One:
    announcement = await AnnouncementService(db).clear_image(
        announcement_id, actor=actor
    )
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.image_removed"),
    )


@router.delete(
    "/{announcement_id}",
    response_model=APIResponse[None],
    dependencies=[can_delete()],
    summary="Delete an announcement",
    description="A soft delete; it is switched off as it goes.",
)
async def delete_announcement(
    db: DbSession, actor: CurrentUser, announcement_id: AnnouncementId
) -> APIResponse[None]:
    await AnnouncementService(db).delete(announcement_id, actor=actor)
    return deleted_response(Message("announcements.announcement_deleted"))


@router.post(
    "/{announcement_id}/restore",
    response_model=One,
    dependencies=[can_delete()],
    summary="Restore an announcement",
    description=(
        "Comes back deactivated. An image that went to the trash meanwhile "
        "is let go."
    ),
)
async def restore_announcement(
    db: DbSession, actor: CurrentUser, announcement_id: AnnouncementId
) -> One:
    announcement = await AnnouncementService(db).restore(announcement_id, actor=actor)
    return success_response(
        data=AnnouncementRead.model_validate(announcement),
        message=Message("announcements.announcement_restored"),
    )
