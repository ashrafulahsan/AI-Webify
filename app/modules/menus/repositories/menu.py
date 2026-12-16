"""Data access for menu items."""

import uuid

from sqlalchemy import func, select

from app.modules.menus.models.menu import Menu
from app.shared.repositories.base import BaseRepository

#: The order a tree shows siblings in. The title and id only break ties, so
#: the same rows always come back the same way.
TREE_ORDER = (Menu.sort_order, Menu.title, Menu.id)


class MenuRepository(BaseRepository[Menu]):
    model = Menu
    default_sort_by = "sort_order"

    async def list_for_category(self, category_id: uuid.UUID) -> list[Menu]:
        """Every live item of one navigation, in the order a tree shows them."""
        result = await self.session.execute(
            select(Menu)
            .where(Menu.menu_category_id == category_id, Menu.deleted_at.is_(None))
            .order_by(*TREE_ORDER)
        )
        return list(result.scalars().all())

    async def children_of(self, menu_id: uuid.UUID) -> list[Menu]:
        result = await self.session.execute(
            select(Menu)
            .where(Menu.parent_id == menu_id, Menu.deleted_at.is_(None))
            .order_by(*TREE_ORDER)
        )
        return list(result.scalars().all())

    async def siblings_of(self, menu: Menu) -> list[Menu]:
        """The item and its live siblings, locked for a reorder."""
        parent_condition = (
            Menu.parent_id.is_(None)
            if menu.parent_id is None
            else Menu.parent_id == menu.parent_id
        )
        result = await self.session.execute(
            select(Menu)
            .where(
                Menu.menu_category_id == menu.menu_category_id,
                Menu.deleted_at.is_(None),
                parent_condition,
            )
            .order_by(*TREE_ORDER)
            .with_for_update()
        )
        return list(result.scalars().all())

    async def count_children(self, menu_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.count())
            .select_from(Menu)
            .where(Menu.parent_id == menu_id, Menu.deleted_at.is_(None))
        )
        return int(result.scalar_one())

    async def count_in_category(self, category_id: uuid.UUID) -> int:
        """Live items filed under a navigation: what keeps its category in use."""
        result = await self.session.execute(
            select(func.count())
            .select_from(Menu)
            .where(Menu.menu_category_id == category_id, Menu.deleted_at.is_(None))
        )
        return int(result.scalar_one())

    async def next_sort_order(
        self, category_id: uuid.UUID, parent_id: uuid.UUID | None
    ) -> int:
        """One past the last sibling's position: where a new item goes."""
        parent_condition = (
            Menu.parent_id.is_(None)
            if parent_id is None
            else Menu.parent_id == parent_id
        )
        result = await self.session.execute(
            select(func.max(Menu.sort_order)).where(
                Menu.menu_category_id == category_id,
                Menu.deleted_at.is_(None),
                parent_condition,
            )
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def ancestors_of(self, menu: Menu) -> list[Menu]:
        """Every item above this one, nearest parent first.

        Walks the parent pointers a query at a time; `MAX_MENU_DEPTH` bounds
        that. The loop stops on a repeat, so a cycle that somehow reached the
        database cannot hang the request.
        """
        seen: set[uuid.UUID] = {menu.id}
        chain: list[Menu] = []
        parent_id = menu.parent_id

        while parent_id is not None and parent_id not in seen:
            parent = await self.get(parent_id)
            if parent is None:
                break

            chain.append(parent)
            seen.add(parent.id)
            parent_id = parent.parent_id

        return chain

    async def descendant_levels(self, menu_id: uuid.UUID) -> list[set[uuid.UUID]]:
        """The ids beneath an item, one set per level, nearest first.

        Their union stops an item being moved under itself; their count is how
        many levels a moved branch adds below its new place.
        """
        levels: list[set[uuid.UUID]] = []
        found: set[uuid.UUID] = {menu_id}
        frontier = [menu_id]

        while frontier:
            result = await self.session.execute(
                select(Menu.id).where(
                    Menu.parent_id.in_(frontier), Menu.deleted_at.is_(None)
                )
            )
            level = {row for row in result.scalars().all() if row not in found}
            if not level:
                break

            levels.append(level)
            found.update(level)
            frontier = list(level)

        return levels
