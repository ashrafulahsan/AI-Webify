"""Where a library file is used, by live records.

A file cannot go to the trash while a live record shows it: the record would
point at a file the library no longer lists. Deleted records do not count -
they hold on to their references, and a permanent delete clears those
through the foreign keys (`SET NULL` for a category's, menu item's, list
item's, post's, notification's or announcement's image, a post's video and
social image, a gallery's cover and an image setting, `CASCADE` for a
gallery's items). Settings are never soft-deleted, so an image setting
holding a file always counts.

Every place a record can use a file is listed here, in one module, as the
access registry lists every scoped model: a module that starts storing media
adds its query below. A category's or post's `image` custom fields and a
list item's answers to `image` fields hold a URL rather than an id, so they
are matched by the file's URL.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import null, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.i18n import lookup_or
from app.modules.announcements.constants import announcement_label_key
from app.modules.announcements.models.announcement import Announcement
from app.modules.categories.constants import category_label_key
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_custom_field import CategoryCustomField
from app.modules.galleries.constants import gallery_label_key
from app.modules.galleries.models.gallery import Gallery
from app.modules.galleries.models.gallery_item import GalleryItem
from app.modules.lists.constants import list_item_label_key
from app.modules.lists.models.list_field import ListField
from app.modules.lists.models.list_item import ListItem
from app.modules.lists.models.list_item_value import ListItemValue
from app.modules.media.constants import MediaUsageKind
from app.modules.media.models.media_file import MediaFile
from app.modules.menus.constants import menu_label_key
from app.modules.menus.models.menu import Menu
from app.modules.notifications.constants import notification_label_key
from app.modules.notifications.models.notification import Notification
from app.modules.posts.constants import post_label_key
from app.modules.posts.models.post import Post
from app.modules.posts.models.post_custom_field import PostCustomField
from app.modules.settings.constants import setting_label_key
from app.modules.settings.models.setting import Setting
from app.shared.access.enforcement import unscoped
from app.shared.custom_fields.constants import FieldType


@dataclass(frozen=True, slots=True)
class MediaUse:
    """One live record using a file, and how."""

    kind: MediaUsageKind
    record_id: uuid.UUID
    name: str
    #: None for a menu item, notification or announcement, which have no
    #: slug; a setting's
    #: key for a setting.
    slug: str | None


#: The label key holding a record's name, from its id and slug.
LabelKey = Callable[[uuid.UUID, str | None], str]


def _by_slug(key: Callable[[str], str]) -> LabelKey:
    return lambda _record_id, slug: key(slug or "")


async def find_uses(session: AsyncSession, media: MediaFile) -> list[MediaUse]:
    """Every live record using `media`, categories first, each by name.

    Unscoped: whether a file is in use is a fact about the whole platform,
    not about the records the caller may see.
    """
    queries: list[tuple[MediaUsageKind, Any, LabelKey]] = [
        (
            MediaUsageKind.CATEGORY_IMAGE,
            select(Category.id, Category.name, Category.slug).where(
                Category.image_media_id == media.id, Category.deleted_at.is_(None)
            ),
            _by_slug(category_label_key),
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
            _by_slug(category_label_key),
        ),
        (
            MediaUsageKind.GALLERY_ITEM,
            select(Gallery.id, Gallery.name, Gallery.slug)
            .join(GalleryItem, GalleryItem.gallery_id == Gallery.id)
            .where(GalleryItem.media_id == media.id, Gallery.deleted_at.is_(None)),
            _by_slug(gallery_label_key),
        ),
        (
            MediaUsageKind.GALLERY_COVER,
            select(Gallery.id, Gallery.name, Gallery.slug).where(
                Gallery.cover_media_id == media.id, Gallery.deleted_at.is_(None)
            ),
            _by_slug(gallery_label_key),
        ),
        (
            MediaUsageKind.MENU_IMAGE,
            select(Menu.id, Menu.title, null()).where(
                Menu.image_media_id == media.id, Menu.deleted_at.is_(None)
            ),
            lambda record_id, _slug: menu_label_key(record_id),
        ),
        (
            MediaUsageKind.LIST_ITEM_IMAGE,
            select(ListItem.id, ListItem.title, ListItem.slug).where(
                ListItem.image_media_id == media.id, ListItem.deleted_at.is_(None)
            ),
            _by_slug(list_item_label_key),
        ),
        (
            MediaUsageKind.LIST_ITEM_FIELD,
            select(ListItem.id, ListItem.title, ListItem.slug)
            .join(ListItemValue, ListItemValue.list_item_id == ListItem.id)
            .join(ListField, ListField.id == ListItemValue.list_field_id)
            .where(
                ListField.field_type == FieldType.IMAGE.value,
                ListItemValue.value == media.url,
                ListItem.deleted_at.is_(None),
            )
            .distinct(),
            _by_slug(list_item_label_key),
        ),
        (
            MediaUsageKind.POST_IMAGE,
            select(Post.id, Post.title, Post.slug).where(
                Post.image_media_id == media.id, Post.deleted_at.is_(None)
            ),
            _by_slug(post_label_key),
        ),
        (
            MediaUsageKind.POST_VIDEO,
            select(Post.id, Post.title, Post.slug).where(
                Post.featured_video_media_id == media.id, Post.deleted_at.is_(None)
            ),
            _by_slug(post_label_key),
        ),
        (
            MediaUsageKind.POST_OG_IMAGE,
            select(Post.id, Post.title, Post.slug).where(
                Post.og_image_media_id == media.id, Post.deleted_at.is_(None)
            ),
            _by_slug(post_label_key),
        ),
        (
            MediaUsageKind.POST_FIELD,
            select(Post.id, Post.title, Post.slug)
            .join(PostCustomField, PostCustomField.post_id == Post.id)
            .where(
                PostCustomField.field_type == FieldType.IMAGE.value,
                PostCustomField.value == media.url,
                Post.deleted_at.is_(None),
            )
            .distinct(),
            _by_slug(post_label_key),
        ),
        (
            MediaUsageKind.SETTING_IMAGE,
            select(Setting.id, Setting.label, Setting.key).where(
                Setting.media_file_id == media.id
            ),
            _by_slug(setting_label_key),
        ),
        (
            MediaUsageKind.NOTIFICATION_IMAGE,
            select(Notification.id, Notification.title, null()).where(
                Notification.image_media_id == media.id,
                Notification.deleted_at.is_(None),
            ),
            lambda record_id, _slug: notification_label_key(record_id),
        ),
        (
            MediaUsageKind.ANNOUNCEMENT_IMAGE,
            select(Announcement.id, Announcement.title, null()).where(
                Announcement.image_media_id == media.id,
                Announcement.deleted_at.is_(None),
            ),
            lambda record_id, _slug: announcement_label_key(record_id),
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
                    name=lookup_or(label_key(record_id, slug), name) or name,
                    slug=slug,
                )
                for record_id, name, slug in rows
            ]
            uses.extend(sorted(found, key=lambda use: use.name.casefold()))
    return uses
