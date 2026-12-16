"""Where a library file is used, by live records.

A file cannot go to the trash while a live record shows it: the record would
point at a file the library no longer lists. Deleted records do not count -
they hold on to their references, and a permanent delete clears those
through the foreign keys (`SET NULL` for a category's image and a gallery's
cover, `CASCADE` for a gallery's items).

Every place a record can use a file is listed here, in one module, as the
access registry lists every scoped model: a module that starts storing media
adds its query below. A category's `image` custom fields hold a URL rather
than an id, so they are matched by the file's URL.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import lookup_or
from app.modules.categories.constants import category_label_key
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_custom_field import CategoryCustomField
from app.modules.galleries.constants import gallery_label_key
from app.modules.galleries.models.gallery import Gallery
from app.modules.galleries.models.gallery_item import GalleryItem
from app.modules.media.constants import MediaUsageKind
from app.modules.media.models.media_file import MediaFile
from app.shared.access.enforcement import unscoped
from app.shared.custom_fields.constants import FieldType


@dataclass(frozen=True, slots=True)
class MediaUse:
    """One live record using a file, and how."""

    kind: MediaUsageKind
    record_id: uuid.UUID
    name: str
    slug: str


async def find_uses(session: AsyncSession, media: MediaFile) -> list[MediaUse]:
    """Every live record using `media`, categories first, each by name.

    Unscoped: whether a file is in use is a fact about the whole platform,
    not about the records the caller may see.
    """
    queries = [
        (
            MediaUsageKind.CATEGORY_IMAGE,
            select(Category.id, Category.name, Category.slug).where(
                Category.image_media_id == media.id, Category.deleted_at.is_(None)
            ),
            category_label_key,
        ),
        (
            MediaUsageKind.CATEGORY_FIELD,
            select(Category.id, Category.name, Category.slug)
            .join(CategoryCustomField, CategoryCustomField.category_id == Category.id)
            .where(
                CategoryCustomField.field_type == FieldType.IMAGE.value,
                CategoryCustomField.value == media.url,
                Category.deleted_at.is_(None),
            )
            .distinct(),
            category_label_key,
        ),
        (
            MediaUsageKind.GALLERY_ITEM,
            select(Gallery.id, Gallery.name, Gallery.slug)
            .join(GalleryItem, GalleryItem.gallery_id == Gallery.id)
            .where(GalleryItem.media_id == media.id, Gallery.deleted_at.is_(None)),
            gallery_label_key,
        ),
        (
            MediaUsageKind.GALLERY_COVER,
            select(Gallery.id, Gallery.name, Gallery.slug).where(
                Gallery.cover_media_id == media.id, Gallery.deleted_at.is_(None)
            ),
            gallery_label_key,
        ),
    ]

    uses: list[MediaUse] = []
    with unscoped():
        for kind, statement, label_key in queries:
            rows = (await session.execute(statement)).all()
            found = [
                MediaUse(
                    kind=kind,
                    record_id=record_id,
                    name=lookup_or(label_key(slug), name) or name,
                    slug=slug,
                )
                for record_id, name, slug in rows
            ]
            uses.extend(sorted(found, key=lambda use: use.name.casefold()))
    return uses
