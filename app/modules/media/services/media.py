"""Business logic for the media library.

A file goes through three states: in the library, in the trash (`deleted_at`
set; row and file kept, so it can come back), and gone (row, labels and file
removed by a permanent delete). It can leave the library only while no live
record uses it - see `usage.py`.

A file's title, alternative text and caption live in the `translations`
table under `labels.media_file.<id>.*`, one row per language, as a
category's name does: the request language's wording is written there, and
the row's own columns hold the default language's.
"""

import logging
import uuid
from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import ConflictException, ValidationException
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.media.constants import (
    MEDIA_SEARCH_FIELDS,
    MEDIA_TITLE_MAX_LENGTH,
    MediaType,
    media_label_key,
    media_label_prefix,
)
from app.modules.media.labels import media_label, media_title
from app.modules.media.models.media_file import MediaFile
from app.modules.media.repositories.media_file import MediaFileRepository
from app.modules.media.schemas.media_file import (
    MediaFileUpdate,
    clean_optional,
    clean_title,
)
from app.modules.media.services.upload import (
    FileUploadService,
    InspectedUpload,
    StoredFile,
    library_subdirectory,
)
from app.modules.media.storage.base import StorageBackend
from app.modules.media.usage import MediaUse, find_uses
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: Every kind of file the library takes.
EVERY_MEDIA_TYPE = frozenset(MediaType)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def default_title(file_name: str) -> str:
    """`summer-trip_01.jpg` -> `summer trip 01`: a title until one is given."""
    stem = file_name.rsplit(".", 1)[0] if "." in file_name[1:] else file_name
    title = " ".join(stem.replace("_", " ").replace("-", " ").split())
    return (title or file_name)[:MEDIA_TITLE_MAX_LENGTH]


