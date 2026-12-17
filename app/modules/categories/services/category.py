"""Business logic for categories.

Most of what is here defends the shape of the tree. A parent pointer is easy
to store and easy to corrupt: nothing in the column stops a category being
made its own grandparent, or being filed under a branch of another taxonomy.
Those checks live here, because they are rules of the domain rather than of
the table.

A category's name and description live in the `translations` table under
`labels.category.<slug>.*`, as a type's do; see `category_type.py`. Its
image is a file of the media library, chosen there or uploaded into it from
here; the library, not the category, decides when the file goes.

A category of the Menu Category type is a navigation, and menu items are
filed under it (`app.modules.menus`); a category of the List Category type is
a list, with fields and items of its own (`app.modules.lists`); posts are
filed under categories of the Post Category type (`app.modules.posts`).
While live items, fields or posts are filed under it, it is neither deleted
nor moved to another type: they would hang from nothing.
"""

import logging
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DEFAULT_LANGUAGE, SortOrder
from app.core.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.core.i18n import Message, get_current_language, lookup_or
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.categories.constants import (
    CATEGORY_SEARCH_FIELDS,
    CATEGORY_SLUG_MAX_LENGTH,
    LABEL_FIELDS,
    MAX_CATEGORY_DEPTH,
    CategoryStatus,
    category_label_key,
    category_label_prefix,
)
from app.modules.categories.labels import (
    category_label,
    category_name,
    category_type_label,
    category_type_name,
)
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_custom_field import CategoryCustomField
from app.modules.categories.models.category_type import CategoryType
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.categories.repositories.category_type import CategoryTypeRepository
from app.modules.categories.schemas.category import (
    CategoryCreate,
    CategoryNode,
    CategoryUpdate,
)
from app.modules.lists.repositories.list_field import ListFieldRepository
from app.modules.lists.repositories.list_item import ListItemRepository
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.menus.repositories.menu import MenuRepository
from app.modules.posts.repositories.post import PostRepository
from app.modules.support.repositories.ticket import SupportTicketRepository
from app.modules.translations.services.labels import LabelWriter
from app.shared.custom_fields import (
    CustomFieldInput,
    describe,
    resolve_custom_fields,
)
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    jsonable,
    snapshot,
)
from app.shared.utils.slug import generate_unique_slug, requested_slug, slugify

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _resolve_fields(
    existing: Iterable[CategoryCustomField], inputs: Iterable[CustomFieldInput]
) -> list[CategoryCustomField]:
    """The rows a category holds after being saved with `inputs`."""
    return resolve_custom_fields(
        list(existing), list(inputs), factory=CategoryCustomField
    )


#: What a category's picture may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


