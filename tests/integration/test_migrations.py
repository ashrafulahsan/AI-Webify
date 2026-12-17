"""What the migrations leave behind in a real database."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import Base
from app.modules.permissions.constants import (
    DEFAULT_GRANT_SCOPES,
    DEFAULT_ROLE_PERMISSIONS,
)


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
    # What the migrations granted, less any code startup removed because no
    # route uses it: exactly the matrix the code declares today, with the
    # grants it narrows below `all` (content-editor's `media.delete`, the
    # customer's tickets).
    for slug in ("admin", "support", "content-editor", "customer"):
        expected = (
            len(DEFAULT_ROLE_PERMISSIONS[slug]),
            len(DEFAULT_GRANT_SCOPES[slug]),
        )
        assert grants[slug] == expected, slug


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
