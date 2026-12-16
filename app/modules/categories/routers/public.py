"""Public category endpoints: what the website reads, with no sign-in.

A visitor has no admin session and must never see an inactive or deleted
category, nor any category of an inactive type. These routes live in their
own routers, marked `public()`, rather than as exceptions carved into the
guarded `/categories` router: a route that must stay public should not sit
one line away from routes that must not.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep
from app.core.i18n import Message
from app.modules.categories.schemas.category import (
    CategoryChildrenPage,
    CategoryPublicRead,
)
from app.modules.categories.schemas.category_type import CategoryTypePublicRead
from app.modules.categories.services.category import CategoryService
from app.modules.categories.services.category_type import CategoryTypeService
from app.shared.access.markers import public
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/public/categories",
    tags=["Public - Categories"],
    dependencies=[public()],
)
type_router = APIRouter(
    prefix="/public/category-types",
    tags=["Public - Categories"],
    dependencies=[public()],
)


@router.get(
    "",
    response_model=APIResponse[Page[CategoryPublicRead]],
    summary="List active categories",
    description=(
        "Open to anonymous callers. Only active categories of active types "
        "are returned, so there is no `status` filter.\n\n"
        "`type` keeps one category type, by its slug. `parent` returns one "
        "category's direct children, by that parent's slug. `roots_only` "
        "returns the top level. An unknown or inactive `type` or `parent` "
        "answers `404`.\n\n"
        "Names and descriptions are in the request language. Each category "
        "carries its `custom_fields` as `{field_key: value}`, typed."
    ),
)
async def list_public_categories(
    db: DbSession,
    pagination: PaginationDep,
    category_type: Annotated[
        str | None, Query(alias="type", description="Category type slug.")
    ] = None,
    parent: Annotated[
        str | None, Query(description="Parent category's slug: its direct children.")
    ] = None,
    roots_only: Annotated[
        bool, Query(description="Only top-level categories.")
    ] = False,
    search: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=255,
            description="Matches the default-language name, the slug and the "
            "description.",
        ),
    ] = None,
    is_featured: Annotated[
        bool | None, Query(description="Filter by the featured flag.")
    ] = None,
) -> APIResponse[Page[CategoryPublicRead]]:
    items, total = await CategoryService(db).list_public(
        pagination,
        type_slug=category_type,
        parent_slug=parent,
        roots_only=roots_only,
        search=search.strip() if search else None,
        is_featured=is_featured,
    )

    return paginated_response(
        [CategoryPublicRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("categories.fetched"),
    )


@router.get(
    "/{parent_slug}",
    response_model=APIResponse[CategoryChildrenPage],
    summary="List a category's active children",
    description=(
        "Open to anonymous callers. The same result as "
        "`GET /public/categories?parent=...` - direct children, active only, "
        "in sibling order - plus `parent`, the category named by the slug, "
        "with its image and custom fields. `404` when no active category has "
        "that slug."
    ),
)
async def list_public_category_children(
    db: DbSession,
    pagination: PaginationDep,
    parent_slug: Annotated[str, Path(description="Parent category's slug.")],
) -> APIResponse[CategoryChildrenPage]:
    service = CategoryService(db)
    parent = await service.get_public_by_slug(parent_slug)
    items, total = await service.list_public(pagination, parent_slug=parent_slug)

    page = Page[CategoryPublicRead].from_params(
        [CategoryPublicRead.model_validate(item) for item in items], total, pagination
    )
    return success_response(
        data=CategoryChildrenPage(
            parent=CategoryPublicRead.model_validate(parent),
            items=page.items,
            meta=page.meta,
        ),
        message=Message("categories.fetched"),
    )


@type_router.get(
    "/{slug}",
    response_model=APIResponse[CategoryTypePublicRead],
    summary="Get an active category type by slug",
    description=(
        "Open to anonymous callers. Inactive, deleted and unknown types "
        "answer `404`."
    ),
)
async def get_public_category_type(
    db: DbSession, slug: Annotated[str, Path(description="Category type slug.")]
) -> APIResponse[CategoryTypePublicRead]:
    category_type = await CategoryTypeService(db).get_public_by_slug(slug)

    return success_response(
        data=CategoryTypePublicRead.model_validate(category_type),
        message=Message("category_types.fetched_one"),
    )
