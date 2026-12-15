"""Guardrails for the Alembic setup, and what the migrations leave behind."""

from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BASE_DIR, settings
from app.core.database import Base

ALEMBIC_INI = BASE_DIR / "alembic.ini"


@pytest.fixture(scope="module")
def script_directory() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def test_alembic_ini_carries_no_credentials() -> None:
    """The URL comes from `.env`; a DSN here would leak into version control."""
    for line in ALEMBIC_INI.read_text(encoding="utf-8").splitlines():
        assert not line.strip().startswith("sqlalchemy.url")


def test_migrations_have_exactly_one_head(script_directory: ScriptDirectory) -> None:
    assert len(script_directory.get_heads()) == 1


def test_every_revision_is_reversible(script_directory: ScriptDirectory) -> None:
    for revision in script_directory.walk_revisions():
        source = Path(revision.path).read_text(encoding="utf-8")
        assert "def downgrade()" in source, f"{revision.revision} has no downgrade()"


def test_revision_filenames_are_date_prefixed(
    script_directory: ScriptDirectory,
) -> None:
    for revision in script_directory.walk_revisions():
        assert Path(revision.path).name[:4].isdigit()


def test_the_models_match_the_migrated_schema(database: None) -> None:
    """`alembic check`: a model change without a migration fails here.

    `app.main`, imported by the client fixture, has registered every model.
    """
    engine = create_engine(settings.sync_database_url)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"compare_type": True, "compare_server_default": True}
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()


async def test_the_seed_migration_creates_the_system_roles(
    session: AsyncSession,
) -> None:
    rows = await session.execute(
        text("SELECT slug, level FROM roles WHERE is_system ORDER BY level DESC")
    )

    assert rows.all() == [
        ("super-admin", 100),
        ("admin", 90),
        ("support", 60),
        ("content-editor", 50),
        ("customer", 10),
    ]


async def test_the_seed_migration_grants_the_default_matrix(
    session: AsyncSession,
) -> None:
    rows = await session.execute(text("""
        SELECT r.slug, count(rp.id), count(*) FILTER (WHERE rp.scope <> 'all')
        FROM roles r LEFT JOIN role_permissions rp ON rp.role_id = r.id
        WHERE r.is_system GROUP BY r.slug
        """))
    grants = {slug: (count, narrowed) for slug, count, narrowed in rows.all()}
    total = (await session.execute(text("SELECT count(*) FROM permissions"))).scalar()

    assert grants["super-admin"] == (total, 0)
    assert grants["admin"] == (18, 0)
    assert grants["support"] == (3, 0)
    assert grants["content-editor"] == (2, 0)
    assert grants["customer"] == (0, 0)


async def test_the_translations_table_holds_every_locale_key(
    session: AsyncSession,
) -> None:
    from app.core.locales import load_all_locales

    for language, translations in load_all_locales().items():
        stored = await session.execute(
            text("SELECT key FROM translations WHERE language = :language"),
            {"language": language.value},
        )
        assert set(translations) <= set(stored.scalars())
