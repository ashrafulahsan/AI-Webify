"""Public menu endpoint: the navigation the website renders, with no sign-in.

A visitor sees an active navigation only (an active menu category of an
active taxonomy), and only its active items: an inactive item hides with
everything under it.
"""

from typing import Annotated

from fastapi import APIRouter, Path

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.menus.schemas.menu import MenuPublicNode
from app.modules.menus.services.menu import MenuService
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/public/menus",
    tags=["Public - Menus"],
    dependencies=[public()],
)


@router.get(
    "/{category_slug}",
    response_model=APIResponse[list[MenuPublicNode]],
    summary="Get a navigation's tree",
    description=(
        "Open to anonymous callers. The navigation is named by its menu "
        "category's slug, such as `main-menu`. Items come nested, in display "
        "order, with titles and descriptions in the request language. `404` "
        "when no active navigation has that slug."
    ),
)
async def get_public_menu(
    db: DbSession,
    category_slug: Annotated[str, Path(description="The menu category's slug.")],
) -> APIResponse[list[MenuPublicNode]]:
    tree = await MenuService(db).public_tree(category_slug)

    return success_response(data=tree, message=Message("menus.tree_fetched"))
