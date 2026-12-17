"""Public list endpoint: what the website renders of a list, with no sign-in.

A visitor sees an active list only (an active category of the active List
Category taxonomy), its active sublists, its active fields and its active
items. Kept in its own router, with no permission at all, rather than as an
exception carved into the guarded routers.
"""

from typing import Annotated

from fastapi import APIRouter, Path

from app.core.dependencies import DbSession, SearchDep
from app.core.i18n import Message
from app.modules.lists.schemas.lists import ListPublicNode
from app.modules.lists.services.lists import ListService
from app.shared.access.markers import public
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(
    prefix="/public/lists",
    tags=["Public - Lists"],
    dependencies=[public()],
)


@router.get(
    "/{category_slug}",
    response_model=APIResponse[ListPublicNode],
    summary="Get a list with its sublists, fields and items",
    description=(
        "Open to anonymous callers. The list is named by its category's "
        "slug, such as `faq`. Returns the list and every active sublist "
        "beneath it, nested; each carries its category's own "
        "`custom_fields`, its active `fields` (the form's shape) and its "
        "active `items` in order, each item's answers as `values` "
        "(`{field_key: value}`, typed). Text is in the request language. "
        "`search` matches item titles, slugs, descriptions and links across "
        "the whole tree. `404` when no active list has that slug."
    ),
)
async def get_public_list(
    db: DbSession,
    category_slug: Annotated[str, Path(description="The list's category slug.")],
    search: SearchDep,
) -> APIResponse[ListPublicNode]:
    tree = await ListService(db).public_tree(category_slug, search=search.search)

    return success_response(data=tree, message=Message("lists.tree_fetched"))
