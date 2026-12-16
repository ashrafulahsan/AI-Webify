"""Display labels for records, kept in the `translations` table.

A role's name and description, and a permission's, are shown in the reader's
language. The text lives in the table under a key derived from the record -
`labels.role.<slug>.name` - with one row per language, exactly like every
other string. The record's own column keeps the text it was created with and
is the last fallback, so a label no language has yet still reads.

Writes happen in the caller's transaction; the caller commits, then calls
`publish()` to apply the same change to this process's catalog.
"""

from collections.abc import Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.catalog import catalog
from app.core.constants import Language
from app.modules.translations.repositories.translation import TranslationRepository


class LabelWriter:
    """Stages label changes and applies them to the catalog after commit."""

    def __init__(self, session: AsyncSession) -> None:
        self.repository = TranslationRepository(session)
        self._changes: list[tuple[str, str, str | None]] = []

    async def write(self, language: Language, labels: Mapping[str, str | None]) -> None:
        """Set labels in one language. An empty value removes that row."""
        values = {key: value for key, value in labels.items() if value}
        if values:
            await self.repository.upsert_many(language, values)
            self._changes.extend(
                (key, language.value, value) for key, value in values.items()
            )

        for key, value in labels.items():
            if not value:
                await self.repository.delete_one(key, language)
                self._changes.append((key, language.value, None))

    async def remove_prefix(self, prefix: str) -> None:
        """Remove every label under `prefix`, in every language."""
        removed = await self.repository.delete_by_prefix(prefix)
        self._changes.extend((key, language, None) for key, language in removed)

    async def move_prefix(self, old_prefix: str, new_prefix: str) -> None:
        """Re-key every label under `old_prefix` to `new_prefix`, in every language.

        For a record whose slug - and so the keys of its labels - changed.
        Rows already under `new_prefix` are removed first: the new slug was
        free, so no record owns them.
        """
        if old_prefix == new_prefix:
            return
        await self.remove_prefix(new_prefix)
        moved = await self.repository.move_prefix(old_prefix, new_prefix)
        for old_key, new_key, language, value in moved:
            self._changes.append((old_key, language, None))
            self._changes.append((new_key, language, value))

    def publish(self) -> None:
        """Apply the staged changes to the catalog. Call after committing."""
        for key, language, value in self._changes:
            if value is None:
                catalog.remove(key, language)
            else:
                catalog.set(key, language, value)
        self._changes.clear()
