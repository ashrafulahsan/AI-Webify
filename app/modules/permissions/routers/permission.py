"""Permission CRUD and role-permission mapping endpoints.

Every route requires its own permission code - see
[permissions.py](../permissions.py). The mapping endpoints (everything under
`/roles/{role_id}/permissions`) accept either the `permission.*` or the
matching `role.*` code, since inspecting or changing a role's grants is
legitimately either resource's business.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.permissions.constants import DataScope
from app.modules.permissions.permissions import (
    can_assign,
    can_create,
    can_delete,
    can_update,
    can_view,
    can_view_role_mapping,
)
from app.modules.permissions.schemas.permission import (
    DataScopeCatalogue,
    EndpointRead,
    PermissionCheck,
    PermissionCodes,
    PermissionCreate,
    PermissionGrant,
    PermissionRead,
    PermissionSummary,
    PermissionUpdate,
    ResourcePermissions,
    RoleGrantSummary,
    RolePermissions,
)
from app.modules.permissions.services.permission import PermissionService
from app.modules.roles.services.role import RoleService
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(tags=["Permissions"])

PermissionId = Annotated[uuid.UUID, Path(description="Permission identifier.")]
RoleId = Annotated[uuid.UUID, Path(description="Role identifier.")]


# -- Permission CRUD ----------------------------------------------------


@router.get(
    "/permissions",
    response_model=APIResponse[Page[PermissionRead]],
    summary="List permissions",
    dependencies=[can_view()],
)
async def list_permissions(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    resource: Annotated[
        str | None, Query(description="Filter by resource, e.g. `user`.")
    ] = None,
    action: Annotated[
        str | None, Query(description="Filter by action, e.g. `view`.")
    ] = None,
) -> APIResponse[Page[PermissionRead]]:
    items, total = await PermissionService(db).list_permissions(
        pagination,
        resource=resource,
        action=action,
        search=search.search,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [PermissionRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("permissions.fetched"),
    )


@router.get(
    "/permissions/grouped",
    response_model=APIResponse[list[ResourcePermissions]],
    summary="Permissions grouped by resource",
    description="Shaped for a resource-by-action permission grid.",
    dependencies=[can_view()],
)
async def list_grouped_permissions(
    db: DbSession,
) -> APIResponse[list[ResourcePermissions]]:
    grouped = await PermissionService(db).grouped_by_resource()

    return success_response(
        data=[
            ResourcePermissions.build(
                resource,
                [PermissionSummary.model_validate(item) for item in permissions],
            )
            for resource, permissions in grouped.items()
        ],
        message=Message("permissions.fetched"),
    )


@router.get(
    "/permissions/resources",
    response_model=APIResponse[list[str]],
    summary="List permission resources",
    dependencies=[can_view()],
)
async def list_resources(db: DbSession) -> APIResponse[list[str]]:
    resources = await PermissionService(db).list_resources()

    return success_response(
        data=resources, message=Message("permissions.resources_fetched")
    )


@router.get(
    "/permissions/scopes",
    response_model=APIResponse[DataScopeCatalogue],
    summary="List data scopes",
    description=(
        "The scopes a grant can carry, the resources for which `own` and "
        "`assigned` mean something, and - in `permission_scopes` - exactly "
        "which scopes each permission can be granted at. An admin screen "
        "offers a permission only the scopes listed for it; a wider one is "
        "narrowed to the widest listed, a narrower one is refused."
    ),
    dependencies=[can_view_role_mapping()],
)
async def list_data_scopes(db: DbSession) -> APIResponse[DataScopeCatalogue]:
    # Imported here for the reason the service gives: the registry pulls in
    # every module's models.
    from app.shared.access.registry import (
        permission_scopes,
        resource_scopes,
        scopable_resources,
    )

    service = PermissionService(db)
    codes = sorted(p.code for p in await service.repository.list())
    resources = sorted(await service.list_resources())

    return success_response(
        data=DataScopeCatalogue(
            scopes=list(DataScope),
            scope_labels={
                scope.value: Message(f"labels.data_scope.{scope.value}").render()
                for scope in DataScope
            },
            scopable_resources=sorted(scopable_resources()),
            resource_scopes={r: list(resource_scopes(r)) for r in resources},
            permission_scopes={c: list(permission_scopes(c)) for c in codes},
        ),
        message=Message("permissions.scopes_fetched"),
    )


@router.get(
    "/permissions/endpoints",
    response_model=APIResponse[list[EndpointRead]],
    summary="List every endpoint and the permission it needs",
    description=(
        "Every method of every route, grouped by Swagger tag, with the "
        "permission codes it requires - so an admin screen can show which "
        "endpoints granting or removing a permission turns on or off. "
        "`access` is `permission` or `self_service` (needs `codes`), "
        "`own_account` (any signed-in user, their own data only) or `public`. "
        "Read live from the routers: it always matches the running API."
    ),
    dependencies=[can_view_role_mapping()],
)
async def list_endpoints() -> APIResponse[list[EndpointRead]]:
    # Imported here: the API router includes this module's router.
    from app.api.v1.router import api_router
    from app.core.config import settings
    from app.shared.access.audit import endpoint_catalogue

    entries = endpoint_catalogue(api_router, settings.api_v1_prefix)

    return success_response(
        data=[
            EndpointRead(
                group=e.group,
                method=e.method,
                path=e.path,
                summary=e.summary,
                access=e.access.value,
                codes=list(e.codes),
            )
            for e in entries
        ],
        message=Message("permissions.endpoints_fetched"),
    )


@router.get(
    "/permissions/{permission_id}",
    response_model=APIResponse[PermissionRead],
    summary="Get a permission",
    dependencies=[can_view()],
)
async def get_permission(
    db: DbSession, permission_id: PermissionId
) -> APIResponse[PermissionRead]:
    permission = await PermissionService(db).get(permission_id)

    return success_response(
        data=PermissionRead.model_validate(permission),
        message=Message("permissions.fetched_one"),
    )


@router.post(
    "/permissions",
    response_model=APIResponse[PermissionRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a permission",
    dependencies=[can_create()],
)
async def create_permission(
    db: DbSession, payload: PermissionCreate
) -> APIResponse[PermissionRead]:
    permission = await PermissionService(db).create(payload)

    return created_response(
        data=PermissionRead.model_validate(permission),
        message=Message("permissions.created"),
    )


@router.patch(
    "/permissions/{permission_id}",
    response_model=APIResponse[PermissionRead],
    summary="Update a permission",
    description="The code is immutable; only the label and description change.",
    dependencies=[can_update()],
)
async def update_permission(
    db: DbSession, permission_id: PermissionId, payload: PermissionUpdate
) -> APIResponse[PermissionRead]:
    permission = await PermissionService(db).update(permission_id, payload)

    return success_response(
        data=PermissionRead.model_validate(permission),
        message=Message("permissions.updated"),
    )


@router.delete(
    "/permissions/{permission_id}",
    response_model=APIResponse[None],
    summary="Delete a permission",
    description="Refused for system permissions and for any still granted to a role.",
    dependencies=[can_delete()],
)
async def delete_permission(
    db: DbSession, permission_id: PermissionId
) -> APIResponse[None]:
    await PermissionService(db).delete(permission_id)

    return deleted_response(Message("permissions.deleted"))


# -- Role mapping -------------------------------------------------------


async def _role_permissions_payload(
    db: DbSession, role_id: uuid.UUID, permissions: list
) -> RolePermissions:
    role = await RoleService(db).get(role_id)
    scopes = await PermissionService(db).scopes_for_role(role_id)

    return RolePermissions(
        role_id=role.id,
        role_slug=role.slug,
        count=len(permissions),
        permissions=[
            RoleGrantSummary(
                **PermissionSummary.model_validate(item).model_dump(),
                scope=scopes[item.code],
            )
            for item in permissions
        ],
    )


@router.get(
    "/roles/{role_id}/permissions",
    response_model=APIResponse[RolePermissions],
    summary="List a role's permissions",
    dependencies=[can_view_role_mapping()],
)
async def list_role_permissions(
    db: DbSession, role_id: RoleId
) -> APIResponse[RolePermissions]:
    permissions = await PermissionService(db).permissions_for_role(role_id)

    return success_response(
        data=await _role_permissions_payload(db, role_id, permissions),
        message=Message("permissions.role_fetched"),
    )


@router.put(
    "/roles/{role_id}/permissions",
    response_model=APIResponse[RolePermissions],
    summary="Replace a role's permissions",
    description=(
        "Sets the role's permissions to exactly the codes supplied - what an "
        "admin grid submits when saved. `scope` / `scopes` set which records "
        "each grant reaches (`own`, `assigned` or `all`); a code given no "
        "scope keeps the one it had, or its `default_scope` if newly granted. "
        "A scope wider than the permission's `scopes` is narrowed to the "
        "widest of them; one narrower than all of them is refused. The caller "
        "must outrank the role, and may only add or widen grants they hold at "
        "least as widely - self-service codes excepted."
    ),
    dependencies=[can_assign()],
)
async def replace_role_permissions(
    db: DbSession, actor: CurrentUser, role_id: RoleId, payload: PermissionGrant
) -> APIResponse[RolePermissions]:
    permissions = await PermissionService(db).replace(
        role_id, payload.codes, payload.requested_scopes(), actor=actor
    )

    return success_response(
        data=await _role_permissions_payload(db, role_id, permissions),
        message=Message("permissions.role_updated"),
    )


@router.post(
    "/roles/{role_id}/permissions",
    response_model=APIResponse[RolePermissions],
    summary="Grant permissions to a role",
    description=(
        "Adds to the existing grants. Re-granting is not an error. A scope "
        "given in `scope` / `scopes` is applied to new and existing grants "
        "alike - this is also how a grant is narrowed or widened. A code "
        "given no scope is granted at its `default_scope`, or keeps its scope "
        "if held. Scopes are fitted to each permission's `scopes` as on PUT, "
        "and the caller is held to the same rules."
    ),
    dependencies=[can_assign()],
)
async def grant_role_permissions(
    db: DbSession, actor: CurrentUser, role_id: RoleId, payload: PermissionGrant
) -> APIResponse[RolePermissions]:
    permissions = await PermissionService(db).grant(
        role_id, payload.codes, payload.requested_scopes(), actor=actor
    )

    return success_response(
        data=await _role_permissions_payload(db, role_id, permissions),
        message=Message("permissions.granted"),
    )


@router.post(
    "/roles/{role_id}/permissions/revoke",
    response_model=APIResponse[RolePermissions],
    summary="Revoke permissions from a role",
    description=(
        "POST rather than DELETE because the codes travel in the body, and "
        "some proxies strip bodies from DELETE requests."
    ),
    dependencies=[can_assign()],
)
async def revoke_role_permissions(
    db: DbSession, actor: CurrentUser, role_id: RoleId, payload: PermissionCodes
) -> APIResponse[RolePermissions]:
    permissions = await PermissionService(db).revoke(
        role_id, payload.codes, actor=actor
    )

    return success_response(
        data=await _role_permissions_payload(db, role_id, permissions),
        message=Message("permissions.revoked"),
    )


@router.get(
    "/roles/{role_id}/permissions/{code}",
    response_model=APIResponse[PermissionCheck],
    summary="Check a role's permission",
    dependencies=[can_view_role_mapping()],
)
async def check_role_permission(
    db: DbSession,
    role_id: RoleId,
    code: Annotated[str, Path(description="Permission code, e.g. `user.view`.")],
) -> APIResponse[PermissionCheck]:
    scope = await PermissionService(db).role_scope_for(role_id, code)
    role = await RoleService(db).get(role_id)

    return success_response(
        data=PermissionCheck(
            role_slug=role.slug, code=code, granted=scope is not None, scope=scope
        ),
        message=Message("permissions.checked"),
    )
