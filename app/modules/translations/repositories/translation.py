"""Data access for translations."""

from collections.abc import Iterator, Mapping

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.constants import Language
from app.modules.translations.constants import IMPORT_BATCH_SIZE, namespace_of
from app.modules.translations.models.translation import Translation
from app.shared.repositories.base import BaseRepository


class TranslationRepository(BaseRepository[Translation]):
    model = Translation
    default_sort_by = "key"

    async def get_by_key(self, key: str, language: Language) -> Translation | None:
        """Fetch one translation by its natural key."""
        statement = select(Translation).where(
            Translation.key == key, Translation.language == language.value
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_map(
        self, language: Language, *, namespace: str | None = None
    ) -> dict[str, str]:
        """Every key and value for a language, as a flat map.

        Selects only the two columns it needs - a bundle is fetched on every
        page load, so there is no reason to hydrate full ORM objects.
        """
        statement = select(Translation.key, Translation.value).where(
            Translation.language == language.value
        )

        if namespace:
            statement = statement.where(Translation.namespace == namespace)

        result = await self.session.execute(statement)
        return dict(result.all())  # type: ignore[arg-type]

    async def keys_for(self, language: Language) -> set[str]:
        """Every key defined for a language."""
        statement = select(Translation.key).where(
            Translation.language == language.value
        )
        result = await self.session.execute(statement)
        return set(result.scalars().all())

    async def namespaces(self, language: Language | None = None) -> list[str]:
        """Distinct namespaces, for building an admin filter."""
        statement = select(Translation.namespace).distinct()

        if language:
            statement = statement.where(Translation.language == language.value)

        result = await self.session.execute(statement.order_by(Translation.namespace))
        return list(result.scalars().all())

    async def upsert_many(
        self, language: Language, translations: Mapping[str, str]
    ) -> int:
        """Insert or update many translations, returning the rows written.

        Uses `ON CONFLICT (key, language)` so re-importing a locale file
        updates the changed strings instead of failing on the unique
        constraint.
        """
        written = 0

        for rows in _batches(language, translations):
            statement = pg_insert(Translation).values(rows)
            statement = statement.on_conflict_do_update(
                constraint="uq_translations_key_language",
                set_={
                    "value": statement.excluded.value,
                    "namespace": statement.excluded.namespace,
                    # A Core-level upsert bypasses the ORM's onupdate, so the
                    # timestamp has to be set here or it would never move.
                    "updated_at": func.now(),
                },
            )
            written += await self._count_written(statement, Translation.id)

        return written

    async def insert_missing(
        self, language: Language, translations: Mapping[str, str]
    ) -> int:
        """Insert only the keys the table does not have yet.

        `ON CONFLICT DO NOTHING`: an existing row is the authority, so a
        value someone edited through the API survives every later deploy.
        """
        inserted = 0

        for rows in _batches(language, translations):
            statement = (
                pg_insert(Translation)
                .values(rows)
                .on_conflict_do_nothing(constraint="uq_translations_key_language")
            )
            inserted += await self._count_written(statement, Translation.id)

        return inserted

    async def delete_by_key(self, key: str) -> int:
        """Remove a key across every language, returning the rows deleted."""
        result = await self.session.execute(
            delete(Translation).where(Translation.key == key)
        )
        await self.session.flush()
        return result.rowcount

    async def delete_one(self, key: str, language: Language) -> int:
        """Remove one key in one language, returning the rows deleted."""
        result = await self.session.execute(
            delete(Translation).where(
                Translation.key == key, Translation.language == language.value
            )
        )
        await self.session.flush()
        return result.rowcount

    async def delete_by_prefix(self, prefix: str) -> list[tuple[str, str]]:
        """Remove every key under `prefix`, returning `(key, language)` pairs.

        Used when a record whose labels live in the table is deleted - a
        custom role's name and description in every language go with it.
        """
        result = await self.session.execute(
            delete(Translation)
            .where(Translation.key.startswith(prefix, autoescape=True))
            .returning(Translation.key, Translation.language)
        )
        await self.session.flush()
        return [(key, language) for key, language in result.all()]

    async def move_prefix(
        self, old_prefix: str, new_prefix: str
    ) -> list[tuple[str, str, str, str]]:
        """Re-key every key under `old_prefix` to start with `new_prefix`.

        Used when a record whose labels live in the table changes its slug.
        Returns `(old_key, new_key, language, value)` for each row moved.
        """
        result = await self.session.execute(
            update(Translation)
            .where(Translation.key.startswith(old_prefix, autoescape=True))
            .values(
                key=func.concat(
                    new_prefix, func.substr(Translation.key, len(old_prefix) + 1)
                ),
                updated_at=func.now(),
            )
            .returning(Translation.key, Translation.language, Translation.value)
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()
        return [
            (f"{old_prefix}{key.removeprefix(new_prefix)}", key, language, value)
            for key, language, value in result.all()
        ]


def _batches(
    language: Language, translations: Mapping[str, str]
) -> Iterator[list[dict[str, str]]]:
    """Insert rows for `translations`, in statements of a safe size."""
    rows = [
        {
            "key": key,
            "namespace": namespace_of(key),
            "language": language.value,
            "value": value,
        }
        for key, value in translations.items()
    ]
    for start in range(0, len(rows), IMPORT_BATCH_SIZE):
        yield rows[start : start + IMPORT_BATCH_SIZE]
