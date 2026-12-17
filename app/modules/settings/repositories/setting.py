"""Data access for settings."""

from collections.abc import Sequence

from sqlalchemy import ColumnElement, func, select

from app.modules.settings.constants import group_sort_key
from app.modules.settings.models.setting import Setting
from app.shared.repositories.base import BaseRepository


def in_display_order(settings: Sequence[Setting]) -> list[Setting]:
    """Built-in groups first, in their order; then each group's own order."""
    return sorted(
        settings,
        key=lambda setting: (
            group_sort_key(setting.group),
            setting.sort_order,
            setting.key,
        ),
    )


class SettingRepository(BaseRepository[Setting]):
    model = Setting
    default_sort_by = "key"

    async def get_by_key(self, key: str) -> Setting | None:
        return await self.get_by_field("key", key)

    async def get_many(self, keys: Sequence[str]) -> dict[str, Setting]:
        """Several settings in one query, by key: a form saves them together."""
        if not keys:
            return {}
        result = await self.session.execute(
            select(Setting).where(Setting.key.in_(keys))
        )
        return {setting.key: setting for setting in result.scalars().all()}

    async def key_exists(self, key: str) -> bool:
        result = await self.session.execute(
            select(select(Setting.id).where(Setting.key == key).exists())
        )
        return bool(result.scalar_one())

    async def _ordered(self, *conditions: ColumnElement[bool]) -> list[Setting]:
        result = await self.session.execute(select(Setting).where(*conditions))
        return in_display_order(result.scalars().all())

    async def list_all(self) -> list[Setting]:
        return await self._ordered()

    async def list_group(self, group: str, *, lock: bool = False) -> list[Setting]:
        """One group's settings in their order; locked for a reorder."""
        statement = (
            select(Setting)
            .where(Setting.group == group)
            .order_by(Setting.sort_order, Setting.key)
        )
        if lock:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        return list(result.scalars().all())

    async def group_totals(self) -> list[tuple[str, int]]:
        """Every group a setting belongs to, with how many it holds, in order.

        Read from the rows rather than from `SettingGroup`: an administrator's
        own settings bring groups of their own.
        """
        result = await self.session.execute(
            select(Setting.group, func.count()).group_by(Setting.group)
        )
        totals = [(group, int(total)) for group, total in result.all()]
        return sorted(totals, key=lambda entry: group_sort_key(entry[0]))

    async def list_public(self, group: str | None = None) -> list[Setting]:
        """The settings visitors may see, optionally of one group.

        A secret is never public - the service refuses it - and is left out
        here as well, so a row edited by hand cannot leak one.
        """
        conditions = [Setting.is_public.is_(True), Setting.is_secret.is_(False)]
        if group is not None:
            conditions.append(Setting.group == group)
        return await self._ordered(*conditions)

    async def next_sort_order(self, group: str) -> int:
        """One past the group's last position: where a new setting goes."""
        result = await self.session.execute(
            select(func.max(Setting.sort_order)).where(Setting.group == group)
        )
        last = result.scalar_one()
        return 0 if last is None else int(last) + 1

    async def reload(self, setting: Setting) -> Setting:
        """Load `setting` again with its file, after a change of picture."""
        statement = (
            select(Setting)
            .where(Setting.id == setting.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(statement)).scalar_one()
