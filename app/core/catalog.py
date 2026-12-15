"""The in-memory copy of the `translations` table every message is read from.

Response messages, error messages, validation errors, role and permission
labels and activity-log descriptions are all looked up here by key, so the
wording the API returns is whatever the `translations` table says - change a
row and the API says something different, no deploy needed.

Reading the table on every lookup would cost a query per string, so each
process keeps a copy:

- loaded at startup, after the locale files have been copied into the table;
- reloaded when it is older than `TRANSLATION_CACHE_TTL_SECONDS`, checked at
  the start of each request (0 turns the periodic reload off);
- patched in place right after this process commits a change, so an editor
  sees their own edit immediately. Other processes see it within the TTL.

A key is resolved in this order, and the first hit wins:

1. the table, in the requested language;
2. the table, in the default language;
3. the shipped locale file, in the requested language;
4. the shipped locale file, in the default language.

If none has it the caller gets `None` and shows the key itself, which is
obvious in review rather than an empty space nobody notices.
"""

import logging
import time
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.constants import DEFAULT_LANGUAGE, Language
from app.core.locales import bundled_locales

logger = logging.getLogger(__name__)

_LOAD_SQL = text("SELECT key, language, value FROM translations")


def _fallback_chain(language: Language) -> tuple[Language, ...]:
    if language is DEFAULT_LANGUAGE:
        return (language,)
    return (language, DEFAULT_LANGUAGE)


class TranslationCatalog:
    """Per-process cache of translation rows, keyed `{language: {key: value}}`."""

    def __init__(self, *, ttl_seconds: float) -> None:
        self.ttl_seconds = ttl_seconds
        self._entries: dict[str, dict[str, str]] = {}
        self._loaded_at: float | None = None
        self._loading = False
        #: Bumped by every in-place change. A reload that started before one
        #: would otherwise overwrite it with the rows it read earlier.
        self._generation = 0

    # -- Reads ----------------------------------------------------------

    @property
    def is_loaded(self) -> bool:
        return self._loaded_at is not None

    def lookup(self, key: str, language: Language) -> str | None:
        """The text for `key`, through the fallback chain; `None` if unknown."""
        chain = _fallback_chain(language)

        for candidate in chain:
            value = self._entries.get(candidate.value, {}).get(key)
            if value is not None:
                return value

        files = bundled_locales()
        for candidate in chain:
            value = files.get(candidate, {}).get(key)
            if value is not None:
                return value

        return None

    def stored(self, key: str, language: Language) -> str | None:
        """The table's own value for exactly this key and language, if any."""
        return self._entries.get(language.value, {}).get(key)

    # -- Loading --------------------------------------------------------

    async def load(self) -> None:
        """Replace the copy with the table's current rows.

        A failure is logged and the previous copy kept: a database hiccup
        should degrade wording to the locale files, never fail requests.
        """
        # Imported here: the engine module reads settings at import time, and
        # the catalog is imported by modules the engine itself depends on.
        from app.core.database import engine

        generation = self._generation
        self._loading = True
        try:
            async with engine.connect() as connection:
                rows = (await connection.execute(_LOAD_SQL)).all()
        except SQLAlchemyError:
            logger.exception("Could not load translations; using locale files")
            # Wait a full TTL before trying again rather than on every request.
            self._loaded_at = time.monotonic()
            return
        finally:
            self._loading = False

        if generation != self._generation:
            # Changed while the query ran; the rows read may predate it. Leave
            # the copy as is and let the next request reload.
            return

        entries: dict[str, dict[str, str]] = {}
        for key, language, value in rows:
            entries.setdefault(language, {})[key] = value

        self._entries = entries
        self._loaded_at = time.monotonic()
        logger.debug("Loaded %d translations", len(rows))

    def _is_stale(self) -> bool:
        if self._loaded_at is None:
            return True
        if self.ttl_seconds <= 0:
            return False
        return time.monotonic() - self._loaded_at >= self.ttl_seconds

    async def ensure_fresh(self) -> None:
        """Reload when the copy is missing or older than the TTL.

        Cheap when fresh - no I/O at all. While one request is reloading,
        others carry on with the copy they have instead of queueing.
        """
        if self._loading or not self._is_stale():
            return
        await self.load()

    def invalidate(self) -> None:
        """Force the next `ensure_fresh` to reload."""
        self._loaded_at = None

    # -- In-place changes, made after this process commits -------------

    def set_many(self, rows: Iterable[tuple[str, Language | str, str]]) -> None:
        """Apply committed `(key, language, value)` rows to the copy."""
        for key, language, value in rows:
            code = language.value if isinstance(language, Language) else language
            self._entries.setdefault(code, {})[key] = value
        self._generation += 1

    def set(self, key: str, language: Language | str, value: str) -> None:
        self.set_many([(key, language, value)])

    def remove(self, key: str, language: Language | str) -> None:
        """Drop a committed deletion from the copy."""
        code = language.value if isinstance(language, Language) else language
        self._entries.get(code, {}).pop(key, None)
        self._generation += 1

    def clear(self) -> None:
        """Empty the copy entirely (tests use this between cases)."""
        self._entries = {}
        self._loaded_at = None
        self._generation += 1


catalog = TranslationCatalog(ttl_seconds=settings.translation_cache_ttl_seconds)
