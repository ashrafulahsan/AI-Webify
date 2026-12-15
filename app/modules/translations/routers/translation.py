"""Translation endpoints.

The bundle and namespace list are public: an interface needs its strings
before anyone signs in. Browsing rows, the missing-key report, edits and
imports are guarded by `TranslationPermission`.

Every edit is applied to the API's own text at once - the response messages,
labels and validation errors this API returns are read from the same table.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.constants import Language
from app.core.dependencies import DbSession, LanguageDep, PaginationDep, SearchDep
from app.core.i18n import Message
from app.modules.auth.dependencies import require_permission
from app.modules.translations.permissions import TranslationPermission
from app.modules.translations.schemas.translation import (
    MissingTranslations,
    TranslationBundle,
    TranslationCreate,
    TranslationImport,
    TranslationImportResult,
    TranslationRead,
    TranslationSyncResult,
    TranslationUpdate,
)
from app.modules.translations.services.translation import TranslationService
from app.shared.access.markers import public
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    APIResponse,
    created_response,
    deleted_response,
    paginated_response,
    success_response,
)

router = APIRouter(prefix="/translations", tags=["Translations"])


@router.get(
    "",
    dependencies=[public()],
    response_model=APIResponse[TranslationBundle],
    summary="Translation bundle",
    description=(
        "Every translation for the negotiated language, as a flat key/value "
        "map. Keys missing from the language fall back to English, so a "
        "partly translated interface still renders."
    ),
)
async def get_bundle(
    db: DbSession,
    language: LanguageDep,
    namespace: Annotated[
        str | None,
        Query(description="Limit to one key group, e.g. `labels`."),
    ] = None,
) -> APIResponse[TranslationBundle]:
    translations = await TranslationService(db).get_bundle(
        language, namespace=namespace
    )

    return success_response(
        data=TranslationBundle(
            language=language,
            namespace=namespace,
            count=len(translations),
            translations=translations,
        ),
        message=Message("translations.fetched"),
    )


@router.get(
    "/namespaces",
    dependencies=[public()],
    response_model=APIResponse[list[str]],
    summary="List namespaces",
)
async def list_namespaces(
    db: DbSession,
    language: Annotated[
        Language | None, Query(description="Restrict to one language.")
    ] = None,
) -> APIResponse[list[str]]:
    namespaces = await TranslationService(db).list_namespaces(language)

    return success_response(
        data=namespaces, message=Message("translations.namespaces_fetched")
    )


@router.get(
    "/missing",
    dependencies=[Depends(require_permission(TranslationPermission.VIEW))],
    response_model=APIResponse[MissingTranslations],
    summary="Untranslated keys",
    description="Keys defined in English but absent from the given language.",
)
async def list_missing(
    db: DbSession,
    language: Annotated[Language, Query(description="Language to audit.")],
) -> APIResponse[MissingTranslations]:
    keys = await TranslationService(db).missing_keys(language)

    return success_response(
        data=MissingTranslations(language=language, count=len(keys), keys=keys),
        message=Message("translations.missing_fetched"),
    )


@router.get(
    "/entries",
    dependencies=[Depends(require_permission(TranslationPermission.VIEW))],
    response_model=APIResponse[Page[TranslationRead]],
    summary="Browse translations",
    description="Paginated rows for an admin interface, one per key/language.",
)
async def list_entries(
    db: DbSession,
    pagination: PaginationDep,
    search: SearchDep,
    language: Annotated[
        Language | None, Query(description="Filter by language.")
    ] = None,
    namespace: Annotated[str | None, Query(description="Filter by key group.")] = None,
) -> APIResponse[Page[TranslationRead]]:
    items, total = await TranslationService(db).list_translations(
        pagination, language=language, namespace=namespace, search=search.search
    )

    return paginated_response(
        [TranslationRead.model_validate(item) for item in items],
        total,
        pagination,
        message=Message("translations.fetched"),
    )


TranslationId = Annotated[uuid.UUID, Path(description="Translation identifier.")]


@router.get(
    "/entries/{translation_id}",
    dependencies=[Depends(require_permission(TranslationPermission.VIEW))],
    response_model=APIResponse[TranslationRead],
    summary="Get a translation",
)
async def get_entry(
    db: DbSession, translation_id: TranslationId
) -> APIResponse[TranslationRead]:
    translation = await TranslationService(db).get(translation_id)
    return success_response(
        data=TranslationRead.model_validate(translation),
        message=Message("translations.entry_fetched"),
    )


@router.post(
    "/entries",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission(TranslationPermission.CREATE))],
    response_model=APIResponse[TranslationRead],
    summary="Add a translation",
)
async def create_entry(
    db: DbSession, payload: TranslationCreate
) -> APIResponse[TranslationRead]:
    translation = await TranslationService(db).create(payload)
    return created_response(
        TranslationRead.model_validate(translation),
        message=Message("translations.created"),
    )


@router.patch(
    "/entries/{translation_id}",
    dependencies=[Depends(require_permission(TranslationPermission.UPDATE))],
    response_model=APIResponse[TranslationRead],
    summary="Change a translation",
)
async def update_entry(
    db: DbSession, translation_id: TranslationId, payload: TranslationUpdate
) -> APIResponse[TranslationRead]:
    translation = await TranslationService(db).update(translation_id, payload)
    return success_response(
        data=TranslationRead.model_validate(translation),
        message=Message("translations.updated"),
    )


@router.delete(
    "/entries/{translation_id}",
    dependencies=[Depends(require_permission(TranslationPermission.DELETE))],
    response_model=APIResponse[None],
    summary="Remove a translation",
    description=(
        "Removes one row. If the key is still used by the API, the text falls "
        "back to the default language, then to the shipped locale file."
    ),
)
async def delete_entry(
    db: DbSession, translation_id: TranslationId
) -> APIResponse[None]:
    await TranslationService(db).delete(translation_id)
    return deleted_response(message=Message("translations.deleted"))


@router.post(
    "/import",
    dependencies=[Depends(require_permission(TranslationPermission.IMPORT))],
    response_model=APIResponse[TranslationImportResult],
    summary="Import translations",
    description=(
        "Insert or update many keys in one language. Accepts a flat map or "
        "a nested locale file; existing values for the same keys are "
        "overwritten."
    ),
)
async def import_translations(
    db: DbSession, payload: TranslationImport
) -> APIResponse[TranslationImportResult]:
    imported = await TranslationService(db).import_translations(
        payload.language, payload.translations
    )
    return success_response(
        data=TranslationImportResult(language=payload.language, imported=imported),
        message=Message("translations.imported", count=imported),
    )


@router.post(
    "/sync",
    dependencies=[Depends(require_permission(TranslationPermission.IMPORT))],
    response_model=APIResponse[TranslationSyncResult],
    summary="Add missing keys from the locale files",
    description=(
        "Copies every key in the shipped locale files that the table does "
        "not have. Never overwrites an existing value. Runs on every start "
        "as well; this is for running it without a restart."
    ),
)
async def sync_translations(db: DbSession) -> APIResponse[TranslationSyncResult]:
    results = await TranslationService(db).sync_missing()
    added = {language.value: count for language, count in results.items()}
    return success_response(
        data=TranslationSyncResult(added=added),
        message=Message("translations.synced", count=sum(added.values())),
    )
