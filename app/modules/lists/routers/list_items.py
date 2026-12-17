"""List item endpoints: the entries of each list, their answers and picture.

Every route needs `list.view`; writes need their own code as well - see
[permissions.py](../permissions.py). Answers are written through these
routes rather than routes of their own: an answer has no life apart from its
item, and checking a submission means seeing the whole of it at once. A
picture comes from the media library: chosen there (which needs
`media.view`) or uploaded into it from here (which needs `media.create`).
Fixed paths (`/by-slug`) are declared before `/{item_id}`.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, UploadFile, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.lists.constants import ListStatus
from app.modules.lists.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.lists.schemas.list_item import (
    ListItemCreate,
    ListItemImageChoice,
    ListItemRead,
    ListItemReorder,
    ListItemSummary,
    ListItemUpdate,
)
from app.modules.lists.services.list_item import ListItemService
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

router = APIRouter(prefix="/list-items", tags=["List Items"], dependencies=[can_view()])

ItemId = Annotated[uuid.UUID, Path(description="List item identifier.")]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]


@router.get(
    "",
    response_model=APIResponse[Page[ListItemRead]],
    summary="List list items",
    description=(
        "Paginated items with their answers, in list order unless `sort_by` "
        "says otherwise. `list_category_id` keeps one list. Search looks at "
        "the default-language title and description, the slug and the link."
    ),
)
async def list_items(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    list_category_id: Annotated[
        uuid.UUID | None, Query(description="Filter by list.")
    ] = None,
    item_status: Annotated[
        ListStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
) -> APIResponse[Page[ListItemRead]]:
    items, total = await ListItemService(db).list_items(
        pagination,
        search=search.search,
        list_category_id=list_category_id,
        status=item_status,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [ListItemRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("lists.items_fetched"),
    )


@router.get(
    "/by-slug/{slug}",
    response_model=APIResponse[ListItemRead],
    summary="Get a list item by slug",
)
async def get_list_item_by_slug(
    db: DbSession, slug: Annotated[str, Path(description="The item's slug.")]
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).get_by_slug(slug)

    return success_response(
        data=ListItemRead.model_validate(item), message=Message("lists.item_fetched")
    )


@router.get(
    "/{item_id}",
    response_model=APIResponse[ListItemRead],
    summary="Get a list item",
    description="Carries every stored answer, each with the field it answers.",
)
async def get_list_item(db: DbSession, item_id: ItemId) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).get(item_id)

    return success_response(
        data=ListItemRead.model_validate(item), message=Message("lists.item_fetched")
    )


@router.post(
    "",
    response_model=APIResponse[ListItemRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a list item",
    description=(
        "Files the item under an active list (`list_category_id`), last "
        "unless `sort_order` says otherwise. `values` answers the list's "
        "fields: every active required field must be answered, and each "
        "answer is checked against its field's type. `title` and "
        "`description` are stored as the request language's wording. "
        "`image_media_id` picks a picture from the media library."
    ),
    dependencies=[can_create()],
)
async def create_list_item(
    db: DbSession, actor: CurrentUser, payload: ListItemCreate
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).create(payload, actor=actor)

    return created_response(
        data=ListItemRead.model_validate(item), message=Message("lists.item_created")
    )


@router.patch(
    "/{item_id}",
    response_model=APIResponse[ListItemRead],
    summary="Update a list item",
    description=(
        "Partial update. Sending `values` replaces the whole set of answers; "
        "leaving it out keeps them, and answers to fields that are inactive "
        "now are always kept. Moving the item to another list places it last "
        "there and needs that list's `values` in the same request whenever "
        "the item holds answers. `title` and `description` change the "
        "wording in the request language only."
    ),
    dependencies=[can_update()],
)
async def update_list_item(
    db: DbSession, actor: CurrentUser, item_id: ItemId, payload: ListItemUpdate
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).update(item_id, payload, actor=actor)

    return success_response(
        data=ListItemRead.model_validate(item), message=Message("lists.item_updated")
    )


@router.post(
    "/{item_id}/reorder",
    response_model=APIResponse[list[ListItemSummary]],
    summary="Reorder a list's items",
    description=(
        "`ids` lists every live item of the same list, this one included, in "
        "the order they should appear. Returns them in that order."
    ),
    dependencies=[can_update()],
)
async def reorder_list_items(
    db: DbSession, actor: CurrentUser, item_id: ItemId, payload: ListItemReorder
) -> APIResponse[list[ListItemSummary]]:
    items = await ListItemService(db).reorder(item_id, payload.ids, actor=actor)

    return success_response(
        data=[ListItemSummary.model_validate(item) for item in items],
        message=Message("lists.items_reordered"),
    )


@router.post(
    "/{item_id}/image",
    response_model=APIResponse[ListItemRead],
    summary="Upload a list item's image",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "item's picture, in one step; needs `media.create` as well. The "
        "picture it replaces stays in the library. To use an image already "
        "there, `PUT` its id here instead."
    ),
    dependencies=[can_update(), can_upload_media()],
)
async def set_list_item_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    item_id: ItemId,
    file: ImageFile,
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).set_image(item_id, file, storage, actor=actor)

    return success_response(
        data=ListItemRead.model_validate(item),
        message=Message("lists.item_image_updated"),
    )


@router.put(
    "/{item_id}/image",
    response_model=APIResponse[ListItemRead],
    summary="Choose a list item's image from the media library",
    description=(
        "Makes an image already in the library the item's picture, as the "
        "picker popup's choice - the popup lists them with "
        "`GET /media/picker?accept=image`. Needs `media.view` as well, at a "
        "scope that reaches the file. The picture it replaces stays in the "
        "library."
    ),
    dependencies=[can_update()],
)
async def choose_list_item_image(
    db: DbSession, actor: CurrentUser, item_id: ItemId, payload: ListItemImageChoice
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).choose_image(
        item_id, payload.media_id, actor=actor
    )

    return success_response(
        data=ListItemRead.model_validate(item),
        message=Message("lists.item_image_updated"),
    )


@router.delete(
    "/{item_id}/image",
    response_model=APIResponse[ListItemRead],
    summary="Remove a list item's image",
    description="The file stays in the media library.",
    dependencies=[can_update()],
)
async def clear_list_item_image(
    db: DbSession, actor: CurrentUser, item_id: ItemId
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).clear_image(item_id, actor=actor)

    return success_response(
        data=ListItemRead.model_validate(item),
        message=Message("lists.item_image_removed"),
    )


@router.delete(
    "/{item_id}",
    response_model=APIResponse[None],
    summary="Delete a list item",
    description=(
        "Soft delete. Its answers are kept - they are what a restore brings " "back."
    ),
    dependencies=[can_delete()],
)
async def delete_list_item(
    db: DbSession, actor: CurrentUser, item_id: ItemId
) -> APIResponse[None]:
    await ListItemService(db).delete(item_id, actor=actor)

    return deleted_response(Message("lists.item_deleted"))


@router.post(
    "/{item_id}/restore",
    response_model=APIResponse[ListItemRead],
    summary="Restore a deleted list item",
    description=(
        "Refused with `409` while its list is still deleted. A picture moved "
        "to the trash meanwhile is let go."
    ),
    dependencies=[can_delete()],
)
async def restore_list_item(
    db: DbSession, actor: CurrentUser, item_id: ItemId
) -> APIResponse[ListItemRead]:
    item = await ListItemService(db).restore(item_id, actor=actor)

    return success_response(
        data=ListItemRead.model_validate(item), message=Message("lists.item_restored")
    )
