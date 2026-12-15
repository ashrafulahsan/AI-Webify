"""Business logic for translations.

The `translations` table is where every piece of text the API returns comes
from, so each write here is followed - after its commit - by the same change
to this process's in-memory catalog (`app.core.catalog`). Other processes
pick it up within the catalog's TTL.
"""

import logging
import uuid
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.catalog import catalog
from app.core.constants import DEFAULT_LANGUAGE, Language, SortOrder
from app.core.exceptions import ConflictException
from app.core.i18n import Message
from app.core.locales import load_all_locales, load_language
from app.modules.activity_logs.models.activity_log import (
    ActivityAction,
    ActivityModule,
)
from app.modules.translations.constants import namespace_of
from app.modules.translations.models.translation import Translation
from app.modules.translations.repositories.translation import TranslationRepository
from app.modules.translations.schemas.translation import (
    TranslationCreate,
    TranslationUpdate,
)
from app.shared.repositories.filters import Filter
from app.shared.schemas.pagination import SupportsPagination
from app.shared.services.activity_log_service import ActivityLogService, snapshot

logger = logging.getLogger(__name__)


class TranslationService:
    """Coordinates translation reads, edits and bulk imports.

    Owns the transaction: every method that writes commits before returning.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = TranslationRepository(session)
        self.activity = ActivityLogService(session, ActivityModule.TRANSLATIONS)

    # -- Reads ----------------------------------------------------------

    async def get_bundle(
        self,
        language: Language,
        *,
        namespace: str | None = None,
        fallback: bool = True,
    ) -> dict[str, str]:
        """Every translation for a language, as a flat map.

        With `fallback`, keys missing from `language` are filled in from the
        default language, so a partly translated interface shows English text
        rather than blanks or raw keys.
        """
        translations: dict[str, str] = {}

        if fallback and language is not DEFAULT_LANGUAGE:
            translations.update(
                await self.repository.get_map(DEFAULT_LANGUAGE, namespace=namespace)
            )

        translations.update(
            await self.repository.get_map(language, namespace=namespace)
        )

        return translations

    async def list_translations(
        self,
        pagination: SupportsPagination,
        *,
        language: Language | None = None,
        namespace: str | None = None,
        search: str | None = None,
        sort_by: str | None = None,
        sort_order: SortOrder = SortOrder.ASC,
    ) -> tuple[list[Translation], int]:
        """A page of translations for the admin interface."""
        filters = []
        if language:
            filters.append(Filter.eq("language", language.value))
        if namespace:
            filters.append(Filter.eq("namespace", namespace))

        return await self.repository.paginate(
            pagination,
            filters=filters,
            search=search,
            search_fields=["key", "value"],
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def get(self, translation_id: uuid.UUID) -> Translation:
        return await self.repository.get_or_raise(translation_id)

    async def list_namespaces(self, language: Language | None = None) -> list[str]:
        return await self.repository.namespaces(language)

    async def missing_keys(self, language: Language) -> list[str]:
        """Keys defined in the default language but absent from `language`.

        This is the translator's to-do list.
        """
        if language is DEFAULT_LANGUAGE:
            return []

        reference = await self.repository.keys_for(DEFAULT_LANGUAGE)
        translated = await self.repository.keys_for(language)

        return sorted(reference - translated)

    # -- Writes ---------------------------------------------------------

    async def create(self, payload: TranslationCreate) -> Translation:
        existing = await self.repository.get_by_key(payload.key, payload.language)
        if existing is not None:
            raise ConflictException(
                Message(
                    "translations.already_exists",
                    key=payload.key,
                    language=payload.language.value,
                )
            )

        translation = await self.repository.create(
            key=payload.key,
            namespace=namespace_of(payload.key),
            language=payload.language.value,
            value=payload.value,
        )

        await self.activity.record(
            ActivityAction.CREATE,
            entity=translation,
            description=Message(
                "activity.translations.created",
                key=translation.key,
                language=translation.language,
            ),
            new_values=snapshot(translation),
        )
        await self.session.commit()

        catalog.set(translation.key, translation.language, translation.value)
        return translation

    async def update(
        self, translation_id: uuid.UUID, payload: TranslationUpdate
    ) -> Translation:
        translation = await self.repository.get_or_raise(translation_id)
        before = translation.value

        updated = await self.repository.update(translation, value=payload.value)

        await self.activity.record(
            ActivityAction.UPDATE,
            entity=updated,
            description=Message(
                "activity.translations.updated",
                key=updated.key,
                language=updated.language,
            ),
            old_values={"value": before},
            new_values={"value": updated.value},
        )
        await self.session.commit()

        catalog.set(updated.key, updated.language, updated.value)
        return updated

    async def delete(self, translation_id: uuid.UUID) -> None:
        translation = await self.repository.get_or_raise(translation_id)
        before = snapshot(translation)
        key, language = translation.key, translation.language

        await self.repository.delete(translation)

        await self.activity.record(
            ActivityAction.DELETE,
            entity_type="Translation",
            entity_id=translation_id,
            description=Message(
                "activity.translations.deleted", key=key, language=language
            ),
            old_values=before,
        )
        await self.session.commit()

        catalog.remove(key, language)

    async def import_translations(
        self, language: Language, translations: Mapping[str, str]
    ) -> int:
        """Bulk upsert, so re-importing a locale file updates changed strings."""
        imported = await self.repository.upsert_many(language, translations)

        await self.activity.record(
            ActivityAction.IMPORT,
            entity_type="Translation",
            entity_id=language.value,
            description=Message(
                "activity.translations.imported",
                count=imported,
                language=language.value,
            ),
            # The strings themselves are not recorded: a locale file is
            # thousands of them, and the audit question is who reloaded the
            # bundle, not what every line of it said.
            new_values={"language": language.value, "imported": imported},
        )
        await self.session.commit()

        catalog.set_many((key, language, value) for key, value in translations.items())
        logger.info("Imported %d %s translations", imported, language.value)
        return imported

    async def import_locale_file(
        self, language: Language, *, directory: Path | None = None
    ) -> int:
        """Import `locales/<language>.json`, overwriting edited values."""
        translations = load_language(language, directory=directory)
        return await self.import_translations(language, translations)

    async def sync_missing(
        self, *, directory: Path | None = None
    ) -> dict[Language, int]:
        """Copy every locale-file key the table lacks into it.

        Keys already in the table are left alone, so this is safe to run on
        every start: it adds the strings a release introduced and never
        overwrites a string someone has since edited. Not logged as activity
        - it is the platform installing its own text, not a person editing.
        """
        results: dict[Language, int] = {}

        for language, translations in load_all_locales(directory=directory).items():
            results[language] = await self.repository.insert_missing(
                language, translations
            )

        await self.session.commit()

        if any(results.values()):
            logger.info(
                "Added missing translations: %s",
                ", ".join(f"{lang.value}={count}" for lang, count in results.items()),
            )
        return results
