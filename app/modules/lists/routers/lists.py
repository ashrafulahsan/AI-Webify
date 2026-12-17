"""The lists themselves: which there are, and the form each asks.

A list is a category of the List Category type, created, renamed and retired
under `/categories`. These routes need `list.view`: filling a list in needs
both, and should not need `category.view` or `list_field.view` as well.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession
from app.core.i18n import Message
from app.modules.categories.schemas.category import CategorySummary
from app.modules.lists.permissions import can_view
from app.modules.lists.schemas.list_field import ListFieldSummary
from app.modules.lists.schemas.lists import ListSummary
from app.modules.lists.services.lists import ListService
from app.shared.schemas.response import APIResponse, success_response

router = APIRouter(prefix="/lists", tags=["Lists"], dependencies=[can_view()])

ListCategoryId = Annotated[
    uuid.UUID, Path(description="The list: a category of the List Category type.")
]


@router.get(
    "",
    response_model=APIResponse[list[ListSummary]],
    summary="List the lists",
    description=(
        "The categories of the List Category type, in their tree order, each "
        "with how many fields and items it holds. Only active ones take new "
        "fields and items. To add, rename or retire a list, use `/categories`."
    ),
)
async def list_lists(
    db: DbSession,
    active_only: Annotated[
        bool, Query(description="Leave inactive lists out.")
    ] = False,
) -> APIResponse[list[ListSummary]]:
    overview = await ListService(db).lists(active_only=active_only)

    return success_response(
        data=[
            ListSummary(
                **CategorySummary.model_validate(category).model_dump(),
                description=category.description,
                field_count=fields,
                item_count=items,
            )
            for category, fields, items in overview
        ],
        message=Message("lists.fetched"),
    )


@router.get(
    "/{list_category_id}/form",
    response_model=APIResponse[list[ListFieldSummary]],
    summary="Get the fields a list's items answer",
    description=(
        "The list's active fields, in form order: what a client needs to "
        "build an item form before posting it. Works for an inactive list "
        "too. To design the form, use `/list-fields`."
    ),
)
async def get_list_form(
    db: DbSession, list_category_id: ListCategoryId
) -> APIResponse[list[ListFieldSummary]]:
    fields = await ListService(db).form(list_category_id)

    return success_response(
        data=[ListFieldSummary.model_validate(field) for field in fields],
        message=Message("lists.form_fetched"),
    )
