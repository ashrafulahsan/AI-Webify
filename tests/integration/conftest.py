"""Integration fixtures: a real database, the running app, signed-in clients.

Tests run against a dedicated `webifydb_test` database, created automatically
and brought to the latest migration. That is not optional tidiness: services
commit for real, so pointing the suite at the development database would mix
test rows into it. Override the name with `TEST_POSTGRES_DB` - give each
parallel run its own.

The demo accounts from `python -m scripts.seed` are seeded once per session
and shared. A test that changes one of them puts it back; a test that needs
an account to break creates its own, under `@tests.webify.example.com`.

Every request the client makes is recorded, so `test_endpoint_coverage.py`
can fail a full run that leaves an endpoint without a passing test.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Generator, Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import sql
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BASE_DIR, settings
from app.core.database import AsyncSessionFactory
from app.main import app
from scripts.seed.reference import seed_reference_data
from scripts.seed.users import seed_demo_users
from tests.integration.support import (
    DATABASE_UNAVAILABLE_EXIT,
    PASSWORD,
    RUN_STATE,
    RecordingClient,
    RunState,
    bearer,
    sign_in,
)

INTEGRATION_DIR = BASE_DIR / "tests" / "integration"


# -- Was this the whole integration suite? --------------------------------


def _is_integration(item: pytest.Item) -> bool:
    return INTEGRATION_DIR in item.path.resolve().parents


def pytest_configure(config: pytest.Config) -> None:
    config.stash[RUN_STATE] = RunState()


def pytest_deselected(items: list[pytest.Item]) -> None:
    if any(_is_integration(item) for item in items):
        state = items[0].config.stash[RUN_STATE]
        state.deselected = True


def pytest_collection_finish(session: pytest.Session) -> None:
    """Note whether every integration test file was collected, whole."""
    state = session.config.stash[RUN_STATE]
    collected = {item.path.resolve() for item in session.items if _is_integration(item)}
    every_file = set(INTEGRATION_DIR.glob("test_*.py"))
    picked_tests = any("::" in arg for arg in session.config.args)
    state.full_run = (
        bool(collected)
        and collected == every_file
        and not state.deselected
        and not picked_tests
    )


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Note any integration failure: the coverage check waits for green."""
    report = yield
    if report.failed and _is_integration(item):
        item.config.stash[RUN_STATE].failed = True
    return report


# -- Database -------------------------------------------------------------


def _admin_dsn() -> str:
    return (
        f"postgresql://{settings.postgres_user}"
        f":{settings.postgres_password.get_secret_value()}"
        f"@{settings.postgres_host}:{settings.postgres_port}/postgres"
    )


def _ensure_test_database() -> None:
    """Create the test database if it is not there yet."""
    with psycopg.connect(_admin_dsn(), autocommit=True, connect_timeout=5) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (settings.postgres_db,)
        ).fetchone()

        if not exists:
            conn.execute(
                sql.SQL("CREATE DATABASE {}").format(
                    sql.Identifier(settings.postgres_db)
                )
            )


async def _seed_demo_data() -> None:
    async with AsyncSessionFactory() as session:
        await seed_reference_data(session)
        await seed_demo_users(session, PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    """Migrate the test database to head and seed the demo data.

    Running the real migrations rather than `create_all` means the suite
    exercises what production will actually apply.
    """
    assert (
        settings.postgres_db != "webifydb"
    ), "Refusing to run the suite against the development database."

    try:
        _ensure_test_database()
    except psycopg.OperationalError as exc:
        pytest.exit(
            f"Integration tests need PostgreSQL at {settings.postgres_host}:"
            f"{settings.postgres_port}, which is not reachable ({exc}). Start it, "
            "or run only the unit tests: python -m pytest -m unit",
            returncode=DATABASE_UNAVAILABLE_EXIT,
        )

    command.upgrade(Config(str(BASE_DIR / "alembic.ini")), "head")
    asyncio.run(_seed_demo_data())


# -- Clients ----------------------------------------------------------------


@pytest.fixture(scope="session")
def client(database: None) -> Iterator[TestClient]:
    """One client for the session; its startup loads the translation catalog."""
    with RecordingClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def auth_headers(client: TestClient) -> Callable[[str], dict[str, str]]:
    """Headers for a demo account, signed in once per session."""
    cache: dict[str, dict[str, str]] = {}

    def headers(identifier: str) -> dict[str, str]:
        if identifier not in cache:
            cache[identifier] = bearer(sign_in(client, identifier))
        return cache[identifier]

    return headers


@pytest.fixture
async def session(database: None) -> AsyncIterator[AsyncSession]:
    """A session for direct database checks, rolled back afterwards."""
    async with AsyncSessionFactory() as db_session:
        try:
            yield db_session
        finally:
            await db_session.rollback()
