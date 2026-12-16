"""Public gallery endpoints: what the website reads, with no sign-in.

A visitor sees active galleries only, and only the files of each that are
still in the library: a file moved to the trash drops out of every gallery
on the website at once.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.core.dependencies import DbSession, PaginationDep
from app.core.i18n import Message
from app.modules.galleries.schemas.gallery import (
    GalleryPublicRead,
    GalleryPublicSummary,
)
from app.modules.galleries.services.gallery import GalleryService
from app.shared.access.markers import public
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    paginated_response,
    success_response,
)

router = APIRouter(
    prefix="/public/galleries",
    tags=["Public - Galleries"],
    dependencies=[public()],
)


@router.get(
    "",
    response_model=APIResponse[Page[GalleryPublicSummary]],
    summary="List active galleries",
    description=(
        "Open to anonymous callers. Newest first, each with its cover and "
        "how many files it shows. Names are in the request language."
    ),
)
async def list_public_galleries(
    db: DbSession,
    pagination: PaginationDep,
    search: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=255,
            description="Matches the default-language name, the slug and the "
            "description.",
        ),
    ] = None,
) -> APIResponse[Page[GalleryPublicSummary]]:
    items, total = await GalleryService(db).list_public(
        pagination, search=search.strip() if search else None
    )

    return paginated_response(
        [GalleryPublicSummary.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("galleries.fetched"),
    )


@router.get(
    "/{slug}",
    response_model=APIResponse[GalleryPublicRead],
    summary="Get an active gallery with its files",
    description=(
        "Open to anonymous callers. The files come in display order, each "
        "with its URL, title, alternative text and caption in the request "
        "language. `404` when no active gallery has that slug."
    ),
)
async def get_public_gallery(
    db: DbSession, slug: Annotated[str, Path(description="Gallery slug.")]
) -> APIResponse[GalleryPublicRead]:
    gallery = await GalleryService(db).get_public_by_slug(slug)

    return success_response(
        data=GalleryPublicRead.model_validate(gallery),
        message=Message("galleries.fetched_one"),
    )
