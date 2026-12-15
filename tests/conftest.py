"""Shared pytest fixtures.

Tests run against a dedicated `webifydb_test` database, created automatically
and brought to the latest migration. That is not optional tidiness: services
commit for real, so pointing the suite at the development database would mix
test rows into it.

Override the name with `TEST_POSTGRES_DB` - give each parallel run its own.

The demo accounts from `python -m scripts.seed` are seeded once per session
and shared. A test that changes one of them puts it back; a test that needs
an account to break creates its own, under `@tests.webify.example.com`.
"""

import os

# The selector event loop psycopg's async mode needs on Windows. Python only
# imports `sitecustomize` by itself when the project root is on `PYTHONPATH`
# at start-up; pytest adds it later, so plain `pytest` would get the Proactor
# loop and fail on the first query.
import sitecustomize  # noqa: F401

# Must run before any `app` import: settings are read once, at import time,
# and the engine binds to whatever the database name is then.
os.environ["POSTGRES_DB"] = os.environ.get("TEST_POSTGRES_DB", "webifydb_test")
os.environ["ENVIRONMENT"] = "testing"

import asyncio  # noqa: E402
import uuid  # noqa: E402
from collections.abc import AsyncIterator, Callable, Iterator  # noqa: E402

import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg import sql  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.config import BASE_DIR, settings  # noqa: E402
from app.core.database import AsyncSessionFactory  # noqa: E402
from app.main import app  # noqa: E402
from scripts.seed.reference import seed_reference_data  # noqa: E402
from scripts.seed.users import DEFAULT_PASSWORD, seed_demo_users  # noqa: E402

API = "/api/v1"
PASSWORD = DEFAULT_PASSWORD

#: The seeded demo accounts, by what the tests use them for.
SUPER_ADMIN = "superadmin@webify.example.com"
ADMIN = "admin@webify.example.com"
SUPPORT = "support@webify.example.com"
EDITOR = "editor@webify.example.com"
CUSTOMER = "customer@webify.example.com"
SUSPENDED = "suspended@webify.example.com"

TEST_EMAIL_DOMAIN = "tests.webify.example.com"


def unique_email(prefix: str = "user") -> str:
    """An address no other test, or earlier run, has used."""
    return f"{prefix}.{uuid.uuid4().hex[:10]}@{TEST_EMAIL_DOMAIN}"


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

    _ensure_test_database()
    command.upgrade(Config(str(BASE_DIR / "alembic.ini")), "head")
    asyncio.run(_seed_demo_data())


@pytest.fixture(scope="session")
def client(database: None) -> Iterator[TestClient]:
    """One client for the session; its startup loads the translation catalog."""
    with TestClient(app) as test_client:
        yield test_client


def sign_in(client: TestClient, identifier: str, password: str = PASSWORD) -> str:
    """An access token for `identifier`, or a failed assertion saying why."""
    response = client.post(
        f"{API}/auth/login", json={"identifier": identifier, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["tokens"]["access_token"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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
