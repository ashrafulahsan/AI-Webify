"""Guardrails for the migration scripts, read from disk without a database."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import BASE_DIR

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


def test_data_migrations_do_not_import_the_application(
    script_directory: ScriptDirectory,
) -> None:
    """A migration must apply the same data forever, whatever `app` becomes."""
    for revision in script_directory.walk_revisions():
        source = Path(revision.path).read_text(encoding="utf-8")
        assert "from app" not in source and "import app" not in source, (
            f"{Path(revision.path).name} imports the application; copy the "
            "constants it needs into the migration instead."
        )
