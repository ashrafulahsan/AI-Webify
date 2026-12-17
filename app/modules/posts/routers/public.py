"""Public post endpoints: what the website shows of posts, with no sign-in.

A visitor sees live posts only - published, dated in the past, not deleted -
filed under active categories of the Post Category taxonomy, and of their
comments the approved ones. Kept in its own router, with no permission at
all, rather than as an exception carved into the guarded routers.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep, SearchDep
from app.core.i18n import Message
from app.modules.posts.constants import PostOrder
from app.modules.posts.schemas.comment import CommentPublic
from app.modules.posts.schemas.post import PostPublicRead, PostPublicSummary
from app.modules.posts.services.comment import CommentService
from app.modules.posts.services.post import PostService
from app.shared.access.markers import public
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/public/posts",
    tags=["Public - Posts"],
    dependencies=[public()],
)

PostSlug = Annotated[str, Path(description="The post's slug.")]


@router.get(
    "",
    response_model=APIResponse[Page[PostPublicSummary]],
    summary="List live posts",
    description=(
        "Open to anonymous callers. Newest first, or with `order=manual` in "
        "the order editors set within each category. `category` keeps the "
        "posts of one category, by slug, and of its subcategories; `404` "
        "when no active post category has that slug. Text is in the request "
        "language; search looks at the default-language wording."
    ),
)
async def list_public_posts(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    category: Annotated[
        str | None, Query(description="A post category's slug.")
    ] = None,
    author_id: Annotated[
        uuid.UUID | None, Query(description="Only this author's posts.")
    ] = None,
    featured_only: Annotated[bool, Query(description="Only featured posts.")] = False,
    order: Annotated[PostOrder, Query(description="How to order them.")] = (
        PostOrder.LATEST
    ),
) -> APIResponse[Page[PostPublicSummary]]:
    posts, total = await PostService(db).list_public(
        pagination,
        category_slug=category,
        search=search.search,
        author_id=author_id,
        featured_only=featured_only,
        order=order,
    )

    return paginated_response(
        [PostPublicSummary.model_validate(post) for post in posts],
        total,
        pagination,
        message=Message("posts.fetched"),
    )


@router.get(
    "/{slug}",
    response_model=APIResponse[PostPublicRead],
    summary="Get a live post",
    description=(
        "With its content, featured video ready to embed, typed custom "
        "fields, reaction and comment counts, and `seo`: the complete "
        "metadata for the page's `<head>`. `404` for a post the website "
        "does not show."
    ),
)
async def get_public_post(db: DbSession, slug: PostSlug) -> APIResponse[PostPublicRead]:
    post = await PostService(db).get_public(slug)

    return success_response(
        data=PostPublicRead.model_validate(post),
        message=Message("posts.post_fetched"),
    )


@router.get(
    "/{slug}/comments",
    response_model=APIResponse[Page[CommentPublic]],
    summary="List a live post's comments",
    description=(
        "The approved top-level comments, oldest first, each with its "
        "approved replies. Paginated by top-level comment."
    ),
)
async def list_public_post_comments(
    db: DbSession, slug: PostSlug, pagination: PaginationDep
) -> APIResponse[Page[CommentPublic]]:
    comments, total = await CommentService(db).public_thread(slug, pagination)

    return paginated_response(
        [CommentPublic.model_validate(comment) for comment in comments],
        total,
        pagination,
        message=Message("posts.comments_fetched"),
    )
