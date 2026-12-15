"""Role CRUD endpoints.

Every route requires its own permission code - see [permissions.py](../permissions.py).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.roles.permissions import can_create, can_delete, can_update, can_view
from app.modules.roles.schemas.role import (
    RoleCreate,
    RoleRead,
    RoleSummary,
    RoleUpdate,
)
from app.modules.roles.services.role import RoleService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/roles", tags=["Roles"], dependencies=[can_view()])

RoleId = Annotated[uuid.UUID, Path(description="Role identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[RoleRead]],
    summary="List roles",
    description="Paginated roles, most privileged first by default.",
)
async def list_roles(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    is_system: Annotated[
        bool | None,
        Query(description="Filter to built-in roles, or to custom ones."),
    ] = None,
) -> APIResponse[Page[RoleRead]]:
    items, total = await RoleService(db).list_roles(
        pagination,
        search=search.search,
        is_system=is_system,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [RoleRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("roles.fetched"),
    )


@router.get(
    "/all",
    response_model=APIResponse[list[RoleSummary]],
    summary="All roles",
    description="Every role in one call, for populating a role picker.",
)
async def list_all_roles(db: DbSession) -> APIResponse[list[RoleSummary]]:
    roles = await RoleService(db).list_all()

    return success_response(
        data=[RoleSummary.model_validate(role) for role in roles],
        message=Message("roles.fetched"),
    )


@router.get(
    "/slug/{slug}",
    response_model=APIResponse[RoleRead],
    summary="Get a role by slug",
)
async def get_role_by_slug(
    db: DbSession,
    slug: Annotated[str, Path(description="Stable role identifier, e.g. `admin`.")],
) -> APIResponse[RoleRead]:
    role = await RoleService(db).get_by_slug(slug)

    return success_response(
        data=RoleRead.model_validate(role), message=Message("roles.fetched_one")
    )


@router.get(
    "/{role_id}",
    response_model=APIResponse[RoleRead],
    summary="Get a role",
)
async def get_role(db: DbSession, role_id: RoleId) -> APIResponse[RoleRead]:
    role = await RoleService(db).get(role_id)

    return success_response(
        data=RoleRead.model_validate(role), message=Message("roles.fetched_one")
    )


@router.post(
    "",
    response_model=APIResponse[RoleRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a role",
    description=(
        "The slug is derived from the name unless given. `name` and "
        "`description` are stored as the request language's wording. The "
        "level must sit below the caller's own."
    ),
    dependencies=[can_create()],
)
async def create_role(
    db: DbSession, actor: CurrentUser, payload: RoleCreate
) -> APIResponse[RoleRead]:
    role = await RoleService(db).create(payload, actor=actor)

    return created_response(
        data=RoleRead.model_validate(role), message=Message("roles.created")
    )


@router.patch(
    "/{role_id}",
    response_model=APIResponse[RoleRead],
    summary="Update a role",
    description=(
        "Partial update. `name` and `description` change the wording in the "
        "request language only. A system role's slug and level are "
        "immutable. Only a caller who outranks the role may change it, and "
        "only to a level below their own."
    ),
    dependencies=[can_update()],
)
async def update_role(
    db: DbSession, actor: CurrentUser, role_id: RoleId, payload: RoleUpdate
) -> APIResponse[RoleRead]:
    role = await RoleService(db).update(role_id, payload, actor=actor)

    return success_response(
        data=RoleRead.model_validate(role), message=Message("roles.updated")
    )


@router.delete(
    "/{role_id}",
    response_model=APIResponse[None],
    summary="Delete a role",
    description=(
        "Soft delete: the role stops granting anything until restored. System "
        "roles cannot be deleted, nor a role the caller does not outrank."
    ),
    dependencies=[can_delete()],
)
async def delete_role(
    db: DbSession, actor: CurrentUser, role_id: RoleId
) -> APIResponse[None]:
    await RoleService(db).delete(role_id, actor=actor)

    return deleted_response(Message("roles.deleted"))


@router.post(
    "/{role_id}/restore",
    response_model=APIResponse[RoleRead],
    summary="Restore a deleted role",
    dependencies=[can_delete()],
)
async def restore_role(
    db: DbSession, actor: CurrentUser, role_id: RoleId
) -> APIResponse[RoleRead]:
    role = await RoleService(db).restore(role_id, actor=actor)

    return success_response(
        data=RoleRead.model_validate(role), message=Message("roles.restored")
    )
