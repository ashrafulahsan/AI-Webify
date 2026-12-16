"""Business logic for menu items.

Two things here are worth reading before the rest.

The first is `_resolve_menu_category`: which navigation an item belongs to is
a row in `categories`, and a foreign key can only say "some category", never
"a category of the Menu Category taxonomy". That restriction is the module's
central rule, so it is checked on every write rather than trusted from the
client.

The second is the shape of the tree. A parent pointer is easy to store and
easy to corrupt: nothing in the column stops an item becoming its own
grandparent, or hanging under an item of another navigation. Those checks
live here, as they do for categories.

An item's title and description live in the `translations` table under
`labels.menu.<id hex>.*`. Its picture is a file of the media library, chosen
there or uploaded into it from here; the library decides when a file goes.
"""

import logging
import uuid
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TypeVar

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
from app.modules.categories.labels import (
    category_label,
    category_name,
    category_type_name,
)
from app.modules.categories.models.category import Category
from app.modules.categories.models.category_type import CategoryType
from app.modules.categories.repositories.category import CategoryRepository
from app.modules.categories.repositories.category_type import CategoryTypeRepository
from app.modules.media.constants import MediaType
from app.modules.media.services.media import MediaService
from app.modules.media.services.picker import MediaPicker
from app.modules.media.storage.base import StorageBackend
from app.modules.menus.constants import (
    LABEL_FIELDS,
    MAX_MENU_DEPTH,
    MENU_CATEGORY_TYPE_ID,
    MENU_CATEGORY_TYPE_SLUG,
    MENU_SEARCH_FIELDS,
    MenuStatus,
    menu_label_key,
)
from app.modules.menus.labels import menu_label, menu_title
from app.modules.menus.models.menu import Menu
from app.modules.menus.repositories.menu import MenuRepository
from app.modules.menus.schemas.menu import (
    MenuCreate,
    MenuNode,
    MenuPublicNode,
    MenuUpdate,
)
from app.modules.translations.services.labels import LabelWriter
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import (
    ActivityLogService,
    diff,
    jsonable,
    snapshot,
)

if TYPE_CHECKING:
    from app.modules.users.models.user import User

logger = logging.getLogger(__name__)

#: What a menu item's picture may be.
IMAGE_TYPES = frozenset({MediaType.IMAGE})

NodeT = TypeVar("NodeT", bound=MenuPublicNode)


def _actor_id(actor: "User | None") -> uuid.UUID | None:
    return actor.id if actor is not None else None


def _str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