class MediaService:
    """Coordinates the library's reads and writes.

    Owns the transaction: every public method that writes commits before
    returning. `add_upload` is the exception, for a caller that saves the
    new file together with its own change - see `CategoryService.set_image`.
    """

    def __init__(
        self, session: AsyncSession, storage: StorageBackend | None = None
    ) -> None:
        self.session = session
        self.storage = storage
        self.repository = MediaFileRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.MEDIA)
        self.labels = LabelWriter(session)
        #: Keys stored by `add_upload` and not yet committed.
        self._pending: list[str] = []

    # -- Reads ----------------------------------------------------------

    async def get(self, media_id: uuid.UUID) -> MediaFile:
        return await self.repository.get_or_raise(media_id)

    async def list_media(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        media_type: MediaType | None = None,
        uploaded_by: uuid.UUID | None = None,
        trashed: bool = False,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[MediaFile], int]:
        """The library, or with `trashed` the trash, newest first by default."""
        filters = []
        if media_type is not None:
            filters.append(Filter.eq("media_type", media_type.value))
        if uploaded_by is not None:
            filters.append(Filter.eq("created_by", uploaded_by))
        if trashed:
            filters.append(Filter.is_null("deleted_at", False))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=MEDIA_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
            include_deleted=trashed,
        )

    async def list_pickable(
        self,
        pagination: SupportsPagination,
        *,
        accept: Collection[MediaType] = EVERY_MEDIA_TYPE,
        search: str | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[MediaFile], int]:
        """The live files of the kinds `accept` names, for the media picker.

        The route's `media.view` guard narrows the query to the caller's
        reach, the same reach `MediaPicker` checks a chosen id against.
        """
        return await self.repository.paginate(
            pagination,
            filters=[Filter.in_("media_type", [kind.value for kind in accept])],
            search=search,
            search_fields=MEDIA_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def usage(self, media_id: uuid.UUID) -> list[MediaUse]:
        media = await self.repository.get_or_raise(media_id, include_deleted=True)
        return await find_uses(self.session, media)

    # -- Uploads --------------------------------------------------------

    async def upload(
        self,
        upload: UploadFile,
        *,
        actor: "User | None" = None,
        title: str | None = None,
        alt_text: str | None = None,
        caption: str | None = None,
    ) -> MediaFile:
        """Add one file to the library."""
        try:
            media = await self.add_upload(
                upload, actor=actor, title=title, alt_text=alt_text, caption=caption
            )
            await self.session.commit()
        except BaseException:
            await self.discard_pending()
            raise

        self._pending.clear()
        self.labels.publish()
        return media

    async def upload_many(
        self, uploads: Sequence[UploadFile], *, actor: "User | None" = None
    ) -> list[MediaFile]:
        """Add several files, all or none.

        Every file is checked before any is stored, so one refused file
        leaves the library as it was, and the error names it.
        """
        uploader = FileUploadService(self._storage())
        inspected: list[InspectedUpload] = []
        for upload in uploads:
            try:
                inspected.append(
                    await uploader.inspect(upload, accept=EVERY_MEDIA_TYPE)
                )
            except ValidationException as error:
                raise ValidationException(
                    Message(
                        "media.batch_file_refused",
                        file=upload.filename or "",
                        reason=error.text,
                    )
                ) from error

        try:
            created = []
            for item in inspected:
                stored = await uploader.store(item, subdirectory=library_subdirectory())
                self._pending.append(stored.storage_key)
                created.append(await self._record(stored, actor=actor))
            await self.session.commit()
        except BaseException:
            await self.discard_pending()
            raise

        self._pending.clear()
        self.labels.publish()
        logger.info("Uploaded %d files to the library", len(created))
        return created

    async def add_upload(
        self,
        upload: UploadFile,
        *,
        actor: "User | None" = None,
        accept: Collection[MediaType] = EVERY_MEDIA_TYPE,
        title: str | None = None,
        alt_text: str | None = None,
        caption: str | None = None,
    ) -> MediaFile:
        """Check and store `upload`, and stage its row - without committing.

        For a caller that commits it together with its own change. If that
        commit fails, `discard_pending()` removes the stored file again;
        once it succeeds, `publish()` the labels.
        """
        uploader = FileUploadService(self._storage())
        inspected = await uploader.inspect(upload, accept=accept)
        stored = await uploader.store(inspected, subdirectory=library_subdirectory())
        self._pending.append(stored.storage_key)
        return await self._record(
            stored, actor=actor, title=title, alt_text=alt_text, caption=caption
        )

    async def discard_pending(self) -> None:
        """Remove the files `add_upload` stored for a change that failed."""
        uploader = FileUploadService(self._storage())
        for key in self._pending:
            try:
                await uploader.delete(key)
            except Exception:
                logger.warning("Could not remove the abandoned upload %s", key)
        self._pending.clear()

    def publish(self) -> None:
        """After the caller's commit: forget the staged files, show the labels."""
        self._pending.clear()
        self.labels.publish()

    async def _record(
        self,
        stored: StoredFile,
        *,
        actor: "User | None",
        title: str | None = None,
        alt_text: str | None = None,
        caption: str | None = None,
    ) -> MediaFile:
        """The library row for a stored file, its labels and its activity."""
        title = clean_title(title) if title and title.strip() else None
        alt_text, caption = clean_optional(alt_text), clean_optional(caption)

        media = await self.repository.create(
            title=title or default_title(stored.file_name),
            alt_text=alt_text,
            caption=caption,
            file_name=stored.file_name,
            storage_key=stored.storage_key,
            url=stored.url,
            media_type=stored.media_type.value,
            mime_type=stored.mime_type,
            extension=stored.extension,
            size_bytes=stored.size_bytes,
            width=stored.width,
            height=stored.height,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        await self.labels.write(
            get_current_language(),
            {
                media_label_key(media.id, "title"): media.title,
                media_label_key(media.id, "alt_text"): alt_text,
                media_label_key(media.id, "caption"): caption,
            },
        )
        await self.activity.record(
            ActivityAction.CREATE,
            entity=media,
            description=Message("activity.media.uploaded", file=media_label(media)),
            new_values=snapshot(media),
        )
        return media

    # -- Writes ---------------------------------------------------------

    async def update(
        self,
        media_id: uuid.UUID,
        payload: MediaFileUpdate,
        *,
        actor: "User | None" = None,
    ) -> MediaFile:
        """Change a file's title, alternative text or caption."""
        media = await self.repository.get_or_raise(media_id)
        changes = payload.model_dump(exclude_unset=True)
        if "title" in changes and changes["title"] is None:
            changes.pop("title")  # a file always has a title
        if not changes:
            return media

        language = get_current_language()
        labels = dict(changes)
        before = {field: self._current_label(media, field) for field in labels}

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            changes = {}

        updated = await self.repository.update(
            media, **changes, updated_by=_actor_id(actor)
        )
        await self.labels.write(
            language,
            {
                media_label_key(updated.id, field): value
                for field, value in labels.items()
            },
        )

        old_values, new_values = diff(before, labels)
        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.media.updated",
                    file=media_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def delete(self, media_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Move a file to the trash, refusing while a live record uses it."""
        media = await self.repository.get_or_raise(media_id)
        await self._ensure_unused(media)

        before = snapshot(media)
        media.updated_by = _actor_id(actor)
        await self.repository.soft_delete(media)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=media,
            description=Message("activity.media.trashed", file=media_label(media)),
            old_values=before,
        )
        await self.session.commit()
        logger.info("Moved %s to the trash", media.storage_key)

    async def restore(
        self, media_id: uuid.UUID, *, actor: "User | None" = None
    ) -> MediaFile:
        """Bring a file back from the trash."""
        media = await self.repository.get_or_raise(media_id, include_deleted=True)
        if media.deleted_at is None:
            return media

        media.updated_by = _actor_id(actor)
        restored = await self.repository.restore(media)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message("activity.media.restored", file=media_label(restored)),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    async def purge(self, media_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Delete a file in the trash for good: its row, labels and bytes.

        Deleted records that still refer to it let go through their foreign
        keys. The bytes go last, after the commit and best effort: a file
        left behind wastes space, a row pointing at nothing breaks a page.
        """
        media = await self.repository.get_or_raise(media_id, include_deleted=True)
        if media.deleted_at is None:
            raise ConflictException(
                Message("media.not_in_trash", file=media_title(media))
            )
        # Restoring a category or gallery can bring back a use of a file
        # that was already in the trash.
        await self._ensure_unused(media)

        before = snapshot(media)
        storage_key = media.storage_key
        await self.labels.remove_prefix(media_label_prefix(media.id))
        await self.activity.record(
            ActivityAction.DELETE,
            entity=media,
            description=Message("activity.media.purged", file=media.file_name),
            old_values=before,
        )
        await self.repository.delete(media)
        await self.session.commit()
        self.labels.publish()

        try:
            await FileUploadService(self._storage()).delete(storage_key)
        except Exception:
            logger.warning("Could not remove the deleted file %s", storage_key)
        logger.info("Deleted %s for good", storage_key)

    # -- Helpers --------------------------------------------------------

    async def _ensure_unused(self, media: MediaFile) -> None:
        uses = await find_uses(self.session, media)
        if uses:
            raise ConflictException(
                Message("media.in_use", file=media_title(media), count=len(uses))
            )

    def _storage(self) -> StorageBackend:
        if self.storage is None:
            raise RuntimeError("MediaService needs a storage backend to do this.")
        return self.storage

    @staticmethod
    def _current_label(media: MediaFile, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(media_label_key(media.id, field), getattr(media, field))