class CategoryService:
    """Coordinates category reads, writes and the tree they form.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = CategoryRepository(session)
        self.types = CategoryTypeRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.CATEGORIES)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)
        self.menus = MenuRepository(session)
        self.list_items = ListItemRepository(session)
        self.list_fields = ListFieldRepository(session)
        self.posts = PostRepository(session)
        self.support_tickets = SupportTicketRepository(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, category_id: uuid.UUID) -> Category:
        return await self.repository.get_or_raise(category_id)

    async def get_by_slug(self, slug: str) -> Category:
        found = await self.repository.get_by_slug(slug)
        if found is None:
            raise NotFoundException("category")
        return found

    async def list_categories(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        type_id: uuid.UUID | None = None,
        type_ids: list[uuid.UUID] | None = None,
        parent_id: uuid.UUID | None = None,
        roots_only: bool = False,
        status: CategoryStatus | None = None,
        is_featured: bool | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[Category], int]:
        filters = []

        if type_id is not None:
            filters.append(Filter.eq("category_type_id", type_id))
        if type_ids is not None:
            filters.append(Filter.in_("category_type_id", type_ids))
        if status is not None:
            filters.append(Filter.eq("status", status.value))
        if is_featured is not None:
            filters.append(Filter.eq("is_featured", is_featured))

        if parent_id is not None:
            filters.append(Filter.eq("parent_category_id", parent_id))
        elif roots_only:
            filters.append(Filter.is_null("parent_category_id"))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=CATEGORY_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def list_by_type_slug(
        self, pagination: SupportsPagination, type_slug: str, **filters: Any
    ) -> tuple[list[Category], int]:
        """`list_categories` for a caller that only knows the type's slug."""
        category_type = await self.types.get_by_slug(type_slug)
        if category_type is None:
            raise NotFoundException("category_type")
        return await self.list_categories(
            pagination, type_id=category_type.id, **filters
        )

    async def list_public(
        self,
        pagination: SupportsPagination,
        *,
        type_slug: str | None = None,
        parent_slug: str | None = None,
        roots_only: bool = False,
        search: str | None = None,
        is_featured: bool | None = None,
    ) -> tuple[list[Category], int]:
        """Active categories of active types, for an anonymous visitor.

        A type and a parent are named by slug: a public caller has no reason
        to know internal ids. An inactive or deleted one reads as missing.
        `status` is never a choice here.
        """
        type_id = None
        if type_slug is not None:
            type_id = (await self._public_type(type_slug)).id

        parent_id = None
        if parent_slug is not None:
            parent_id = (await self.get_public_by_slug(parent_slug)).id

        return await self.list_categories(
            pagination,
            search=search,
            type_id=type_id,
            type_ids=await self.types.active_ids(),
            parent_id=parent_id,
            roots_only=roots_only,
            status=CategoryStatus.ACTIVE,
            is_featured=is_featured,
            sort_by="sort_order",
            sort_order=SortOrder.ASC,
        )

    async def get_public_by_slug(self, slug: str) -> Category:
        """An active category of an active type; anything else reads as missing."""
        found = await self.repository.get_by_slug(slug)
        if found is None or not found.is_active or not found.category_type.is_active:
            raise NotFoundException("category")
        return found

    async def children_of(self, category_id: uuid.UUID) -> list[Category]:
        category = await self.repository.get_or_raise(category_id)
        return await self.repository.children_of(category.id)

    async def children_of_slug(self, slug: str) -> list[Category]:
        """`children_of`, for a caller that only has the parent's slug."""
        category = await self.get_by_slug(slug)
        return await self.repository.children_of(category.id)

    async def ancestors_of(self, category_id: uuid.UUID) -> list[Category]:
        """The trail from the nearest parent up to the root, for breadcrumbs."""
        category = await self.repository.get_or_raise(category_id)
        return await self.repository.ancestors_of(category)

    async def tree(
        self, type_id: uuid.UUID, *, active_only: bool = False
    ) -> list[CategoryNode]:
        """A taxonomy's whole tree, from one query.

        Linked in memory rather than with a recursive query: the rows are
        few, and one flat SELECT plus a pass to link them beats a round trip
        per level.
        """
        await self.types.get_or_raise(type_id)
        rows = await self.repository.list_for_type(type_id, active_only=active_only)
        return build_tree(rows)

    # -- Writes ---------------------------------------------------------

    async def create(
        self, payload: CategoryCreate, *, actor: "User | None" = None
    ) -> Category:
        category_type = await self._require_type(payload.category_type_id)

        if payload.parent_category_id is not None:
            parent = await self._require_parent(
                payload.parent_category_id, category_type.id
            )
            await self._guard_depth(parent)

        if payload.image_media_id is not None:
            await self.picker.pick_one(
                payload.image_media_id, actor=actor, accept=IMAGE_TYPES
            )

        # A name may repeat, even among siblings. The slug keeps two
        # categories apart: the second "Design" becomes `design-1`.
        slug = (
            await requested_slug(
                payload.slug,
                self.repository.slug_exists,
                resource="category",
                max_length=CATEGORY_SLUG_MAX_LENGTH,
            )
            if payload.slug
            else await generate_unique_slug(
                payload.name,
                self.repository.slug_exists,
                max_length=CATEGORY_SLUG_MAX_LENGTH,
                start=1,
            )
        )

        sort_order = payload.sort_order
        if sort_order is None:
            sort_order = await self.repository.next_sort_order(
                category_type.id, payload.parent_category_id
            )
        custom_fields = _resolve_fields([], payload.custom_fields or [])

        created = await self.repository.create(
            name=payload.name,
            slug=slug,
            description=payload.description,
            image_media_id=payload.image_media_id,
            category_type_id=category_type.id,
            parent_category_id=payload.parent_category_id,
            sort_order=sort_order,
            status=payload.status.value,
            is_featured=payload.is_featured,
            # Passed as related rows rather than inserted afterwards, so the
            # collection is already loaded when the response is rendered.
            custom_fields=custom_fields,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        await self.labels.write(
            get_current_language(),
            {
                category_label_key(slug, "name"): payload.name,
                category_label_key(slug, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.categories.created",
                category=category_label(created),
                type=category_type_label(category_type),
            ),
            new_values=snapshot(created)
            | ({"custom_fields": describe(custom_fields)} if custom_fields else {}),
        )
        await self.session.commit()
        self.labels.publish()

        # `selectin` loads a relationship when the row is queried, and this
        # one was inserted: the refresh loads `category_type` inside an await,
        # where it is safe, instead of at rendering time.
        await self.session.refresh(created)

        logger.info("Created category %s", created.slug)
        return created

    async def update(
        self,
        category_id: uuid.UUID,
        payload: CategoryUpdate,
        *,
        actor: "User | None" = None,
    ) -> Category:
        category = await self.repository.get_or_raise(category_id)
        changes = payload.model_dump(exclude_unset=True, exclude={"custom_fields"})
        fields_sent = payload.custom_fields is not None

        # None of these can be emptied; an explicit null leaves them alone.
        for field in (
            "name",
            "category_type_id",
            "sort_order",
            "status",
            "is_featured",
            "slug",
        ):
            if field in changes and changes[field] is None:
                changes.pop(field)

        if not changes and not fields_sent:
            return category

        language = get_current_language()
        labels = {field: changes[field] for field in LABEL_FIELDS if field in changes}

        await self._check_placement(category, changes)

        image_id = changes.get("image_media_id")
        if image_id is not None and image_id != category.image_media_id:
            await self.picker.pick_one(image_id, actor=actor, accept=IMAGE_TYPES)

        if "status" in changes:
            changes["status"] = changes["status"].value

        old_slug = category.slug
        if "slug" in changes:
            if slugify(changes["slug"]) == old_slug:
                changes.pop("slug")  # its own slug sent back unchanged
            else:
                changes["slug"] = await requested_slug(
                    changes["slug"],
                    self.repository.slug_exists,
                    current=old_slug,
                    resource="category",
                    max_length=CATEGORY_SLUG_MAX_LENGTH,
                )

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in LABEL_FIELDS:
                changes.pop(field, None)

        fields_before = describe(category.custom_fields)
        if fields_sent:
            # Assigned before the flush below, which writes the inserts,
            # updates and - through delete-orphan - removals in one go.
            category.custom_fields = _resolve_fields(
                category.custom_fields, payload.custom_fields or []
            )

        before = snapshot(category, fields=changes.keys())
        before.update({field: self._current_label(category, field) for field in labels})

        updated = await self.repository.update(
            category, **changes, updated_by=_actor_id(actor)
        )

        if "slug" in changes:
            await self.labels.move_prefix(
                category_label_prefix(old_slug), category_label_prefix(updated.slug)
            )
        if labels:
            await self.labels.write(
                language,
                {
                    category_label_key(updated.slug, field): value
                    for field, value in labels.items()
                },
            )

        after = snapshot(updated, fields=changes.keys())
        after.update(labels)
        old_values, new_values = diff(before, after)

        # Recorded whenever the set was sent: a changed value under the same
        # keys is still an edit. Keys only - values stay out of the log.
        if fields_sent:
            old_values["custom_fields"] = fields_before
            new_values["custom_fields"] = describe(updated.custom_fields)

        if old_values or new_values:
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.categories.updated",
                    category=category_label(updated),
                    fields=sorted(new_values),
                ),
                old_values=old_values,
                new_values=new_values,
            )

        await self.session.commit()
        self.labels.publish()
        return updated

    async def reorder(
        self,
        category_id: uuid.UUID,
        ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> list[Category]:
        """Put a category's siblings, itself included, in the order of `ids`.

        Returns the siblings in their new order.
        """
        category = await self.repository.get_or_raise(category_id)
        siblings = await self.repository.siblings_of(category)
        by_id = {sibling.id: sibling for sibling in siblings}

        if len(ids) != len(by_id) or set(ids) != set(by_id):
            raise BadRequestException(Message("categories.reorder_mismatch"))

        previous = [sibling.id for sibling in siblings]
        ordered = [by_id[sibling_id] for sibling_id in ids]
        changed = [
            sibling
            for position, sibling in enumerate(ordered)
            if sibling.sort_order != position
        ]
        if not changed:
            return ordered

        for position, sibling in enumerate(ordered):
            if sibling.sort_order != position:
                sibling.sort_order = position
                sibling.updated_by = _actor_id(actor)
        await self.session.flush()

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=category,
            description=Message(
                "activity.categories.reordered", category=category_label(category)
            ),
            old_values={"sibling_order": [str(item) for item in previous]},
            new_values={"sibling_order": [str(item) for item in ids]},
        )
        await self.session.commit()

        # The flush expired each changed row's `updated_at`.
        for sibling in changed:
            await self.session.refresh(sibling)
        return ordered

    async def move(
        self,
        category_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        *,
        actor: "User | None" = None,
    ) -> Category:
        """Re-parent a category, or bring it to the top level with `None`."""
        category = await self.repository.get_or_raise(category_id)
        if parent_id == category.parent_category_id:
            return category

        await self._guard_parent(category, parent_id, category.category_type_id)
        sort_order = await self.repository.next_sort_order(
            category.category_type_id, parent_id
        )

        previous = category.parent_category_id
        updated = await self.repository.update(
            category,
            parent_category_id=parent_id,
            sort_order=sort_order,
            updated_by=_actor_id(actor),
        )

        if parent_id is None:
            description = Message(
                "activity.categories.moved_to_top", category=category_label(updated)
            )
        else:
            parent = await self.repository.get_or_raise(parent_id)
            description = Message(
                "activity.categories.moved",
                category=category_label(updated),
                parent=category_label(parent),
            )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=description,
            old_values={"parent_category_id": jsonable(previous)},
            new_values={"parent_category_id": jsonable(parent_id)},
        )
        await self.session.commit()

        logger.info("Moved category %s under %s", updated.slug, parent_id)
        return updated

    async def custom_fields(self, category_id: uuid.UUID) -> list[CategoryCustomField]:
        """A category's custom fields, in form order."""
        category = await self.repository.get_or_raise(category_id)
        return list(category.custom_fields)

    async def replace_custom_fields(
        self,
        category_id: uuid.UUID,
        inputs: list[CustomFieldInput],
        *,
        actor: "User | None" = None,
    ) -> list[CategoryCustomField]:
        """Save a category's whole set of custom fields, and nothing else."""
        category = await self.repository.get_or_raise(category_id)

        fields_before = describe(category.custom_fields)
        category.custom_fields = _resolve_fields(category.custom_fields, inputs)
        updated = await self.repository.update(category, updated_by=_actor_id(actor))

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.categories.fields_updated", category=category_label(updated)
            ),
            old_values={"custom_fields": fields_before},
            new_values={"custom_fields": describe(updated.custom_fields)},
        )
        await self.session.commit()
        return list(updated.custom_fields)

    async def set_image(
        self,
        category_id: uuid.UUID,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> Category:
        """Upload a picture into the media library and make it the category's.

        The file and the category are saved together: if either fails,
        neither changes, and the stored file is removed again. The picture it
        replaces stays in the library.
        """
        category = await self.repository.get_or_raise(category_id)
        previous = category.image_media_id
        media = MediaService(self.session, storage)

        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            updated = await self.repository.update(
                category, image_media_id=image.id, updated_by=_actor_id(actor)
            )
            await self.activity.record(
                ActivityAction.UPDATE,
                entity=updated,
                description=Message(
                    "activity.categories.image_set", category=category_label(updated)
                ),
                old_values={"image_media_id": _str(previous)},
                new_values={"image_media_id": _str(image.id)},
            )
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return updated

    async def choose_image(
        self,
        category_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Category:
        """Make an image already in the library the category's picture.

        The picture it replaces stays in the library. Choosing the one it
        already has changes nothing.
        """
        category = await self.repository.get_or_raise(category_id)
        if category.image_media_id == media_id:
            return category

        image = await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
        previous = category.image_media_id
        updated = await self.repository.update(
            category, image_media_id=image.id, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.categories.image_set", category=category_label(updated)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": _str(image.id)},
        )
        await self.session.commit()
        return updated

    async def clear_image(
        self,
        category_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Category:
        """Take a category's picture away; the file stays in the library."""
        category = await self.repository.get_or_raise(category_id)
        if category.image_media_id is None:
            return category

        previous = category.image_media_id
        updated = await self.repository.update(
            category, image_media_id=None, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.categories.image_removed", category=category_label(updated)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": None},
        )
        await self.session.commit()
        return updated

    async def delete(
        self, category_id: uuid.UUID, *, actor: "User | None" = None
    ) -> None:
        """Soft delete a category, refusing while anything is filed under it.

        That is its children, menu items, a list's items and fields, posts
        and support tickets.

        Cascading would remove a whole branch with one click; refusing makes
        the administrator look at what they would lose. Its labels and its
        picture stay, so a restored category reads and looks as it did.
        """
        category = await self.repository.get_or_raise(category_id)

        children = await self.repository.count_children(category.id)
        if children:
            raise ConflictException(
                Message(
                    "categories.has_children",
                    category=category_name(category),
                    count=children,
                )
            )

        menu_items = await self.menus.count_in_category(category.id)
        if menu_items:
            raise ConflictException(
                Message(
                    "categories.has_menu_items",
                    category=category_name(category),
                    count=menu_items,
                )
            )

        list_items = await self.list_items.count_in_category(category.id)
        if list_items:
            raise ConflictException(
                Message(
                    "categories.has_list_items",
                    category=category_name(category),
                    count=list_items,
                )
            )

        list_fields = await self.list_fields.count_in_category(category.id)
        if list_fields:
            raise ConflictException(
                Message(
                    "categories.has_list_fields",
                    category=category_name(category),
                    count=list_fields,
                )
            )

        posts = await self.posts.count_in_category(category.id)
        if posts:
            raise ConflictException(
                Message(
                    "categories.has_posts",
                    category=category_name(category),
                    count=posts,
                )
            )

        tickets = await self.support_tickets.count_in_category(category.id)
        if tickets:
            raise ConflictException(
                Message(
                    "categories.has_support_tickets",
                    category=category_name(category),
                    count=tickets,
                )
            )

        before = snapshot(category)
        category.updated_by = _actor_id(actor)
        await self.repository.soft_delete(category)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=category,
            description=Message(
                "activity.categories.deleted", category=category_label(category)
            ),
            old_values=before,
        )
        await self.session.commit()

        logger.info("Deleted category %s", category.slug)

    async def restore(
        self, category_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Category:
        """Undo a delete, once the type and parent it belongs under are back."""
        category = await self.repository.get_or_raise(category_id, include_deleted=True)

        category_type = await self.types.get(
            category.category_type_id, include_deleted=True
        )
        if category_type is not None and category_type.deleted_at is not None:
            raise ConflictException(
                Message(
                    "categories.restore_type_first",
                    type=category_type_name(category_type),
                )
            )
        if category.parent_category_id is not None:
            parent = await self.repository.get(
                category.parent_category_id, include_deleted=True
            )
            if parent is not None and parent.deleted_at is not None:
                raise ConflictException(
                    Message(
                        "categories.restore_parent_first", parent=category_name(parent)
                    )
                )

        # While the category was deleted nothing kept its picture in use, so
        # the file may have gone to the trash; a live category must not show it.
        image = category.image_media
        if image is not None and image.deleted_at is not None:
            category.image_media_id = None

        category.updated_by = _actor_id(actor)
        restored = await self.repository.restore(category)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message(
                "activity.categories.restored", category=category_label(restored)
            ),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    # -- Invariants -----------------------------------------------------

    async def _check_placement(
        self, category: Category, changes: dict[str, Any]
    ) -> None:
        """Check a new type or parent, and place a moved category last.

        A category changes type only with its whole position: its parent (if
        it keeps one) must be of the new type, and it must have no children,
        which would be left behind in the old one.
        """
        type_changed = (
            "category_type_id" in changes
            and changes["category_type_id"] != category.category_type_id
        )
        parent_changed = (
            "parent_category_id" in changes
            and changes["parent_category_id"] != category.parent_category_id
        )
        if not type_changed and not parent_changed:
            return

        type_id = changes.get("category_type_id", category.category_type_id)
        parent_id = changes.get("parent_category_id", category.parent_category_id)

        if type_changed:
            await self._require_type(type_id)
            if await self.repository.count_children(category.id):
                raise BadRequestException(Message("categories.type_move_children"))
            if await self.menus.count_in_category(category.id):
                raise BadRequestException(Message("categories.type_move_menu_items"))
            if await self.list_items.count_in_category(
                category.id
            ) or await self.list_fields.count_in_category(category.id):
                raise BadRequestException(Message("categories.type_move_list_entries"))
            if await self.posts.count_in_category(category.id):
                raise BadRequestException(Message("categories.type_move_posts"))
            if await self.support_tickets.count_in_category(category.id):
                raise BadRequestException(
                    Message("categories.type_move_support_tickets")
                )

        await self._guard_parent(category, parent_id, type_id)

        if "sort_order" not in changes:
            changes["sort_order"] = await self.repository.next_sort_order(
                type_id, parent_id
            )

    async def _require_type(self, type_id: uuid.UUID) -> CategoryType:
        category_type = await self.types.get(type_id)
        if category_type is None:
            raise BadRequestException(
                Message("categories.unknown_type", id=str(type_id))
            )
        return category_type

    async def _require_parent(
        self, parent_id: uuid.UUID, type_id: uuid.UUID
    ) -> Category:
        parent = await self.repository.get(parent_id)
        if parent is None:
            raise BadRequestException(
                Message("categories.unknown_parent", id=str(parent_id))
            )
        if parent.category_type_id != type_id:
            # Otherwise a taxonomy grows a branch out of an unrelated one,
            # and a tree read returns categories that do not belong to it.
            raise BadRequestException(Message("categories.parent_other_type"))
        return parent

    async def _guard_parent(
        self,
        category: Category,
        parent_id: uuid.UUID | None,
        type_id: uuid.UUID,
    ) -> None:
        """Everything that makes a proposed parent unacceptable."""
        if parent_id is None:
            return

        if parent_id == category.id:
            raise BadRequestException(Message("categories.own_parent"))

        parent = await self._require_parent(parent_id, type_id)

        # Under one of its own descendants, the branch would be cut out of
        # the tree, pointing round in a ring that nothing reaches.
        levels = await self.repository.descendant_levels(category.id)
        if any(parent_id in level for level in levels):
            raise BadRequestException(
                Message(
                    "categories.parent_is_descendant",
                    parent=category_name(parent),
                    category=category_name(category),
                )
            )

        await self._guard_depth(parent, below=len(levels))

    async def _guard_depth(self, parent: Category, *, below: int = 0) -> None:
        """Refuse a placement that would nest deeper than `MAX_CATEGORY_DEPTH`.

        `below` is how many levels of descendants come along with a moved
        category: they sink with it.
        """
        depth = len(await self.repository.ancestors_of(parent)) + 2 + below
        if depth > MAX_CATEGORY_DEPTH:
            raise BadRequestException(
                Message("categories.too_deep", max=MAX_CATEGORY_DEPTH, depth=depth)
            )

    async def _public_type(self, slug: str) -> CategoryType:
        found = await self.types.get_by_slug(slug)
        if found is None or not found.is_active:
            raise NotFoundException("category_type")
        return found

    @staticmethod
    def _current_label(category: Category, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(
            category_label_key(category.slug, field), getattr(category, field)
        )


def build_tree(rows: list[Category]) -> list[CategoryNode]:
    """Link a taxonomy's rows into nested nodes, keeping the rows' order.

    A category whose parent is not among the rows - inactive and filtered
    out, say - becomes a root rather than vanishing: nothing disappears from
    a menu without being deleted.
    """
    nodes = {
        row.id: CategoryNode(
            id=row.id,
            name=row.name,
            slug=row.slug,
            description=row.description,
            image=row.image,
            status=row.status,
            is_featured=row.is_featured,
            parent_category_id=row.parent_category_id,
            sort_order=row.sort_order,
        )
        for row in rows
    }

    roots: list[CategoryNode] = []
    for row in rows:
        node = nodes[row.id]
        parent = nodes.get(row.parent_category_id) if row.parent_category_id else None
        if parent is None:
            roots.append(node)
        else:
            parent.children.append(node)
    return roots
