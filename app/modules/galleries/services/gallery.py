"""Business logic for galleries.

A gallery holds references to library files, never files of its own. The
files are chosen through `MediaPicker`, so putting one in a gallery takes
`media.view` at a scope that reaches it - the same reach that lets the
caller find it in the library. Files already in a gallery keep their place
whoever uploaded them.

A gallery's name and description live in the `translations` table under
`labels.gallery.<slug>.*`, as a category's do.
"""

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import BadRequestException, NotFoundException
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.galleries.constants import (
    GALLERY_SEARCH_FIELDS,
    GALLERY_SLUG_MAX_LENGTH,
    LABEL_FIELDS,
    MAX_GALLERY_ITEMS,
    GalleryStatus,
    gallery_label_key,
    gallery_label_prefix,
)
from app.modules.galleries.labels import gallery_label
from app.modules.galleries.models.gallery import Gallery
from app.modules.galleries.models.gallery_item import GalleryItem
from app.modules.galleries.repositories.gallery import GalleryRepository
from app.modules.galleries.schemas.gallery import GalleryCreate, GalleryUpdate
from app.modules.media.constants import MediaType
from app.modules.media.labels import media_label
from app.modules.media.models.media_file import MediaFile
from app.modules.media.services.picker import MediaPicker
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    snapshot,
)
from app.shared.utils.slug import generate_unique_slug, requested_slug, slugify

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: A cover is shown as a picture.
COVER_TYPES = frozenset({MediaType.IMAGE})


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _media_ids(gallery: Gallery) -> list[str]:
    """The gallery's files in order, as the activity log records them."""
    return [str(item.media_id) for item in gallery.items]


