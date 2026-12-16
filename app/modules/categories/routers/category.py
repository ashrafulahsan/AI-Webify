"""Category endpoints: the tree, its custom fields and its picture.

Every route needs `category.view`; writes need their own code as well - see
[permissions.py](../permissions.py). A picture comes from the media library:
chosen there (`image_media_id`, which needs `media.view`) or uploaded into it
from here (which needs `media.create`). Fixed paths (`/tree`, `/by-slug/...`)
are declared before `/{category_id}`, which would otherwise claim them.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, UploadFile, status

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
from app.modules.categories.schemas.category import (
    CategoryCreate,
    CategoryCustomFieldsReplace,
    CategoryImageChoice,
    CategoryMove,
    CategoryNode,
    CategoryRead,
    CategoryReorder,
    CategorySummary,
    CategoryUpdate,
)
from app.modules.categories.services.category import CategoryService
from app.modules.media.dependencies import StorageDep
from app.modules.media.permissions import can_create as can_upload_media
from app.shared.custom_fields.schemas import CustomFieldRead
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/categories", tags=["Categories"], dependencies=[can_view()])

CategoryId = Annotated[uuid.UUID, Path(description="Category identifier.")]
ParentFilter = Annotated[
    uuid.UUID | None, Query(description="Return this category's direct children.")
]
RootsOnly = Annotated[bool, Query(description="Return only top-level categories.")]
StatusFilter = Annotated[
    CategoryStatus | None, Query(alias="status", description="Filter by status.")
]
FeaturedFilter = Annotated[
    bool | None, Query(description="Filter by the featured flag.")
]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]

LIST_DESCRIPTION = (
    "Paginated categories, in sibling order unless `sort_by` says otherwise. "
    "`parent_id` returns one category's direct children; `roots_only` the "
    "top level. Search looks at the default-language name, the slug and the "
    "description."
)


@router.get(
    "",
    response_model=APIResponse[Page[CategoryRead]],
    summary="List categories",
    description=LIST_DESCRIPTION,
)
async def list_categories(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    category_type_id: Annotated[
        uuid.UUID | None, Query(description="Filter by category type.")
    ] = None,
    parent_id: ParentFilter = None,
    roots_only: RootsOnly = False,
    category_status: StatusFilter = None,
    is_featured: FeaturedFilter = None,
) -> APIResponse[Page[CategoryRead]]:
    items, total = await CategoryService(db).list_categories(
        pagination,
        search=search.search,
        type_id=category_type_id,
        parent_id=parent_id,
        roots_only=roots_only,
        status=category_status,
        is_featured=is_featured,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [CategoryRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("categories.fetched"),
    )


@router.get(
    "/by-type/{category_type_slug}",
    response_model=APIResponse[Page[CategoryRead]],
    summary="List one category type's categories, by the type's slug",
    description=(
        "The same filters as the plain list, with the type named by its slug "
        "instead of `category_type_id`. `404` when no type has that slug."
    ),
)
async def list_categories_by_type_slug(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    category_type_slug: Annotated[str, Path(description="Category type slug.")],
    parent_id: ParentFilter = None,
    roots_only: RootsOnly = False,
    category_status: StatusFilter = None,
    is_featured: FeaturedFilter = None,
) -> APIResponse[Page[CategoryRead]]:
    items, total = await CategoryService(db).list_by_type_slug(
        pagination,
        category_type_slug,
        search=search.search,
        parent_id=parent_id,
        roots_only=roots_only,
        status=category_status,
        is_featured=is_featured,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [CategoryRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("categories.fetched"),
    )


@router.get(
    "/tree",
    response_model=APIResponse[list[CategoryNode]],
    summary="Get a category type's whole tree",
    description=(
        "Every category of one type, nested, from a single query: what a "
        "navigation menu needs. A category whose parent is left out by "
        "`active_only` is promoted to the top rather than dropped."
    ),
)
async def get_category_tree(
    db: DbSession,
    category_type_id: Annotated[uuid.UUID, Query(description="Which category type.")],
    active_only: Annotated[
        bool, Query(description="Leave inactive categories out.")
    ] = False,
) -> APIResponse[list[CategoryNode]]:
    tree = await CategoryService(db).tree(category_type_id, active_only=active_only)

    return success_response(data=tree, message=Message("categories.tree_fetched"))


@router.get(
    "/by-slug/{slug}",
    response_model=APIResponse[CategoryRead],
    summary="Get a category by slug",
)
async def get_category_by_slug(
    db: DbSession, slug: Annotated[str, Path(description="Category slug.")]
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).get_by_slug(slug)

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.fetched_one"),
    )


@router.get(
    "/by-parent/{category_slug}",
    response_model=APIResponse[list[CategorySummary]],
    summary="List a category's direct children, by the parent's slug",
    description="`GET /categories/{category_id}/children` for a caller that "
    "only has the parent's slug. `404` when no category has that slug.",
)
async def list_children_by_parent_slug(
    db: DbSession,
    category_slug: Annotated[str, Path(description="Parent category's slug.")],
) -> APIResponse[list[CategorySummary]]:
    children = await CategoryService(db).children_of_slug(category_slug)

    return success_response(
        data=[CategorySummary.model_validate(item) for item in children],
        message=Message("categories.children_fetched"),
    )


@router.get(
    "/{category_id}",
    response_model=APIResponse[CategoryRead],
    summary="Get a category",
)
async def get_category(
    db: DbSession, category_id: CategoryId
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).get(category_id)

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.fetched_one"),
    )


@router.get(
    "/{category_id}/children",
    response_model=APIResponse[list[CategorySummary]],
    summary="List a category's direct children",
)
async def list_children(
    db: DbSession, category_id: CategoryId
) -> APIResponse[list[CategorySummary]]:
    children = await CategoryService(db).children_of(category_id)

    return success_response(
        data=[CategorySummary.model_validate(item) for item in children],
        message=Message("categories.children_fetched"),
    )


@router.get(
    "/{category_id}/ancestors",
    response_model=APIResponse[list[CategorySummary]],
    summary="List a category's ancestors",
    description="Nearest parent first, up to the top level: what breadcrumbs need.",
)
async def list_ancestors(
    db: DbSession, category_id: CategoryId
) -> APIResponse[list[CategorySummary]]:
    ancestors = await CategoryService(db).ancestors_of(category_id)

    return success_response(
        data=[CategorySummary.model_validate(item) for item in ancestors],
        message=Message("categories.ancestors_fetched"),
    )


@router.get(
    "/{category_id}/custom-fields",
    response_model=APIResponse[list[CustomFieldRead]],
    summary="List a category's custom fields",
    description="In form order. A checkbox field's value is a list.",
)
async def list_custom_fields(
    db: DbSession, category_id: CategoryId
) -> APIResponse[list[CustomFieldRead]]:
    fields = await CategoryService(db).custom_fields(category_id)

    return success_response(
        data=[CustomFieldRead.model_validate(field) for field in fields],
        message=Message("categories.fields_fetched"),
    )


@router.put(
    "/{category_id}/custom-fields",
    response_model=APIResponse[list[CustomFieldRead]],
    summary="Replace a category's custom fields",
    description=(
        "Saves the whole set and nothing else about the category. Fields "
        "left out are removed, fields with an `id` are updated, the rest are "
        "added; `[]` removes them all. Each value is checked against its "
        "type: a `number` must be a number, a `boolean` true or false, a "
        "`radio`, `select` or `checkbox` value one of the field's `options`, "
        "an `image` or `url` a link starting with http://, https:// or /. "
        "For an `image` field, use a library file's `url`."
    ),
    dependencies=[can_update()],
)
async def replace_custom_fields(
    db: DbSession,
    actor: CurrentUser,
    category_id: CategoryId,
    payload: CategoryCustomFieldsReplace,
) -> APIResponse[list[CustomFieldRead]]:
    fields = await CategoryService(db).replace_custom_fields(
        category_id, payload.custom_fields, actor=actor
    )

    return success_response(
        data=[CustomFieldRead.model_validate(field) for field in fields],
        message=Message("categories.fields_updated"),
    )


@router.post(
    "/{category_id}/image",
    response_model=APIResponse[CategoryRead],
    summary="Upload a category's image",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "category's picture, in one step; needs `media.create` as well. The "
        "picture it replaces stays in the library. To use an image already "
        "there, `PUT` its id here instead."
    ),
    dependencies=[can_update(), can_upload_media()],
)
async def set_category_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    category_id: CategoryId,
    file: ImageFile,
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).set_image(
        category_id, file, storage, actor=actor
    )

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.image_updated"),
    )


@router.put(
    "/{category_id}/image",
    response_model=APIResponse[CategoryRead],
    summary="Choose a category's image from the media library",
    description=(
        "Makes an image already in the library the category's picture, as "
        "the picker popup's choice - the popup lists them with "
        "`GET /media/picker?accept=image`. Needs `media.view` as well, at a "
        "scope that reaches the file: with `own`, only your own uploads. "
        "The picture it replaces stays in the library."
    ),
    dependencies=[can_update()],
)
async def choose_category_image(
    db: DbSession,
    actor: CurrentUser,
    category_id: CategoryId,
    payload: CategoryImageChoice,
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).choose_image(
        category_id, payload.media_id, actor=actor
    )

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.image_updated"),
    )


@router.delete(
    "/{category_id}/image",
    response_model=APIResponse[CategoryRead],
    summary="Remove a category's image",
    description="The file stays in the media library.",
    dependencies=[can_update()],
)
async def clear_category_image(
    db: DbSession, actor: CurrentUser, category_id: CategoryId
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).clear_image(category_id, actor=actor)

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.image_removed"),
    )


@router.post(
    "",
    response_model=APIResponse[CategoryRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a category",
    description=(
        "The slug is derived from the name unless given; a repeated name "
        "gets `-1`, `-2`... A parent must be of the same type, and the tree "
        "may be at most five levels deep. `name` and `description` are "
        "stored as the request language's wording. `image_media_id` picks "
        "the picture from the media library. `custom_fields` follows the "
        "rules of `PUT /categories/{category_id}/custom-fields`."
    ),
    dependencies=[can_create()],
)
async def create_category(
    db: DbSession, actor: CurrentUser, payload: CategoryCreate
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).create(payload, actor=actor)

    return created_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.created"),
    )


@router.patch(
    "/{category_id}",
    response_model=APIResponse[CategoryRead],
    summary="Update a category",
    description=(
        "Partial update. `name` and `description` change the wording in the "
        "request language only. `parent_category_id: null` moves the "
        "category to the top level, and a new parent or type places it last "
        "among its new siblings. Changing the type is refused while the "
        "category has children. `image_media_id` picks a picture from the "
        "media library, `null` removes it. `custom_fields`, when sent, "
        "replaces the set."
    ),
    dependencies=[can_update()],
)
async def update_category(
    db: DbSession,
    actor: CurrentUser,
    category_id: CategoryId,
    payload: CategoryUpdate,
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).update(category_id, payload, actor=actor)

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.updated"),
    )


@router.post(
    "/{category_id}/reorder",
    response_model=APIResponse[list[CategorySummary]],
    summary="Reorder a category and its siblings",
    description=(
        "`ids` lists every live category under the same parent, this one "
        "included, in the order they should appear. Returns them in that "
        "order."
    ),
    dependencies=[can_update()],
)
async def reorder_categories(
    db: DbSession, actor: CurrentUser, category_id: CategoryId, payload: CategoryReorder
) -> APIResponse[list[CategorySummary]]:
    siblings = await CategoryService(db).reorder(category_id, payload.ids, actor=actor)

    return success_response(
        data=[CategorySummary.model_validate(item) for item in siblings],
        message=Message("categories.reordered"),
    )


@router.put(
    "/{category_id}/parent",
    response_model=APIResponse[CategoryRead],
    summary="Move a category",
    description=(
        "Re-parents the category, with its whole branch; `null` moves it to "
        "the top level. The new parent must be of the same type and not "
        "under the category itself, and the branch must still fit within "
        "five levels."
    ),
    dependencies=[can_update()],
)
async def move_category(
    db: DbSession, actor: CurrentUser, category_id: CategoryId, payload: CategoryMove
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).move(
        category_id, payload.parent_category_id, actor=actor
    )

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.moved"),
    )


@router.delete(
    "/{category_id}",
    response_model=APIResponse[None],
    summary="Delete a category",
    description=(
        "Soft delete. Refused with `409` while the category has "
        "subcategories: delete or move them first."
    ),
    dependencies=[can_delete()],
)
async def delete_category(
    db: DbSession, actor: CurrentUser, category_id: CategoryId
) -> APIResponse[None]:
    await CategoryService(db).delete(category_id, actor=actor)

    return deleted_response(Message("categories.deleted"))


@router.post(
    "/{category_id}/restore",
    response_model=APIResponse[CategoryRead],
    summary="Restore a deleted category",
    description="Refused with `409` while its type or parent is still deleted.",
    dependencies=[can_delete()],
)
async def restore_category(
    db: DbSession, actor: CurrentUser, category_id: CategoryId
) -> APIResponse[CategoryRead]:
    category = await CategoryService(db).restore(category_id, actor=actor)

    return success_response(
        data=CategoryRead.model_validate(category),
        message=Message("categories.restored"),
    )
