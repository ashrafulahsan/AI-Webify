"""Gallery endpoints: the galleries and the files in each.

Every route needs `gallery.view`; writes need their own code as well - see
[permissions.py](../permissions.py). Adding files also needs `media.view`
at a scope that reaches them. `/by-slug/...` is declared before
`/{gallery_id}`, which would otherwise claim it.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.galleries.constants import MAX_GALLERY_ITEMS, GalleryStatus
from app.modules.galleries.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.galleries.schemas.gallery import (
    GalleryCreate,
    GalleryItemsAdd,
    GalleryItemsReplace,
    GalleryRead,
    GallerySummary,
    GalleryUpdate,
)
from app.modules.galleries.services.gallery import GalleryService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/galleries", tags=["Galleries"], dependencies=[can_view()])

GalleryId = Annotated[uuid.UUID, Path(description="Gallery identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[GallerySummary]],
    summary="List galleries",
    description=(
        "Newest first unless `sort_by` says otherwise, each with its cover "
        "and how many files it holds. Search looks at the default-language "
        "name, the slug and the description."
    ),
)
async def list_galleries(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    gallery_status: Annotated[
        GalleryStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
) -> APIResponse[Page[GallerySummary]]:
    items, total = await GalleryService(db).list_galleries(
        pagination,
        search=search.search,
        status=gallery_status,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [GallerySummary.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("galleries.fetched"),
    )


@router.get(
    "/by-slug/{slug}",
    response_model=APIResponse[GalleryRead],
    summary="Get a gallery by slug",
)
async def get_gallery_by_slug(
    db: DbSession, slug: Annotated[str, Path(description="Gallery slug.")]
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).get_by_slug(slug)

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.fetched_one"),
    )


@router.get(
    "/{gallery_id}",
    response_model=APIResponse[GalleryRead],
    summary="Get a gallery with its files",
)
async def get_gallery(db: DbSession, gallery_id: GalleryId) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).get(gallery_id)

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.fetched_one"),
    )


@router.post(
    "",
    response_model=APIResponse[GalleryRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a gallery",
    description=(
        "The slug is derived from the name unless given. `media_ids` picks "
        f"its first files, at most {MAX_GALLERY_ITEMS}, from the media "
        "library: that needs `media.view` reaching each of them. `name` and "
        "`description` are stored as the request language's wording."
    ),
    dependencies=[can_create()],
)
async def create_gallery(
    db: DbSession, actor: CurrentUser, payload: GalleryCreate
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).create(payload, actor=actor)

    return created_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.created"),
    )


@router.patch(
    "/{gallery_id}",
    response_model=APIResponse[GalleryRead],
    summary="Update a gallery",
    description=(
        "Partial update. `name` and `description` change the wording in the "
        "request language only; `cover_media_id: null` goes back to the "
        "first image. Files are changed through the `/items` routes."
    ),
    dependencies=[can_update()],
)
async def update_gallery(
    db: DbSession, actor: CurrentUser, gallery_id: GalleryId, payload: GalleryUpdate
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).update(gallery_id, payload, actor=actor)

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.updated"),
    )


@router.put(
    "/{gallery_id}/items",
    response_model=APIResponse[GalleryRead],
    summary="Set a gallery's files and their order",
    description=(
        "`media_ids` becomes the whole set, in display order: files left out "
        "are taken out of the gallery and stay in the library; `[]` empties "
        "it. Only the files new to the gallery need to be within your "
        "`media.view` reach."
    ),
    dependencies=[can_update()],
)
async def replace_gallery_items(
    db: DbSession,
    actor: CurrentUser,
    gallery_id: GalleryId,
    payload: GalleryItemsReplace,
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).replace_items(
        gallery_id, payload.media_ids, actor=actor
    )

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.items_updated"),
    )


@router.post(
    "/{gallery_id}/items",
    response_model=APIResponse[GalleryRead],
    summary="Add files to a gallery",
    description=(
        "Appends the files, in the order given. Files already in the gallery "
        f"keep their place. A gallery holds at most {MAX_GALLERY_ITEMS}."
    ),
    dependencies=[can_update()],
)
async def add_gallery_items(
    db: DbSession, actor: CurrentUser, gallery_id: GalleryId, payload: GalleryItemsAdd
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).add_items(
        gallery_id, payload.media_ids, actor=actor
    )

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.items_updated"),
    )


@router.delete(
    "/{gallery_id}/items/{media_id}",
    response_model=APIResponse[GalleryRead],
    summary="Take a file out of a gallery",
    description="The file stays in the media library.",
    dependencies=[can_update()],
)
async def remove_gallery_item(
    db: DbSession,
    actor: CurrentUser,
    gallery_id: GalleryId,
    media_id: Annotated[uuid.UUID, Path(description="The file's library id.")],
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).remove_item(gallery_id, media_id, actor=actor)

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.items_updated"),
    )


@router.delete(
    "/{gallery_id}",
    response_model=APIResponse[None],
    summary="Delete a gallery",
    description="Soft delete. Its files stay in the library.",
    dependencies=[can_delete()],
)
async def delete_gallery(
    db: DbSession, actor: CurrentUser, gallery_id: GalleryId
) -> APIResponse[None]:
    await GalleryService(db).delete(gallery_id, actor=actor)

    return deleted_response(Message("galleries.deleted"))


@router.post(
    "/{gallery_id}/restore",
    response_model=APIResponse[GalleryRead],
    summary="Restore a deleted gallery",
    description=(
        "Files moved to the trash while the gallery was deleted are left " "out of it."
    ),
    dependencies=[can_delete()],
)
async def restore_gallery(
    db: DbSession, actor: CurrentUser, gallery_id: GalleryId
) -> APIResponse[GalleryRead]:
    gallery = await GalleryService(db).restore(gallery_id, actor=actor)

    return success_response(
        data=GalleryRead.model_validate(gallery),
        message=Message("galleries.restored"),
    )