class GalleryService:
    """Coordinates gallery reads and writes.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = GalleryRepository(session)
        self.picker = MediaPicker(session)
        self.activity = ActivityLogService(session, ActivityModule.GALLERIES)
        self.labels = LabelWriter(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, gallery_id: uuid.UUID) -> Gallery:
        return await self.repository.get_or_raise(gallery_id)

    async def get_by_slug(self, slug: str) -> Gallery:
        found = await self.repository.get_by_slug(slug)
        if found is None:
            raise NotFoundException("gallery")
        return found

    async def get_public_by_slug(self, slug: str) -> Gallery:
        """An active gallery, for the website; an inactive one reads as missing."""
        found = await self.repository.get_by_slug(slug)
        if found is None or not found.is_active:
            raise NotFoundException("gallery")
        return found

    async def list_galleries(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        status: GalleryStatus | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[list[Gallery], int]:
        filters = []
        if status is not None:
            filters.append(Filter.eq("status", status.value))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=GALLERY_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def list_public(
        self, pagination: SupportsPagination, *, search: str | None = None
    ) -> tuple[list[Gallery], int]:
        """Active galleries, newest first, for an anonymous visitor."""
        return await self.list_galleries(
            pagination, search=search, status=GalleryStatus.ACTIVE
        )

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: GalleryCreate, *, actor: "User | None" = None
    ) -> Gallery:
        media = await self.picker.pick(payload.media_ids, actor=actor)
        if payload.cover_media_id is not None:
            await self.picker.pick_one(
                payload.cover_media_id, actor=actor, accept=COVER_TYPES
            )

        slug = (
            await requested_slug(
                payload.slug,
                self.repository.slug_exists,
                resource="gallery",
                max_length=GALLERY_SLUG_MAX_LENGTH,
            )
            if payload.slug
            else await generate_unique_slug(
                payload.name,
                self.repository.slug_exists,
                max_length=GALLERY_SLUG_MAX_LENGTH,
                start=1,
            )
        )

        created = await self.repository.create(
            name=payload.name,
            slug=slug,
            description=payload.description,
            status=payload.status.value,
            cover_media_id=payload.cover_media_id,
            # The file goes on each item too, so the response renders it
            # without a lazy load.
            items=self._items(media),
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        await self.labels.write(
            get_current_language(),
            {
                gallery_label_key(slug, "name"): payload.name,
                gallery_label_key(slug, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.galleries.created", gallery=gallery_label(created)
            ),
            new_values=snapshot(created) | {"media_ids": _media_ids(created)},
        )
        await self.session.commit()
        self.labels.publish()

        # Loads `cover_media` inside an await rather than at rendering time.
        await self.session.refresh(created)
        logger.info("Created gallery %s", created.slug)
        return created

    async def update(
        self,
        gallery_id: uuid.UUID,
        payload: GalleryUpdate,
        *,
        actor: "User | None" = None,
    ) -> Gallery:
        gallery = await self.repository.get_or_raise(gallery_id)
        changes = payload.model_dump(exclude_unset=True)

        for field in ("name", "status", "slug"):
            if field in changes and changes[field] is None:
                changes.pop(field)  # none of them can be emptied
        if not changes:
            return gallery

        if changes.get("cover_media_id") is not None and (
            changes["cover_media_id"] != gallery.cover_media_id
        ):
            await self.picker.pick_one(
                changes["cover_media_id"], actor=actor, accept=COVER_TYPES
            )

        language = get_current_language()
        labels = {field: changes[field] for field in LABEL_FIELDS if field in changes}

        if "status" in changes:
            changes["status"] = changes["status"].value

        old_slug = gallery.slug
        if "slug" in changes:
            if slugify(changes["slug"]) == old_slug:
                changes.pop("slug")  # its own slug sent back unchanged
            else:
                changes["slug"] = await requested_slug(
                    changes["slug"],
                    self.repository.slug_exists,
                    current=old_slug,
                    resource="gallery",
                    max_length=GALLERY_SLUG_MAX_LENGTH,
                )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in LABEL_FIELDS:
                changes.pop(field, None)

        before = snapshot(gallery, fields=changes.keys())
        before.update({field: self._current_label(gallery, field) for field in labels})

        updated = await self.repository.update(
            gallery, **changes, updated_by=_actor_id(actor)
        )

        if "slug" in changes:
            await self.labels.move_prefix(
                gallery_label_prefix(old_slug), gallery_label_prefix(updated.slug)
            )
        if labels:
            await self.labels.write(
                language,
                {
                    gallery_label_key(updated.slug, field): value
                    for field, value in labels.items()
                },
            )

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.galleries.updated",
                    gallery=gallery_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def replace_items(
        self,
        gallery_id: uuid.UUID,
        media_ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> Gallery:
        """Make `media_ids`, in order, the gallery's whole set of files.

        Only the files not already in the gallery are checked against the
        caller's reach: the others are kept, whoever uploaded them.
        """
        gallery = await self.repository.get_or_raise(gallery_id)
        current = {item.media_id: item for item in gallery.items}
        before = _media_ids(gallery)
        if [str(media_id) for media_id in media_ids] == before:
            return gallery

        added = await self.picker.pick(
            [media_id for media_id in media_ids if media_id not in current],
            actor=actor,
        )
        by_id = {media.id: media for media in added}

        items = []
        for position, media_id in enumerate(media_ids):
            item = current.get(media_id) or GalleryItem(media=by_id[media_id])
            item.sort_order = position
            items.append(item)

        gallery.items = items
        return await self._save_items(
            gallery,
            actor=actor,
            before=before,
            description=Message(
                "activity.galleries.items_replaced", gallery=gallery_label(gallery)
            ),
        )

    async def add_items(
        self,
        gallery_id: uuid.UUID,
        media_ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> Gallery:
        """Add files at the end; ones already in the gallery stay where they are."""
        gallery = await self.repository.get_or_raise(gallery_id)
        present = {item.media_id for item in gallery.items}
        new_ids = [media_id for media_id in media_ids if media_id not in present]
        if not new_ids:
            return gallery

        if len(gallery.items) + len(new_ids) > MAX_GALLERY_ITEMS:
            raise BadRequestException(
                Message("galleries.too_many", max=MAX_GALLERY_ITEMS)
            )

        before = _media_ids(gallery)
        added = await self.picker.pick(new_ids, actor=actor)
        gallery.items.extend(self._items(added, start=len(gallery.items)))

        return await self._save_items(
            gallery,
            actor=actor,
            before=before,
            description=Message(
                "activity.galleries.items_added",
                gallery=gallery_label(gallery),
                count=len(added),
            ),
        )

    async def remove_item(
        self,
        gallery_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Gallery:
        """Take one file out of the gallery; it stays in the library."""
        gallery = await self.repository.get_or_raise(gallery_id)
        item = next((i for i in gallery.items if i.media_id == media_id), None)
        if item is None:
            raise NotFoundException("gallery_item")

        before = _media_ids(gallery)
        removed = item.media
        gallery.items.remove(item)
        for position, remaining in enumerate(gallery.items):
            remaining.sort_order = position

        return await self._save_items(
            gallery,
            actor=actor,
            before=before,
            description=Message(
                "activity.galleries.item_removed",
                gallery=gallery_label(gallery),
                file=media_label(removed),
            ),
        )

    async def delete(
        self, gallery_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Soft delete a gallery. Its items, labels and files stay for a restore."""
        gallery = await self.repository.get_or_raise(gallery_id)

        before = snapshot(gallery)
        gallery.updated_by = _actor_id(actor)
        await self.repository.soft_delete(gallery)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=gallery,
            description=Message(
                "activity.galleries.deleted", gallery=gallery_label(gallery)
            ),
            old_values=before,
        )
        await self.session.commit()
        logger.info("Deleted gallery %s", gallery.slug)

    async def restore(
        self, gallery_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Gallery:
        """Undo a delete, letting go of files moved to the trash meanwhile.

        While the gallery was deleted nothing kept its files in use, so some
        may have gone to the trash. A live gallery must not show them.
        """
        gallery = await self.repository.get_or_raise(gallery_id, include_deleted=True)

        trashed = [item for item in gallery.items if item.media.deleted_at is not None]
        for item in trashed:
            gallery.items.remove(item)
        for position, item in enumerate(gallery.items):
            item.sort_order = position
        cover = gallery.cover_media
        if cover is not None and cover.deleted_at is not None:
            gallery.cover_media_id = None

        gallery.updated_by = _actor_id(actor)
        restored = await self.repository.restore(gallery)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.galleries.restored", gallery=gallery_label(restored)
            ),
            new_values=snapshot(restored)
            | {"dropped_media_ids": [str(item.media_id) for item in trashed]},
        )
        await self.session.commit()
        return await self.repository.reload(restored)

    # -- Helpers --------------------------------------------------------

    @staticmethod
    def _items(media: list[MediaFile], *, start: int = 0) -> list[GalleryItem]:
        return [
            GalleryItem(media=file, sort_order=start + position)
            for position, file in enumerate(media)
        ]

    async def _save_items(
        self,
        gallery: Gallery,
        *,
        actor: "User | None",
        before: list[str],
        description: Message,
    ) -> Gallery:
        """Flush a changed set of items, record it and commit."""
        updated = await self.repository.update(gallery, updated_by=_actor_id(actor))

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=description,
            old_values={"media_ids": before},
            new_values={"media_ids": _media_ids(updated)},
        )
        await self.session.commit()
        # A removed item leaves the others' files unloaded: see `reload`.
        return await self.repository.reload(updated)

    @staticmethod
    def _current_label(gallery: Gallery, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(
            gallery_label_key(gallery.slug, field), getattr(gallery, field)
        )
