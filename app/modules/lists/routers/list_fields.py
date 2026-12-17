"""List field endpoints: the form each list asks its items.

Every route needs `list_field.view`; writes need their own code as well -
see [permissions.py](../permissions.py). Filling a list in needs only the
active fields, which `GET /lists/{list_category_id}/form` gives with
`list.view`.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.lists.constants import MAX_LIST_FIELDS, ListStatus
from app.modules.lists.permissions import (
    can_create_fields,
    can_delete_fields,
    can_update_fields,
    can_view_fields,
)
from app.modules.lists.schemas.list_field import (
    ListFieldCreate,
    ListFieldRead,
    ListFieldReorder,
    ListFieldSummary,
    ListFieldUpdate,
)
from app.modules.lists.services.list_field import ListFieldService
from app.shared.custom_fields import FieldType
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/list-fields", tags=["List Fields"], dependencies=[can_view_fields()]
)

FieldId = Annotated[uuid.UUID, Path(description="List field identifier.")]


@router.get(
    "",
    response_model=APIResponse[Page[ListFieldRead]],
    summary="List list fields",
    description=(
        "Paginated fields, in form order unless `sort_by` says otherwise. "
        "`list_category_id` keeps one list's form - inactive fields included, "
        "which is what a form designer needs. Search looks at the "
        "default-language name and the key."
    ),
)
async def list_fields(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    list_category_id: Annotated[
        uuid.UUID | None, Query(description="Filter by list.")
    ] = None,
    field_type: Annotated[
        FieldType | None, Query(description="Filter by input type.")
    ] = None,
    field_status: Annotated[
        ListStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
    required_only: Annotated[
        bool, Query(description="Only fields an item must answer.")
    ] = False,
) -> APIResponse[Page[ListFieldRead]]:
    items, total = await ListFieldService(db).list_fields(
        pagination,
        search=search.search,
        list_category_id=list_category_id,
        field_type=field_type,
        status=field_status,
        required_only=required_only,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [ListFieldRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("lists.fields_fetched"),
    )


@router.get(
    "/{field_id}",
    response_model=APIResponse[ListFieldRead],
    summary="Get a list field",
)
async def get_list_field(
    db: DbSession, field_id: FieldId
) -> APIResponse[ListFieldRead]:
    field = await ListFieldService(db).get(field_id)

    return success_response(
        data=ListFieldRead.model_validate(field),
        message=Message("lists.field_fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[ListFieldRead],
    status_code=status.HTTP_201_CREATED,
    summary="Add a field to a list",
    description=(
        "Adds one input to an active list's form, last unless `sort_order` "
        "says otherwise. `field_key` is unique among the list's fields and "
        "derived from the name when left out; a radio, select or checkbox "
        f"field needs `options`. A list holds at most {MAX_LIST_FIELDS} "
        "fields. `field_name` is stored as the request language's wording."
    ),
    dependencies=[can_create_fields()],
)
async def create_list_field(
    db: DbSession, actor: CurrentUser, payload: ListFieldCreate
) -> APIResponse[ListFieldRead]:
    field = await ListFieldService(db).create(payload, actor=actor)

    return created_response(
        data=ListFieldRead.model_validate(field),
        message=Message("lists.field_created"),
    )


@router.patch(
    "/{field_id}",
    response_model=APIResponse[ListFieldRead],
    summary="Update a list field",
    description=(
        "Partial update. Renaming, re-keying, reordering and switching "
        "between active and inactive are always allowed; an inactive field "
        "keeps its answers but is no longer asked. Changing the field's type "
        "or list is refused with `409` once items have answered it, and so "
        "is removing an option an answer picked. `field_name` changes the "
        "wording in the request language only."
    ),
    dependencies=[can_update_fields()],
)
async def update_list_field(
    db: DbSession, actor: CurrentUser, field_id: FieldId, payload: ListFieldUpdate
) -> APIResponse[ListFieldRead]:
    field = await ListFieldService(db).update(field_id, payload, actor=actor)

    return success_response(
        data=ListFieldRead.model_validate(field),
        message=Message("lists.field_updated"),
    )


@router.post(
    "/{field_id}/reorder",
    response_model=APIResponse[list[ListFieldSummary]],
    summary="Reorder a list's fields",
    description=(
        "`ids` lists every live field of the same list, this one included, "
        "in the order the form should ask them. Returns them in that order."
    ),
    dependencies=[can_update_fields()],
)
async def reorder_list_fields(
    db: DbSession, actor: CurrentUser, field_id: FieldId, payload: ListFieldReorder
) -> APIResponse[list[ListFieldSummary]]:
    fields = await ListFieldService(db).reorder(field_id, payload.ids, actor=actor)

    return success_response(
        data=[ListFieldSummary.model_validate(field) for field in fields],
        message=Message("lists.fields_reordered"),
    )


@router.delete(
    "/{field_id}",
    response_model=APIResponse[None],
    summary="Delete a list field",
    description=(
        "Soft delete, refused with `409` while any item - deleted ones "
        "included - has answered it: deleting it would leave those answers "
        "describing nothing. Set it inactive to stop asking it."
    ),
    dependencies=[can_delete_fields()],
)
async def delete_list_field(
    db: DbSession, actor: CurrentUser, field_id: FieldId
) -> APIResponse[None]:
    await ListFieldService(db).delete(field_id, actor=actor)

    return deleted_response(Message("lists.field_deleted"))


@router.post(
    "/{field_id}/restore",
    response_model=APIResponse[ListFieldRead],
    summary="Restore a deleted list field",
    description=(
        "Refused with `409` while its list is still deleted, or while "
        "another live field of the list has taken its key."
    ),
    dependencies=[can_delete_fields()],
)
async def restore_list_field(
    db: DbSession, actor: CurrentUser, field_id: FieldId
) -> APIResponse[ListFieldRead]:
    field = await ListFieldService(db).restore(field_id, actor=actor)

    return success_response(
        data=ListFieldRead.model_validate(field),
        message=Message("lists.field_restored"),
    )
