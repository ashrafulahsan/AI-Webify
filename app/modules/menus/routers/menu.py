"""Menu endpoints: the items of each navigation, their tree and picture.

Every route needs `menu.view`; writes need their own code as well - see
[permissions.py](../permissions.py). The navigations themselves are
categories of the Menu Category type, made under `/categories`. A picture
comes from the media library: chosen there (which needs `media.view`) or
uploaded into it from here (which needs `media.create`). Fixed paths
(`/tree`, `/categories`) are declared before `/{menu_id}`, which would
otherwise claim them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, UploadFile, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.categories.schemas.category import CategorySummary
from app.modules.media.dependencies import StorageDep
from app.modules.media.permissions import can_create as can_upload_media
from app.modules.menus.constants import MAX_MENU_DEPTH, MenuStatus
from app.modules.menus.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.menus.schemas.menu import (
    MenuCreate,
    MenuImageChoice,
    MenuMove,
    MenuNode,
    MenuRead,
    MenuReorder,
    MenuSummary,
    MenuUpdate,
)
from app.modules.menus.services.menu import MenuService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/menus", tags=["Menus"], dependencies=[can_view()])

MenuId = Annotated[uuid.UUID, Path(description="Menu item identifier.")]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]


@router.get(
    "",
    response_model=APIResponse[Page[MenuRead]],
    summary="List menu items",
    description=(
        "Paginated items, in sibling order unless `sort_by` says otherwise. "
        "`menu_category_id` keeps one navigation, `parent_id` one item's "
        "direct children and `roots_only` the top level. Search looks at the "
        "default-language title and description, and the link."
    ),
)
async def list_menus(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    menu_category_id: Annotated[
        uuid.UUID | None, Query(description="Filter by navigation.")
    ] = None,
    parent_id: Annotated[
        uuid.UUID | None, Query(description="Return this item's direct children.")
    ] = None,
    roots_only: Annotated[
        bool, Query(description="Return only top-level items.")
    ] = False,
    menu_status: Annotated[
        MenuStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
) -> APIResponse[Page[MenuRead]]:
    items, total = await MenuService(db).list_menus(
        pagination,
        search=search.search,
        menu_category_id=menu_category_id,
        parent_id=parent_id,
        roots_only=roots_only,
        status=menu_status,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [MenuRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("menus.fetched"),
    )


@router.get(
    "/tree",
    response_model=APIResponse[list[MenuNode]],
    summary="Get a navigation's whole tree",
    description=(
        "Every item of one navigation, nested, inactive ones included, from "
        "a single query. Works for an inactive navigation too."
    ),
)
async def get_menu_tree(
    db: DbSession,
    menu_category_id: Annotated[uuid.UUID, Query(description="Which navigation.")],
) -> APIResponse[list[MenuNode]]:
    tree = await MenuService(db).tree(menu_category_id)

    return success_response(data=tree, message=Message("menus.tree_fetched"))


@router.get(
    "/categories",
    response_model=APIResponse[list[CategorySummary]],
    summary="List the navigations",
    description=(
        "The categories of the Menu Category type, in their tree order: the "
        "navigations an item can be filed under. Only active ones take new "
        "items. To add, rename or retire one, use `/categories`."
    ),
)
async def list_menu_categories(
    db: DbSession,
    active_only: Annotated[
        bool, Query(description="Leave inactive navigations out.")
    ] = False,
) -> APIResponse[list[CategorySummary]]:
    categories = await MenuService(db).menu_categories(active_only=active_only)

    return success_response(
        data=[CategorySummary.model_validate(item) for item in categories],
        message=Message("menus.categories_fetched"),
    )


@router.get(
    "/{menu_id}",
    response_model=APIResponse[MenuRead],
    summary="Get a menu item",
)
async def get_menu(db: DbSession, menu_id: MenuId) -> APIResponse[MenuRead]:
    menu = await MenuService(db).get(menu_id)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.fetched_one")
    )


@router.get(
    "/{menu_id}/children",
    response_model=APIResponse[list[MenuSummary]],
    summary="List a menu item's direct children",
)
async def list_children(
    db: DbSession, menu_id: MenuId
) -> APIResponse[list[MenuSummary]]:
    children = await MenuService(db).children_of(menu_id)

    return success_response(
        data=[MenuSummary.model_validate(item) for item in children],
        message=Message("menus.children_fetched"),
    )


@router.get(
    "/{menu_id}/ancestors",
    response_model=APIResponse[list[MenuSummary]],
    summary="List a menu item's ancestors",
    description="Nearest parent first, up to the top level: what breadcrumbs need.",
)
async def list_ancestors(
    db: DbSession, menu_id: MenuId
) -> APIResponse[list[MenuSummary]]:
    ancestors = await MenuService(db).ancestors_of(menu_id)

    return success_response(
        data=[MenuSummary.model_validate(item) for item in ancestors],
        message=Message("menus.ancestors_fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[MenuRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a menu item",
    description=(
        "Files the item under an active navigation (`menu_category_id`), "
        "last among its siblings unless `sort_order` says otherwise. A "
        "parent must be in the same navigation, and a menu may be at most "
        f"{MAX_MENU_DEPTH} levels deep. `title` and `description` are stored "
        "as the request language's wording. `image_media_id` picks a picture "
        "from the media library."
    ),
    dependencies=[can_create()],
)
async def create_menu(
    db: DbSession, actor: CurrentUser, payload: MenuCreate
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).create(payload, actor=actor)

    return created_response(
        data=MenuRead.model_validate(menu), message=Message("menus.created")
    )


@router.patch(
    "/{menu_id}",
    response_model=APIResponse[MenuRead],
    summary="Update a menu item",
    description=(
        "Partial update. `title` and `description` change the wording in the "
        "request language only. `parent_id: null` moves the item to the top "
        "level, and a new parent or navigation places it last among its new "
        "siblings. Changing the navigation is refused while the item has "
        "children. `image_media_id` picks a picture from the media library, "
        "`null` removes it."
    ),
    dependencies=[can_update()],
)
async def update_menu(
    db: DbSession, actor: CurrentUser, menu_id: MenuId, payload: MenuUpdate
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).update(menu_id, payload, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.updated")
    )


@router.post(
    "/{menu_id}/reorder",
    response_model=APIResponse[list[MenuSummary]],
    summary="Reorder a menu item and its siblings",
    description=(
        "`ids` lists every live item under the same parent, this one "
        "included, in the order they should appear. Returns them in that "
        "order."
    ),
    dependencies=[can_update()],
)
async def reorder_menus(
    db: DbSession, actor: CurrentUser, menu_id: MenuId, payload: MenuReorder
) -> APIResponse[list[MenuSummary]]:
    siblings = await MenuService(db).reorder(menu_id, payload.ids, actor=actor)

    return success_response(
        data=[MenuSummary.model_validate(item) for item in siblings],
        message=Message("menus.reordered"),
    )


@router.put(
    "/{menu_id}/parent",
    response_model=APIResponse[MenuRead],
    summary="Move a menu item",
    description=(
        "Re-parents the item, with its whole branch; `null` moves it to the "
        "top level. The new parent must be in the same navigation and not "
        f"under the item itself, and the branch must still fit within "
        f"{MAX_MENU_DEPTH} levels. The item goes last among its new siblings."
    ),
    dependencies=[can_update()],
)
async def move_menu(
    db: DbSession, actor: CurrentUser, menu_id: MenuId, payload: MenuMove
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).move(menu_id, payload.parent_id, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.moved")
    )


@router.post(
    "/{menu_id}/image",
    response_model=APIResponse[MenuRead],
    summary="Upload a menu item's image",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "item's picture, in one step; needs `media.create` as well. The "
        "picture it replaces stays in the library. To use an image already "
        "there, `PUT` its id here instead."
    ),
    dependencies=[can_update(), can_upload_media()],
)
async def set_menu_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    menu_id: MenuId,
    file: ImageFile,
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).set_image(menu_id, file, storage, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.image_updated")
    )


@router.put(
    "/{menu_id}/image",
    response_model=APIResponse[MenuRead],
    summary="Choose a menu item's image from the media library",
    description=(
        "Makes an image already in the library the item's picture, as the "
        "picker popup's choice - the popup lists them with "
        "`GET /media/picker?accept=image`. Needs `media.view` as well, at a "
        "scope that reaches the file. The picture it replaces stays in the "
        "library."
    ),
    dependencies=[can_update()],
)
async def choose_menu_image(
    db: DbSession, actor: CurrentUser, menu_id: MenuId, payload: MenuImageChoice
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).choose_image(menu_id, payload.media_id, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.image_updated")
    )


@router.delete(
    "/{menu_id}/image",
    response_model=APIResponse[MenuRead],
    summary="Remove a menu item's image",
    description="The file stays in the media library.",
    dependencies=[can_update()],
)
async def clear_menu_image(
    db: DbSession, actor: CurrentUser, menu_id: MenuId
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).clear_image(menu_id, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.image_removed")
    )


@router.delete(
    "/{menu_id}",
    response_model=APIResponse[None],
    summary="Delete a menu item",
    description=(
        "Soft delete. Refused with `409` while the item has children: delete "
        "or move them first."
    ),
    dependencies=[can_delete()],
)
async def delete_menu(
    db: DbSession, actor: CurrentUser, menu_id: MenuId
) -> APIResponse[None]:
    await MenuService(db).delete(menu_id, actor=actor)

    return deleted_response(Message("menus.deleted"))


@router.post(
    "/{menu_id}/restore",
    response_model=APIResponse[MenuRead],
    summary="Restore a deleted menu item",
    description=(
        "Refused with `409` while its navigation or parent is still deleted. "
        "A picture moved to the trash meanwhile is let go."
    ),
    dependencies=[can_delete()],
)
async def restore_menu(
    db: DbSession, actor: CurrentUser, menu_id: MenuId
) -> APIResponse[MenuRead]:
    menu = await MenuService(db).restore(menu_id, actor=actor)

    return success_response(
        data=MenuRead.model_validate(menu), message=Message("menus.restored")
    )
