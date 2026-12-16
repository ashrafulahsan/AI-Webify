"""Unit tests: one rule or helper at a time, with no database.

Every unit test runs with the database blocked. A test that needs rows, the
running application or its HTTP client is an integration test - write it in
`tests/integration/` instead.

Model instances are built in memory with `tests.unit.factories`; services are
given fake repositories (see `test_role_service.py` for the pattern).
"""

from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest

from app.core.catalog import catalog
from app.core.constants import Language

DATABASE_BLOCKED = (
    "Unit tests cannot use the database. Use the in-memory factories and fake "
    "repositories, or move this test to tests/integration."
)


def _refuse(*args: Any, **kwargs: Any) -> None:
    raise RuntimeError(DATABASE_BLOCKED)


@pytest.fixture(autouse=True)
def _no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any attempt to open a PostgreSQL connection, sync or async."""
    monkeypatch.setattr(psycopg.Connection, "connect", classmethod(_refuse))
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(_refuse))


@pytest.fixture
def translations() -> Iterator[Callable[[str, Language, str], None]]:
    """Put text in the translation catalog, as if the table held it.

    Without it, messages render from the locale files - the same fallback the
    API uses before the table is loaded. Whatever a test adds is cleared
    afterwards.
    """

    def put(key: str, language: Language, value: str) -> None:
        catalog.set(key, language, value)

    yield put
    catalog.clear()
