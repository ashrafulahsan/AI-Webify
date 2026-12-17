"""Post endpoints: writing, publishing and arranging posts.

Every route needs `post.view`; writes need their own code as well - see
[permissions.py](../permissions.py). Publication has routes of its own,
guarded by `post.publish`, rather than a `status` field on the update. A
picture comes from the media library: chosen there (which needs
`media.view`) or uploaded into it from here (which needs `media.create`).
Fixed paths (`/categories`, `/by-slug`) are declared before `/{post_id}`.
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
from app.modules.posts.constants import PostStatus, ReactionType
from app.modules.posts.permissions import (
    can_create,
    can_delete,
    can_publish,
    can_update,
    can_view,
)
from app.modules.posts.schemas.post import (
    PostCreate,
    PostCustomFieldsReplace,
    PostImageChoice,
    PostPublish,
    PostRead,
    PostReorder,
    PostReorderedItem,
    PostSummary,
    PostUpdate,
)
from app.modules.posts.schemas.reaction import PostReactionRead
from app.modules.posts.services.post import PostService
from app.modules.posts.services.reaction import ReactionService
from app.shared.custom_fields.schemas import CustomFieldRead
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/posts", tags=["Posts"], dependencies=[can_view()])

PostId = Annotated[uuid.UUID, Path(description="Post identifier.")]
ImageFile = Annotated[
    UploadFile,
    File(description="A JPEG, PNG, WebP or GIF image, within the image size limit."),
]


@router.get(
    "",
    response_model=APIResponse[Page[PostSummary]],
    summary="List posts",
    description=(
        "Paginated posts of every status, newest first; with "
        "`post_category_id`, that category's posts in their order, unless "
        "`sort_by` says otherwise. Search looks at the default-language "
        "title, excerpt and content, and the slug."
    ),
)
async def list_posts(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    post_category_id: Annotated[
        uuid.UUID | None, Query(description="Filter by category.")
    ] = None,
    post_status: Annotated[
        PostStatus | None, Query(alias="status", description="Filter by status.")
    ] = None,
    author_id: Annotated[
        uuid.UUID | None, Query(description="Filter by byline.")
    ] = None,
    is_featured: Annotated[
        bool | None, Query(description="Only featured, or only other, posts.")
    ] = None,
) -> APIResponse[Page[PostSummary]]:
    posts, total = await PostService(db).list_posts(
        pagination,
        search=search.search,
        post_category_id=post_category_id,
        status=post_status,
        author_id=author_id,
        is_featured=is_featured,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [PostSummary.model_validate(post) for post in posts],
        total,
        pagination,
        message=Message("posts.fetched"),
    )


@router.get(
    "/categories",
    response_model=APIResponse[list[CategorySummary]],
    summary="List the categories a post can be filed under",
    description=(
        "The active categories of the Post Category type, in tree order: "
        "what the post form offers for `post_category_id`."
    ),
)
async def list_post_categories(db: DbSession) -> APIResponse[list[CategorySummary]]:
    categories = await PostService(db).categories()

    return success_response(
        data=[CategorySummary.model_validate(category) for category in categories],
        message=Message("posts.categories_fetched"),
    )


@router.get(
    "/by-slug/{slug}",
    response_model=APIResponse[PostRead],
    summary="Get a post by slug",
)
async def get_post_by_slug(
    db: DbSession, slug: Annotated[str, Path(description="The post's slug.")]
) -> APIResponse[PostRead]:
    post = await PostService(db).get_by_slug(slug)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.post_fetched")
    )


@router.get(
    "/{post_id}",
    response_model=APIResponse[PostRead],
    summary="Get a post",
    description=(
        "With its custom fields, its stored metadata (`seo`) and what the "
        "website renders of it (`seo_resolved`), and its reaction and "
        "comment counts."
    ),
)
async def get_post(db: DbSession, post_id: PostId) -> APIResponse[PostRead]:
    post = await PostService(db).get(post_id)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.post_fetched")
    )


@router.post(
    "",
    response_model=APIResponse[PostRead],
    status_code=status.HTTP_201_CREATED,
    summary="Create a post",
    description=(
        "Saved as a draft, under an active category of the Post Category "
        "type, last in it unless `sort_order` says otherwise. The byline is "
        "yours unless `author_id` names another account. The featured video "
        "is a YouTube link (`featured_video_url`) or a library video "
        "(`featured_video_media_id`), not both. The text, metadata included, "
        "is stored as the request language's wording."
    ),
    dependencies=[can_create()],
)
async def create_post(
    db: DbSession, actor: CurrentUser, payload: PostCreate
) -> APIResponse[PostRead]:
    post = await PostService(db).create(payload, actor=actor)

    return created_response(
        data=PostRead.model_validate(post), message=Message("posts.created")
    )


@router.patch(
    "/{post_id}",
    response_model=APIResponse[PostRead],
    summary="Update a post",
    description=(
        "Partial update. The status changes through `publish`, `unpublish` "
        "and `archive` instead. Giving one featured video takes the other "
        "away. Moving the post to another category places it last there. "
        "`custom_fields` replaces the set; in `seo` only the fields sent "
        "change. The text changes the wording in the request language only."
    ),
    dependencies=[can_update()],
)
async def update_post(
    db: DbSession, actor: CurrentUser, post_id: PostId, payload: PostUpdate
) -> APIResponse[PostRead]:
    post = await PostService(db).update(post_id, payload, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.updated")
    )


@router.post(
    "/{post_id}/reorder",
    response_model=APIResponse[list[PostReorderedItem]],
    summary="Reorder a category's posts",
    description=(
        "`ids` lists every live post of the same category, this one "
        "included, in the order they should appear. Returns them in that "
        "order. The website lists them so with `order=manual`."
    ),
    dependencies=[can_update()],
)
async def reorder_posts(
    db: DbSession, actor: CurrentUser, post_id: PostId, payload: PostReorder
) -> APIResponse[list[PostReorderedItem]]:
    posts = await PostService(db).reorder(post_id, payload.ids, actor=actor)

    return success_response(
        data=[PostReorderedItem.model_validate(post) for post in posts],
        message=Message("posts.reordered"),
    )


@router.post(
    "/{post_id}/publish",
    response_model=APIResponse[PostRead],
    summary="Publish or schedule a post",
    description=(
        "Takes the post live. A future `published_at` schedules it: the "
        "website shows it from that moment, with nothing more to do. Without "
        "one it goes live on the date it first went live, else now. `409` "
        "for a post published already, unless `published_at` moves its date. "
        "The category must be active."
    ),
    dependencies=[can_publish()],
)
async def publish_post(
    db: DbSession, actor: CurrentUser, post_id: PostId, payload: PostPublish
) -> APIResponse[PostRead]:
    post = await PostService(db).publish(post_id, payload.published_at, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.published")
    )


@router.post(
    "/{post_id}/unpublish",
    response_model=APIResponse[PostRead],
    summary="Take a post back to draft",
    description=(
        "Off the website, live or scheduled; its date is kept for when it is "
        "published again. `409` for a post that is not published."
    ),
    dependencies=[can_publish()],
)
async def unpublish_post(
    db: DbSession, actor: CurrentUser, post_id: PostId
) -> APIResponse[PostRead]:
    post = await PostService(db).unpublish(post_id, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.unpublished")
    )


@router.post(
    "/{post_id}/archive",
    response_model=APIResponse[PostRead],
    summary="Archive a post",
    description=(
        "Retires the post: off the website, kept with its comments and "
        "reactions. `409` for a post archived already."
    ),
    dependencies=[can_publish()],
)
async def archive_post(
    db: DbSession, actor: CurrentUser, post_id: PostId
) -> APIResponse[PostRead]:
    post = await PostService(db).archive(post_id, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.archived")
    )


@router.post(
    "/{post_id}/image",
    response_model=APIResponse[PostRead],
    summary="Upload a post's featured image",
    description=(
        "Adds the uploaded image to the media library and makes it the "
        "post's picture, in one step; needs `media.create` as well. The "
        "picture it replaces stays in the library. To use an image already "
        "there, `PUT` its id here instead."
    ),
    dependencies=[can_update(), can_upload_media()],
)
async def set_post_image(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    post_id: PostId,
    file: ImageFile,
) -> APIResponse[PostRead]:
    post = await PostService(db).set_image(post_id, file, storage, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.image_updated")
    )


@router.put(
    "/{post_id}/image",
    response_model=APIResponse[PostRead],
    summary="Choose a post's featured image from the media library",
    description=(
        "Makes an image already in the library the post's picture, as the "
        "picker popup's choice - the popup lists them with "
        "`GET /media/picker?accept=image`. Needs `media.view` as well, at a "
        "scope that reaches the file. The picture it replaces stays in the "
        "library."
    ),
    dependencies=[can_update()],
)
async def choose_post_image(
    db: DbSession, actor: CurrentUser, post_id: PostId, payload: PostImageChoice
) -> APIResponse[PostRead]:
    post = await PostService(db).choose_image(post_id, payload.media_id, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.image_updated")
    )


@router.delete(
    "/{post_id}/image",
    response_model=APIResponse[PostRead],
    summary="Remove a post's featured image",
    description="The file stays in the media library.",
    dependencies=[can_update()],
)
async def clear_post_image(
    db: DbSession, actor: CurrentUser, post_id: PostId
) -> APIResponse[PostRead]:
    post = await PostService(db).clear_image(post_id, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.image_removed")
    )


@router.get(
    "/{post_id}/custom-fields",
    response_model=APIResponse[list[CustomFieldRead]],
    summary="Get a post's custom fields",
    description="In form order, each with its value.",
)
async def get_post_custom_fields(
    db: DbSession, post_id: PostId
) -> APIResponse[list[CustomFieldRead]]:
    fields = await PostService(db).custom_fields(post_id)

    return success_response(
        data=[CustomFieldRead.model_validate(field) for field in fields],
        message=Message("posts.fields_fetched"),
    )


@router.put(
    "/{post_id}/custom-fields",
    response_model=APIResponse[list[CustomFieldRead]],
    summary="Replace a post's custom fields",
    description=(
        "Saves the whole set: fields left out are removed, fields with an "
        "`id` are updated, the rest are added. Each value is checked against "
        "its field's type; a required field needs a value."
    ),
    dependencies=[can_update()],
)
async def replace_post_custom_fields(
    db: DbSession, actor: CurrentUser, post_id: PostId, payload: PostCustomFieldsReplace
) -> APIResponse[list[CustomFieldRead]]:
    fields = await PostService(db).replace_custom_fields(
        post_id, payload.custom_fields, actor=actor
    )

    return success_response(
        data=[CustomFieldRead.model_validate(field) for field in fields],
        message=Message("posts.fields_updated"),
    )


@router.get(
    "/{post_id}/reactions",
    response_model=APIResponse[Page[PostReactionRead]],
    summary="List who reacted to a post",
    description="Newest first; `reaction` keeps one kind.",
)
async def list_post_reactions(
    db: DbSession,
    post_id: PostId,
    pagination: PaginationDep,
    sort: SortDep,
    reaction: Annotated[
        ReactionType | None, Query(description="Only this reaction.")
    ] = None,
) -> APIResponse[Page[PostReactionRead]]:
    reactions, total = await ReactionService(db).list_for_post(
        post_id,
        pagination,
        reaction=reaction,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [PostReactionRead.model_validate(entry) for entry in reactions],
        total,
        pagination,
        message=Message("posts.reactions_fetched"),
    )


@router.delete(
    "/{post_id}",
    response_model=APIResponse[None],
    summary="Delete a post",
    description=(
        "Soft delete: off the website and out of the admin list. Its "
        "comments, reactions and labels are kept for a restore."
    ),
    dependencies=[can_delete()],
)
async def delete_post(
    db: DbSession, actor: CurrentUser, post_id: PostId
) -> APIResponse[None]:
    await PostService(db).delete(post_id, actor=actor)

    return deleted_response(Message("posts.deleted"))


@router.post(
    "/{post_id}/restore",
    response_model=APIResponse[PostRead],
    summary="Restore a deleted post",
    description=(
        "Refused with `409` while its category is still deleted. Files moved "
        "to the trash meanwhile are let go."
    ),
    dependencies=[can_delete()],
)
async def restore_post(
    db: DbSession, actor: CurrentUser, post_id: PostId
) -> APIResponse[PostRead]:
    post = await PostService(db).restore(post_id, actor=actor)

    return success_response(
        data=PostRead.model_validate(post), message=Message("posts.restored")
    )