class MenuService:
    """Coordinates menu reads, writes and the tree they form.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = MenuRepository(session)
        self.categories = CategoryRepository(session)
        self.types = CategoryTypeRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.MENUS)
        self.labels = LabelWriter(session)
        self.picker = MediaPicker(session)

    # -- Reads ----------------------------------------------------------

    async def get(self, menu_id: uuid.UUID) -> Menu:
        return await self.repository.get_or_raise(menu_id)

    async def list_menus(
        self,
        pagination: SupportsPagination,
        *,
        search: str | None = None,
        menu_category_id: uuid.UUID | None = None,
        parent_id: uuid.UUID | None = None,
        roots_only: bool = False,
        status: MenuStatus | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[Menu], int]:
        if sort_by is None:
            # A navigation reads in the order it was arranged, and
            # `sort_order` counts upwards: the shared default of descending
            # would hand every menu back to front. Naming a column puts the
            # caller in charge of the direction as well.
            sort_order = SortOrder.ASC

        filters = []
        if menu_category_id is not None:
            filters.append(Filter.eq("menu_category_id", menu_category_id))
        if status is not None:
            filters.append(Filter.eq("status", status.value))

        if parent_id is not None:
            filters.append(Filter.eq("parent_id", parent_id))
        elif roots_only:
            filters.append(Filter.is_null("parent_id"))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=MENU_SEARCH_FIELDS,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def children_of(self, menu_id: uuid.UUID) -> list[Menu]:
        menu = await self.repository.get_or_raise(menu_id)
        return await self.repository.children_of(menu.id)

    async def ancestors_of(self, menu_id: uuid.UUID) -> list[Menu]:
        """The trail from the nearest parent up to the top, for breadcrumbs."""
        menu = await self.repository.get_or_raise(menu_id)
        return await self.repository.ancestors_of(menu)

    async def tree(self, menu_category_id: uuid.UUID) -> list[MenuNode]:
        """One navigation's whole tree, inactive items included, from one query.

        An inactive navigation is still shown: an administrator getting a
        retired menu ready again needs to see what it holds.
        """
        category = await self._resolve_menu_category(menu_category_id, active=False)
        rows = await self.repository.list_for_category(category.id)
        return build_tree(rows, MenuNode)

    async def public_tree(self, category_slug: str) -> list[MenuPublicNode]:
        """What the website shows of one navigation, named by its slug.

        Only an active menu category of an active taxonomy has a tree here;
        anything else reads as missing. Inactive items drop out with every
        item under them.
        """
        category = await self.categories.get_by_slug(category_slug)
        if (
            category is None
            or not category.is_active
            or not category.category_type.is_active
            or not await self._is_menu_category(category)
        ):
            raise NotFoundException("menu_category")

        rows = await self.repository.list_for_category(category.id)
        return build_tree(visible_rows(rows), MenuPublicNode)

    async def menu_categories(self, *, active_only: bool = False) -> list[Category]:
        """The navigations items can be filed under, in their tree order.

        Here as well as under `/categories`, because arranging a menu needs
        the list and `menu.view` should be enough to get it.
        """
        taxonomy = await self._taxonomy()
        return await self.categories.list_for_type(taxonomy.id, active_only=active_only)

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: MenuCreate, *, actor: "User | None" = None) -> Menu:
        category = await self._resolve_menu_category(payload.menu_category_id)

        if payload.parent_id is not None:
            parent = await self._require_parent(payload.parent_id, category.id)
            await self._guard_depth(parent)

        if payload.image_media_id is not None:
            await self.picker.pick_one(
                payload.image_media_id, actor=actor, accept=IMAGE_TYPES
            )

        sort_order = payload.sort_order
        if sort_order is None:
            sort_order = await self.repository.next_sort_order(
                category.id, payload.parent_id
            )

        created = await self.repository.create(
            title=payload.title,
            description=payload.description,
            icon=payload.icon,
            link=payload.link,
            image_media_id=payload.image_media_id,
            menu_category_id=category.id,
            parent_id=payload.parent_id,
            sort_order=sort_order,
            status=payload.status.value,
            created_by=_actor_id(actor),
            updated_by=_actor_id(actor),
        )
        # Keyed by id, which the flush in `create` has just assigned.
        await self.labels.write(
            get_current_language(),
            {
                menu_label_key(created.id, "title"): payload.title,
                menu_label_key(created.id, "description"): payload.description,
            },
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=created,
            description=Message(
                "activity.menus.created",
                menu=menu_label(created),
                category=category_label(category),
            ),
            new_values=snapshot(created),
        )
        await self.session.commit()
        self.labels.publish()

        # Loads `menu_category` and `image_media` inside an await rather than
        # at rendering time: `selectin` loads on a query, and this row was
        # inserted.
        await self.session.refresh(created)

        logger.info("Created menu item %s in %s", created.id, category.slug)
        return created

    async def update(
        self,
        menu_id: uuid.UUID,
        payload: MenuUpdate,
        *,
        actor: "User | None" = None,
    ) -> Menu:
        menu = await self.repository.get_or_raise(menu_id)
        changes = payload.model_dump(exclude_unset=True)

        # None of these can be emptied; an explicit null leaves them alone.
        for field in ("title", "menu_category_id", "sort_order", "status"):
            if field in changes and changes[field] is None:
                changes.pop(field)
        if not changes:
            return menu

        language = get_current_language()
        labels = {field: changes[field] for field in LABEL_FIELDS if field in changes}

        await self._check_placement(menu, changes)

        image_id = changes.get("image_media_id")
        if image_id is not None and image_id != menu.image_media_id:
            await self.picker.pick_one(image_id, actor=actor, accept=IMAGE_TYPES)

        if "status" in changes:
            changes["status"] = changes["status"].value

        # The row's columns hold the default language; another language's
        # wording goes to the translations table only.
        if language is not DEFAULT_LANGUAGE:
            for field in LABEL_FIELDS:
                changes.pop(field, None)

        before = snapshot(menu, fields=changes.keys())
        before.update({field: self._current_label(menu, field) for field in labels})

        updated = await self.repository.update(
            menu, **changes, updated_by=_actor_id(actor)
        )
        if labels:
            await self.labels.write(
                language,
                {
                    menu_label_key(updated.id, field): value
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
                    "activity.menus.updated",
                    menu=menu_label(updated),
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
        menu_id: uuid.UUID,
        ids: list[uuid.UUID],
        *,
        actor: "User | None" = None,
    ) -> list[Menu]:
        """Put an item's siblings, itself included, in the order of `ids`.

        Returns the siblings in their new order.
        """
        menu = await self.repository.get_or_raise(menu_id)
        siblings = await self.repository.siblings_of(menu)
        by_id = {sibling.id: sibling for sibling in siblings}

        if len(ids) != len(by_id) or set(ids) != set(by_id):
            raise BadRequestException(Message("menus.reorder_mismatch"))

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
            entity=menu,
            description=Message("activity.menus.reordered", menu=menu_label(menu)),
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
        menu_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        *,
        actor: "User | None" = None,
    ) -> Menu:
        """Re-parent an item with its branch, or bring it to the top with `None`.

        It goes last among its new siblings.
        """
        menu = await self.repository.get_or_raise(menu_id)
        if parent_id == menu.parent_id:
            return menu

        await self._guard_parent(menu, parent_id, menu.menu_category_id)
        sort_order = await self.repository.next_sort_order(
            menu.menu_category_id, parent_id
        )

        previous = menu.parent_id
        updated = await self.repository.update(
            menu,
            parent_id=parent_id,
            sort_order=sort_order,
            updated_by=_actor_id(actor),
        )

        if parent_id is None:
            description = Message(
                "activity.menus.moved_to_top", menu=menu_label(updated)
            )
        else:
            parent = await self.repository.get_or_raise(parent_id)
            description = Message(
                "activity.menus.moved",
                menu=menu_label(updated),
                parent=menu_label(parent),
            )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=description,
            old_values={"parent_id": jsonable(previous)},
            new_values={"parent_id": jsonable(parent_id)},
        )
        await self.session.commit()

        logger.info("Moved menu item %s under %s", updated.id, parent_id)
        return updated

    async def set_image(
        self,
        menu_id: uuid.UUID,
        upload: UploadFile,
        storage: StorageBackend,
        *,
        actor: "User | None" = None,
    ) -> Menu:
        """Upload a picture into the media library and make it the item's.

        The file and the item are saved together: if either fails, neither
        changes, and the stored file is removed again. The picture it
        replaces stays in the library.
        """
        menu = await self.repository.get_or_raise(menu_id)
        previous = menu.image_media_id
        media = MediaService(self.session, storage)

        try:
            image = await media.add_upload(upload, actor=actor, accept=IMAGE_TYPES)
            updated = await self.repository.update(
                menu, image_media_id=image.id, updated_by=_actor_id(actor)
            )
            await self._record_image(updated, previous)
            await self.session.commit()
        except BaseException:
            await media.discard_pending()
            raise

        media.publish()
        return updated

    async def choose_image(
        self,
        menu_id: uuid.UUID,
        media_id: uuid.UUID,
        *,
        actor: "User | None" = None,
    ) -> Menu:
        """Make an image already in the library the item's picture.

        The picture it replaces stays in the library. Choosing the one it
        already has changes nothing.
        """
        menu = await self.repository.get_or_raise(menu_id)
        if menu.image_media_id == media_id:
            return menu

        image = await self.picker.pick_one(media_id, actor=actor, accept=IMAGE_TYPES)
        previous = menu.image_media_id
        updated = await self.repository.update(
            menu, image_media_id=image.id, updated_by=_actor_id(actor)
        )

        await self._record_image(updated, previous)
        await self.session.commit()
        return updated

    async def clear_image(
        self, menu_id: uuid.UUID, *, actor: "User | None" = None
    ) -> Menu:
        """Take an item's picture away; the file stays in the library."""
        menu = await self.repository.get_or_raise(menu_id)
        if menu.image_media_id is None:
            return menu

        previous = menu.image_media_id
        updated = await self.repository.update(
            menu, image_media_id=None, updated_by=_actor_id(actor)
        )

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.menus.image_removed", menu=menu_label(updated)
            ),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": None},
        )
        await self.session.commit()
        return updated

    async def delete(self, menu_id: uuid.UUID, *, actor: "User | None" = None) -> None:
        """Soft delete an item, refusing while it still has children.

        Cascading would remove a whole branch of a navigation with one click;
        refusing makes the administrator look at what they would lose. Its
        labels and picture stay, so a restored item reads and looks as it did.
        """
        menu = await self.repository.get_or_raise(menu_id)

        children = await self.repository.count_children(menu.id)
        if children:
            raise ConflictException(
                Message("menus.has_children", menu=menu_title(menu), count=children)
            )

        before = snapshot(menu)
        menu.updated_by = _actor_id(actor)
        await self.repository.soft_delete(menu)

        await self.activity.record(
            ActivityAction.DELETE,
            entity=menu,
            description=Message("activity.menus.deleted", menu=menu_label(menu)),
            old_values=before,
        )
        await self.session.commit()

        logger.info("Deleted menu item %s", menu.id)

    async def restore(self, menu_id: uuid.UUID, *, actor: "User | None" = None) -> Menu:
        """Undo a delete, once the navigation and parent it hangs from are back."""
        menu = await self.repository.get_or_raise(menu_id, include_deleted=True)

        category = await self.categories.get(
            menu.menu_category_id, include_deleted=True
        )
        if category is not None and category.deleted_at is not None:
            raise ConflictException(
                Message(
                    "menus.restore_category_first", category=category_name(category)
                )
            )
        # Its category may have left the Menu Category taxonomy meanwhile:
        # nothing kept it there while the item was deleted.
        await self._resolve_menu_category(menu.menu_category_id, active=False)

        if menu.parent_id is not None:
            parent = await self.repository.get(menu.parent_id, include_deleted=True)
            if parent is not None and parent.deleted_at is not None:
                raise ConflictException(
                    Message("menus.restore_parent_first", parent=menu_title(parent))
                )

        # While the item was deleted nothing kept its picture in use, so the
        # file may have gone to the trash; a live item must not show it.
        image = menu.image_media
        if image is not None and image.deleted_at is not None:
            menu.image_media_id = None

        menu.updated_by = _actor_id(actor)
        restored = await self.repository.restore(menu)

        await self.activity.record(
            ActivityAction.RESTORE,
            entity=restored,
            description=Message("activity.menus.restored", menu=menu_label(restored)),
            new_values=snapshot(restored),
        )
        await self.session.commit()
        return restored

    # -- Invariants -----------------------------------------------------

    async def _find_taxonomy(self) -> CategoryType | None:
        """The Menu Category type: by its pinned id, else by its slug."""
        taxonomy = await self.types.get(MENU_CATEGORY_TYPE_ID)
        if taxonomy is None:
            taxonomy = await self.types.get_by_slug(MENU_CATEGORY_TYPE_SLUG)
        return taxonomy

    async def _taxonomy(self) -> CategoryType:
        taxonomy = await self._find_taxonomy()
        if taxonomy is None:
            # Seeded by migration, so someone deleted it. Say what is missing
            # rather than failing somewhere less clear.
            raise ConflictException(
                Message("menus.taxonomy_missing", slug=MENU_CATEGORY_TYPE_SLUG)
            )
        return taxonomy

    async def _is_menu_category(self, category: Category) -> bool:
        taxonomy = await self._find_taxonomy()
        return taxonomy is not None and category.category_type_id == taxonomy.id

    async def _resolve_menu_category(
        self, category_id: uuid.UUID, *, active: bool = True
    ) -> Category:
        """Fetch a category and insist it is one of the menu categories.

        `active=False` lets reads and restores reach a retired navigation;
        filing an item under one is refused.
        """
        taxonomy = await self._taxonomy()
        category = await self.categories.get(category_id)
        if category is None:
            raise BadRequestException(
                Message("menus.unknown_category", id=str(category_id))
            )

        if category.category_type_id != taxonomy.id:
            raise BadRequestException(
                Message(
                    "menus.not_a_menu_category",
                    category=category_name(category),
                    type=category_type_name(taxonomy),
                )
            )

        if active and not category.is_active:
            raise BadRequestException(
                Message("menus.category_inactive", category=category_name(category))
            )
        return category

    async def _check_placement(self, menu: Menu, changes: dict[str, Any]) -> None:
        """Check a new navigation or parent, and place a moved item last.

        An item changes navigation only with its whole position: its parent
        (if it keeps one) must be in the new navigation, and it must have no
        children, which would be left behind in the old one.
        """
        category_changed = (
            "menu_category_id" in changes
            and changes["menu_category_id"] != menu.menu_category_id
        )
        parent_changed = "parent_id" in changes and changes["parent_id"] != (
            menu.parent_id
        )
        if not category_changed and not parent_changed:
            return

        category_id = changes.get("menu_category_id", menu.menu_category_id)
        parent_id = changes.get("parent_id", menu.parent_id)

        if category_changed:
            await self._resolve_menu_category(category_id)
            if await self.repository.count_children(menu.id):
                raise BadRequestException(Message("menus.category_move_children"))

        await self._guard_parent(menu, parent_id, category_id)

        if "sort_order" not in changes:
            changes["sort_order"] = await self.repository.next_sort_order(
                category_id, parent_id
            )

    async def _require_parent(
        self, parent_id: uuid.UUID, category_id: uuid.UUID
    ) -> Menu:
        parent = await self.repository.get(parent_id)
        if parent is None:
            raise BadRequestException(
                Message("menus.unknown_parent", id=str(parent_id))
            )
        if parent.menu_category_id != category_id:
            # Otherwise one navigation grows a branch out of another, and a
            # tree read returns items that do not belong to it.
            raise BadRequestException(Message("menus.parent_other_menu"))
        return parent

    async def _guard_parent(
        self,
        menu: Menu,
        parent_id: uuid.UUID | None,
        category_id: uuid.UUID,
    ) -> None:
        """Everything that makes a proposed parent unacceptable."""
        if parent_id is None:
            return

        if parent_id == menu.id:
            raise BadRequestException(Message("menus.own_parent"))

        parent = await self._require_parent(parent_id, category_id)

        # Under one of its own descendants, the branch would be cut out of the
        # tree, pointing round in a ring that nothing reaches.
        levels = await self.repository.descendant_levels(menu.id)
        if any(parent_id in level for level in levels):
            raise BadRequestException(
                Message(
                    "menus.parent_is_descendant",
                    parent=menu_title(parent),
                    menu=menu_title(menu),
                )
            )

        await self._guard_depth(parent, below=len(levels))

    async def _guard_depth(self, parent: Menu, *, below: int = 0) -> None:
        """Refuse a placement that would nest deeper than `MAX_MENU_DEPTH`.

        `below` is how many levels of descendants come along with a moved
        item: they sink with it.
        """
        depth = len(await self.repository.ancestors_of(parent)) + 2 + below
        if depth > MAX_MENU_DEPTH:
            raise BadRequestException(
                Message("menus.too_deep", max=MAX_MENU_DEPTH, depth=depth)
            )

    async def _record_image(self, menu: Menu, previous: uuid.UUID | None) -> None:
        await self.activity.record(
            ActivityAction.UPDATE,
            entity=menu,
            description=Message("activity.menus.image_set", menu=menu_label(menu)),
            old_values={"image_media_id": _str(previous)},
            new_values={"image_media_id": _str(menu.image_media_id)},
        )

    @staticmethod
    def _current_label(menu: Menu, field: str) -> Any:
        """What a label field reads as now, in the request language."""
        return lookup_or(menu_label_key(menu.id, field), getattr(menu, field))


