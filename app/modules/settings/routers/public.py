"""Public settings endpoints: what the website reads, with no sign-in.

The website needs its name, logo, contact details and navigation before it
can draw a page, and its visitors have no session. These routes live in
their own router, marked `public()`, rather than as exceptions carved into
the guarded `/settings` router: a route that must stay public should not
sit one line away from routes that must not.

Only settings marked `is_public` are served. A secret can never be made
public, and the query leaves secrets out as well.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Path

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.settings.schemas.setting import (
    SettingPublicRead,
    public_settings_by_group,
)
from app.modules.settings.services.setting import SettingService
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/public/settings", tags=["Public - Settings"], dependencies=[public()]
)


@router.get(
    "",
    response_model=APIResponse[dict[str, dict[str, Any]]],
    summary="Get every public setting",
    description=(
        "Open to anonymous callers. `{group: {key: value}}`, everything a "
        "page needs in one request. Values are typed: a boolean, a number, "
        "parsed JSON, an image's URL, or text in the request language."
    ),
)
async def get_public_settings(db: DbSession) -> APIResponse[dict[str, dict[str, Any]]]:
    settings = await SettingService(db).list_public()

    return success_response(
        data=public_settings_by_group(settings), message=Message("settings.fetched")
    )


@router.get(
    "/{group}",
    response_model=APIResponse[list[SettingPublicRead]],
    summary="Get one group's public settings",
    description=(
        "Open to anonymous callers. The group's settings marked public, in "
        "order, an image with its library file (alt text included). A group "
        "that does not exist, or has no public settings, is a 404."
    ),
)
async def get_public_group(
    db: DbSession,
    group: Annotated[str, Path(description="A settings group, e.g. `footer`.")],
) -> APIResponse[list[SettingPublicRead]]:
    settings = await SettingService(db).list_public_group(group)

    return success_response(
        data=[SettingPublicRead.model_validate(setting) for setting in settings],
        message=Message("settings.fetched"),
    )
