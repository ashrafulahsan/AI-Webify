"""Media library endpoints: upload, describe, find where used, trash and delete.

Every route needs `media.view`; writes need their own code as well - see
[permissions.py](../permissions.py). Held at `own`, a code reaches only the
files its holder uploaded. The files themselves are served under `/media`,
outside the API, at the `url` each one carries.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Path, Query, UploadFile, status

from app.core.dependencies import DbSession, PaginationDep, SearchDep, SortDep
from app.core.i18n import Message
from app.modules.auth.dependencies import CurrentUser
from app.modules.media.constants import (
    MAX_BATCH_UPLOAD,
    MEDIA_ALT_TEXT_MAX_LENGTH,
    MEDIA_TITLE_MAX_LENGTH,
    MediaType,
)
from app.modules.media.dependencies import StorageDep
from app.modules.media.permissions import (
    can_create,
    can_delete,
    can_update,
    can_view,
)
from app.modules.media.schemas.media_file import (
    MediaFileRead,
    MediaFileUpdate,
    MediaPickerItem,
    MediaUseRead,
)
from app.modules.media.schemas.picker import MediaPickerOptions
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import kinds_in_order, picker_options
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/media", tags=["Media"], dependencies=[can_view()])

MediaId = Annotated[uuid.UUID, Path(description="Media file identifier.")]
AcceptFilter = Annotated[
    list[MediaType] | None,
    Query(
        description="The kinds of file the field takes - `image`, `document`, "
        "`video` - repeated for several (`?accept=image&accept=video`). Every "
        "kind when left out."
    ),
]

ACCEPTED_FILES = (
    "Images (JPEG, PNG, WebP, GIF), documents (PDF, Word, Excel, PowerPoint, "
    "plain text, CSV) and videos (MP4, QuickTime, WebM). The contents must "
    "match the extension, and each kind has its own size limit. SVG and HTML "
    "are refused: they can carry script."
)


@router.get(
    "",
    response_model=APIResponse[Page[MediaFileRead]],
    summary="List the media library",
    description=(
        "Newest first unless `sort_by` says otherwise. `trashed=true` lists "
        "the trash instead. Search looks at the default-language title and "
        "the uploaded file name."
    ),
)
async def list_media(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    media_type: Annotated[
        MediaType | None, Query(description="Only images, documents or videos.")
    ] = None,
    uploaded_by: Annotated[
        uuid.UUID | None, Query(description="Only the files this user uploaded.")
    ] = None,
    trashed: Annotated[bool, Query(description="List the files in the trash.")] = False,
) -> APIResponse[Page[MediaFileRead]]:
    items, total = await MediaService(db).list_media(
        pagination,
        search=search.search,
        media_type=media_type,
        uploaded_by=uploaded_by,
        trashed=trashed,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )

    return paginated_response(
        [MediaFileRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("media.fetched"),
    )


@router.post(
    "",
    response_model=APIResponse[MediaFileRead],
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file",
    description=(
        f"{ACCEPTED_FILES}\n\nThe title defaults to the file's name. "
        "`title`, `alt_text` and `caption` are stored as the request "
        "language's wording. Use the returned `id` to give a category its "
        "image or to put the file in a gallery."
    ),
    dependencies=[can_create()],
)
async def upload_media(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    file: Annotated[UploadFile, File(description="The file to add.")],
    title: Annotated[str | None, Form(max_length=MEDIA_TITLE_MAX_LENGTH)] = None,
    alt_text: Annotated[
        str | None,
        Form(
            max_length=MEDIA_ALT_TEXT_MAX_LENGTH,
            description="What an image shows, for screen readers.",
        ),
    ] = None,
    caption: Annotated[str | None, Form()] = None,
) -> APIResponse[MediaFileRead]:
    media = await MediaService(db, storage).upload(
        file, actor=actor, title=title, alt_text=alt_text, caption=caption
    )

    return created_response(
        data=MediaFileRead.model_validate(media), message=Message("media.uploaded")
    )


@router.post(
    "/batch",
    response_model=APIResponse[list[MediaFileRead]],
    status_code=status.HTTP_201_CREATED,
    summary="Upload several files",
    description=(
        f"Up to {MAX_BATCH_UPLOAD} files, all or none: every file is checked "
        "before any is stored, and a refused one is named in the error. "
        f"{ACCEPTED_FILES} Titles default to the file names."
    ),
    dependencies=[can_create()],
)
async def upload_media_batch(
    db: DbSession,
    actor: CurrentUser,
    storage: StorageDep,
    files: Annotated[
        list[UploadFile],
        File(
            min_length=1,
            max_length=MAX_BATCH_UPLOAD,
            description="The files to add.",
        ),
    ],
) -> APIResponse[list[MediaFileRead]]:
    created = await MediaService(db, storage).upload_many(files, actor=actor)

    return created_response(
        data=[MediaFileRead.model_validate(item) for item in created],
        message=Message("media.batch_uploaded", count=len(created)),
    )


@router.get(
    "/picker",
    response_model=APIResponse[Page[MediaPickerItem]],
    summary="List the files the media picker can offer",
    description=(
        "The admin panel's picker popup: the live files of the kinds the "
        "field takes, newest first, that the caller may choose - with "
        "`media.view` at `own`, only their own uploads. Send the chosen "
        "file's `id` to the record (`image_media_id`, a gallery's "
        "`media_ids`). To add a new file from the popup, upload it with "
        "`POST /media` and use the `id` that returns. Search looks at the "
        "default-language title and the uploaded file name."
    ),
)
async def list_pickable_media(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    sort: SortDep,
    accept: AcceptFilter = None,
) -> APIResponse[Page[MediaPickerItem]]:
    items, total = await MediaService(db).list_pickable(
        pagination,
        accept=kinds_in_order(accept),
        search=search.search,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )
    return paginated_response(
        [MediaPickerItem.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("media.fetched"),
    )


@router.get(
    "/picker/options",
    response_model=APIResponse[MediaPickerOptions],
    summary="Get what the media picker may offer you",
    description=(
        "Whether the popup offers uploading (`can_upload`: the caller holds "
        "`media.create`), whose files it lists, and, for each kind the field "
        "takes, the accepted extensions, types and size limit - so the "
        "browser can refuse a wrong file before sending it. `input_accept` "
        "is ready for a file input's `accept` attribute."
    ),
)
async def get_picker_options(
    actor: CurrentUser, accept: AcceptFilter = None
) -> APIResponse[MediaPickerOptions]:
    return success_response(
        data=picker_options(actor, accept),
        message=Message("media.picker_options_fetched"),
    )


@router.get(
    "/{media_id}",
    response_model=APIResponse[MediaFileRead],
    summary="Get a file",
)
async def get_media(db: DbSession, media_id: MediaId) -> APIResponse[MediaFileRead]:
    media = await MediaService(db).get(media_id)

    return success_response(
        data=MediaFileRead.model_validate(media), message=Message("media.fetched_one")
    )


@router.get(
    "/{media_id}/usage",
    response_model=APIResponse[list[MediaUseRead]],
    summary="List where a file is used",
    description=(
        "Every live category, gallery and menu item using the file: as a "
        "category's image or in its image fields, as a gallery's item or "
        "cover, as a menu item's image. A file in use cannot be moved to the "
        "trash."
    ),
)
async def get_media_usage(
    db: DbSession, media_id: MediaId
) -> APIResponse[list[MediaUseRead]]:
    uses = await MediaService(db).usage(media_id)

    return success_response(
        data=[MediaUseRead.model_validate(use) for use in uses],
        message=Message("media.usage_fetched"),
    )


@router.patch(
    "/{media_id}",
    response_model=APIResponse[MediaFileRead],
    summary="Update a file's title, alternative text or caption",
    description=(
        "Partial update, in the request language only. The file itself "
        "cannot be replaced: upload a new one."
    ),
    dependencies=[can_update()],
)
async def update_media(
    db: DbSession, actor: CurrentUser, media_id: MediaId, payload: MediaFileUpdate
) -> APIResponse[MediaFileRead]:
    media = await MediaService(db).update(media_id, payload, actor=actor)

    return success_response(
        data=MediaFileRead.model_validate(media), message=Message("media.updated")
    )


@router.delete(
    "/{media_id}",
    response_model=APIResponse[None],
    summary="Move a file to the trash",
    description=(
        "The file stays stored and can be restored. Refused with `409` while "
        "a live category, gallery or menu item uses it: see "
        "`GET /media/{media_id}/usage`."
    ),
    dependencies=[can_delete()],
)
async def delete_media(
    db: DbSession, actor: CurrentUser, media_id: MediaId
) -> APIResponse[None]:
    await MediaService(db).delete(media_id, actor=actor)

    return deleted_response(Message("media.deleted"))


@router.post(
    "/{media_id}/restore",
    response_model=APIResponse[MediaFileRead],
    summary="Restore a file from the trash",
    dependencies=[can_delete()],
)
async def restore_media(
    db: DbSession, actor: CurrentUser, media_id: MediaId
) -> APIResponse[MediaFileRead]:
    media = await MediaService(db).restore(media_id, actor=actor)

    return success_response(
        data=MediaFileRead.model_validate(media), message=Message("media.restored")
    )


@router.delete(
    "/{media_id}/permanent",
    response_model=APIResponse[None],
    summary="Delete a file for good",
    description=(
        "Only for a file already in the trash (`409` otherwise). Removes the "
        "stored file, its record and its translations; deleted categories and "
        "galleries that still pointed at it let go."
    ),
    dependencies=[can_delete()],
)
async def purge_media(
    db: DbSession, actor: CurrentUser, storage: StorageDep, media_id: MediaId
) -> APIResponse[None]:
    await MediaService(db, storage).purge(media_id, actor=actor)

    return deleted_response(Message("media.purged"))