# -- Trees ----------------------------------------------------------------


def visible_rows(rows: Sequence[Menu]) -> list[Menu]:
    """The items the website shows: active ones under active items only.

    A hidden item takes its branch with it - a submenu without its heading
    has nowhere to open from.
    """
    by_id = {row.id: row for row in rows}

    def shown(row: Menu) -> bool:
        seen: set[uuid.UUID] = set()
        current: Menu | None = row
        while current is not None and current.id not in seen:
            if not current.is_active:
                return False
            seen.add(current.id)
            current = by_id.get(current.parent_id) if current.parent_id else None
        return True

    return [row for row in rows if shown(row)]


def build_tree(rows: Sequence[Menu], node_type: type[NodeT]) -> list[NodeT]:
    """Link one navigation's rows into nested nodes, keeping the rows' order.

    Built in memory rather than with a recursive query: the rows are few, and
    one flat SELECT plus a pass to link them beats a round trip per level. An
    item whose parent is not among the rows becomes a root rather than
    vanishing: nothing leaves a navigation without being deleted or hidden.
    """
    nodes = {
        row.id: node_type(
            id=row.id,
            title=row.title,
            description=row.description,
            icon=row.icon,
            image=row.image,
            link=row.link,
            parent_id=row.parent_id,
            sort_order=row.sort_order,
            # Ignored by the website's node, which has no status.
            status=row.status,
        )
        for row in rows
    }

    roots: list[NodeT] = []
    for row in rows:
        node = nodes[row.id]
        parent = nodes.get(row.parent_id) if row.parent_id else None
        if parent is None:
            roots.append(node)
        else:
            parent.children.append(node)
    return roots
