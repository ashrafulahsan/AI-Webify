"""Settings endpoints: the admin panel's settings screen.

Every route needs `setting.view`; writes need their own code as well - see
[permissions.py](../permissions.py). A secret's value always comes back
masked. Fixed paths (`/groups`) are declared before `/{key}`, and `groups`
cannot be a setting's key.
"""

from typing import Annotated

from fastapi import APIRouter, File, Path, UploadFile, status

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.media.dependencies import StorageDep
from app.modules.media.permissions import can_create as can_upload_media
from app.modules.settings.labels import group_title
from app.modules.settings.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.settings.schemas.setting import (
    SettingBulkUpdate,
    SettingCreate,
    SettingGroupRead,
    SettingRead,
    SettingReorder,
    SettingValueUpdate,
    SettingVisibilityUpdate,
)
from app.modules.settings.services.setting import SettingService
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    success_response,
)

router = APIRouter(prefix="/settings", tags=["Settings"], dependencies=[can_view()])

SettingKey = Annotated[str, Path(description="The setting's key, e.g. `site_name`.")]
GroupName = Annotated[str, Path(description="A settings group, e.g. `general`.")]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]


def _many(settings: list) -> list[SettingRead]:
    return [SettingRead.model_validate(setting) for setting in settings]


@router.get(
    "",
    response_model=APIResponse[list[SettingRead]],
    summary="List every setting",
    description=(
        "Group by group - the built-in groups first - each in its order. "
        "Secret values come back masked."
    ),
)
async def list_settings(db: DbSession) -> APIResponse[list[SettingRead]]:
    settings = await SettingService(db).list_all()

    return success_response(data=_many(settings), message=Message("settings.fetched"))


@router.post(
    "",
    response_model=APIResponse[SettingRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add a setting of your own",
    description=(
        "Placed at the end of its group, which may be a new one. The label "
        "and description are written in the request language. A secret must "
        "be a text setting, and cannot be public or translated."
    ),
    dependencies=[can_create()],
)
async def create_setting(
    db: DbSession, actor: CurrentUser, payload: SettingCreate
) -> APIResponse[SettingRead]:
    setting = await SettingService(db).create(payload, actor=actor)

    return created_response(
        data=SettingRead.model_validate(setting), message=Message("settings.created")
    )


@router.patch(
    "",
    response_model=APIResponse[list[SettingRead]],
    summary="Change several settings at once",
    description=(
        "What a settings form saves. An unknown key or one bad value refuses "
        "the whole request, so a typo cannot leave half the form applied. "
        "Settings sent unchanged are left alone. Returns the settings sent."
    ),
    dependencies=[can_update()],
)
async def update_settings(
    db: DbSession, actor: CurrentUser, payload: SettingBulkUpdate
) -> APIResponse[list[SettingRead]]:
    settings = await SettingService(db).set_many(payload.values, actor=actor)

    return success_response(
        data=_many(settings), message=Message("settings.bulk_updated")
    )


@router.get(
    "/groups",
    response_model=APIResponse[list[SettingGroupRead]],
    summary="List the settings groups",
    description=(
        "The sections of the settings screen: every group a setting belongs "
        "to, the built-in ones first, with how many settings each holds."
    ),
)
async def list_setting_groups(db: DbSession) -> APIResponse[list[SettingGroupRead]]:
    totals = await SettingService(db).groups()

    return success_response(
        data=[
            SettingGroupRead(group=group, label=group_title(group), total=total)
            for group, total in totals
        ],
        message=Message("settings.groups_fetched"),
    )


@router.get(
    "/groups/{group}",
    response_model=APIResponse[list[SettingRead]],
    summary="List one group's settings",
    description="In their order. A group no setting belongs to is a 404.",
)
async def list_group_settings(
    db: DbSession, group: GroupName
) -> APIResponse[list[SettingRead]]:
    settings = await SettingService(db).list_group(group)

    return success_response(data=_many(settings), message=Message("settings.fetched"))


@router.put(
    "/groups/{group}/order",
    response_model=APIResponse[list[SettingRead]],
    summary="Reorder a group's settings",
    description="Send every key of the group once, in the new order.",
    dependencies=[can_update()],
)
async def reorder_group_settings(
    db: DbSession, group: GroupName, payload: SettingReorder
) -> APIResponse[list[SettingRead]]:
    settings = await SettingService(db).reorder(group, payload.keys)

    return success_response(data=_many(settings), message=Message("settings.reordered"))


@router.get(
    "/{key}",
    response_model=APIResponse[SettingRead],
    summary="Get one setting",
)
async def get_setting(db: DbSession, key: SettingKey) -> APIResponse[SettingRead]:
    setting = await SettingService(db).get(key)

    return success_response(
        data=SettingRead.model_validate(setting),
        message=Message("settings.setting_fetched"),
    )


@router.put(
    "/{key}",
    response_model=APIResponse[SettingRead],
    summary="Change one setting",
    description=(
        "`null` or blank clears it. The value is checked against the "
        "setting's type. A translatable setting is written in the request "
        "language; an image takes a library file's id (from "
        "`GET /media/picker?accept=image`, which needs `media.view`); a "
        "navigation takes the slug of a Menu Category category."
    ),
    dependencies=[can_update()],
)
async def update_setting(
    db: DbSession, actor: CurrentUser, key: SettingKey, payload: SettingValueUpdate
) -> APIResponse[SettingRead]:
    setting = await SettingService(db).set(key, payload.value, actor=actor)

    return success_response(
        data=SettingRead.model_validate(setting), message=Message("settings.updated")
    )


@router.put(
    "/{key}/visibility",
    response_model=APIResponse[SettingRead],
    summary="Show a setting on the website, or hide it",
    description=(
        "Sets `is_public`: a public setting is served by `/public/settings` "
        "to every visitor. A secret cannot be made public."
    ),
    dependencies=[can_update()],
)
async def update_setting_visibility(
    db: DbSession, key: SettingKey, payload: SettingVisibilityUpdate
) -> APIResponse[SettingRead]:
    setting = await SettingService(db).set_public(key, payload.is_public)

    return success_response(
        data=SettingRead.model_validate(setting),
        message=(
            Message("settings.made_public")
            if setting.is_public
            else Message("settings.made_private")
        ),
    )


@router.post(
    "/{key}/image",
    response_model=APIResponse[SettingRead],
    summary="Upload an image setting's picture",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "setting's value, in one step; needs `media.create` as well. Only an "
        "`image` setting takes one. The picture it replaces stays in the "
        "library. To use an image already there, `PUT` its id as the value."
    ),
    dependencies=[can_update(), can_upload_media()],
)
async def upload_setting_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    key: SettingKey,
    file: ImageFile,
) -> APIResponse[SettingRead]:
    setting = await SettingService(db).set_image(key, file, storage, actor=actor)

    return success_response(
        data=SettingRead.model_validate(setting),
        message=Message("settings.image_updated"),
    )


@router.delete(
    "/{key}",
    response_model=APIResponse[None],
    summary="Delete a setting of your own",
    description=(
        "Removes it with its labels in every language. A setting that ships "
        "with the platform cannot be deleted; clear its value instead."
    ),
    dependencies=[can_delete()],
)
async def delete_setting(db: DbSession, key: SettingKey) -> APIResponse[None]:
    await SettingService(db).delete(key)

    return deleted_response(Message("settings.deleted"))
