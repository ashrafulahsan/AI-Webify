"""Category type (taxonomy) endpoints.

Every route needs `category.view`; writes need their own code as well - see
[permissions.py](../permissions.py).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.categories.constants import CategoryStatus
from app.modules.categories.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.categories.schemas.category_type import (
    CategoryTypeCreate,
    CategoryTypeRead,
    CategoryTypeUpdate,
)
from app.modules.categories.services.category_type import CategoryTypeService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/category-types", tags=["Category Types"], dependencies=[can_view()]
)

TypeId = Annotated[uuid.UUID, Path(description="Category type identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[CategoryTypeRead]],
    summary="List category types",
    description="Paginated taxonomies, by name unless `sort_by` says otherwise.",
)
async def list_category_types(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    type_status: Annotated[
        CategoryStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
) -> APIResponse[Page[CategoryTypeRead]]:
    items, total = await CategoryTypeService(db).list_types(
        pagination,
        search=search.search,
        status=type_status,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [CategoryTypeRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("category_types.fetched"),
    )


@router.get(
    "/by-slug/{slug}",
    response_model=APIResponse[CategoryTypeRead],
    summary="Get a category type by slug",
)
async def get_category_type_by_slug(
    db: DbSession,
    slug: Annotated[str, Path(description="Category type slug.")],
) -> APIResponse[CategoryTypeRead]:
    category_type = await CategoryTypeService(db).get_by_slug(slug)

    return success_response(
        data=CategoryTypeRead.model_validate(category_type),
        message=Message("category_types.fetched_one"),
    )


@router.get(
    "/{type_id}",
    response_model=APIResponse[CategoryTypeRead],
    summary="Get a category type",
)
async def get_category_type(
    db: DbSession, type_id: TypeId
) -> APIResponse[CategoryTypeRead]:
    category_type = await CategoryTypeService(db).get(type_id)

    return success_response(
        data=CategoryTypeRead.model_validate(category_type),
        message=Message("category_types.fetched_one"),
    )


@router.post(
    "",
    response_model=APIResponse[CategoryTypeRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a category type",
    description=(
        "The slug is derived from the name unless given. `name` and "
        "`description` are stored as the request language's wording."
    ),
    dependencies=[can_create()],
)
async def create_category_type(
    db: DbSession, actor: CurrentUser, payload: CategoryTypeCreate
) -> APIResponse[CategoryTypeRead]:
    category_type = await CategoryTypeService(db).create(payload, actor=actor)

    return created_response(
        data=CategoryTypeRead.model_validate(category_type),
        message=Message("category_types.created"),
    )


@router.patch(
    "/{type_id}",
    response_model=APIResponse[CategoryTypeRead],
    summary="Update a category type",
    description=(
        "Partial update. `name` and `description` change the wording in the "
        "request language only. A new `slug` moves the type's address."
    ),
    dependencies=[can_update()],
)
async def update_category_type(
    db: DbSession, actor: CurrentUser, type_id: TypeId, payload: CategoryTypeUpdate
) -> APIResponse[CategoryTypeRead]:
    category_type = await CategoryTypeService(db).update(type_id, payload, actor=actor)

    return success_response(
        data=CategoryTypeRead.model_validate(category_type),
        message=Message("category_types.updated"),
    )


@router.delete(
    "/{type_id}",
    response_model=APIResponse[None],
    summary="Delete a category type",
    description=(
        "Soft delete. Refused with `409` while the type still holds "
        "categories: delete or move them first."
    ),
    dependencies=[can_delete()],
)
async def delete_category_type(
    db: DbSession, actor: CurrentUser, type_id: TypeId
) -> APIResponse[None]:
    await CategoryTypeService(db).delete(type_id, actor=actor)

    return deleted_response(Message("category_types.deleted"))


@router.post(
    "/{type_id}/restore",
    response_model=APIResponse[CategoryTypeRead],
    summary="Restore a deleted category type",
    dependencies=[can_delete()],
)
async def restore_category_type(
    db: DbSession, actor: CurrentUser, type_id: TypeId
) -> APIResponse[CategoryTypeRead]:
    category_type = await CategoryTypeService(db).restore(type_id, actor=actor)

    return success_response(
        data=CategoryTypeRead.model_validate(category_type),
        message=Message("category_types.restored"),
    )
