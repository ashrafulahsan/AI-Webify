"""What every test shares: the environment, the layers, and their order.

The suite has two layers, one directory each:

- `tests/unit/` - rules and helpers checked on their own: no database, no
  running application. The database is blocked there (see
  `tests/unit/conftest.py`), so a test that reaches for it fails and says it
  belongs in the other layer.
- `tests/integration/` - the real API against a real, migrated PostgreSQL
  database (`webifydb_test`), through FastAPI's test client.

Each test is marked with its layer, so `pytest -m unit` and
`pytest -m integration` select one. Unit tests run first: a broken rule
fails in seconds, before the database is even set up.
"""

import atexit
import os
import shutil
import tempfile

# The selector event loop psycopg's async mode needs on Windows. Python only
# imports `sitecustomize` by itself when the project root is on `PYTHONPATH`
# at start-up; pytest adds it later, so plain `pytest` would get the Proactor
# loop and fail on the first query.
import sitecustomize  # noqa: F401  # isort: skip

# Must run before any `app` import: settings are read once, at import time,
# and the engine binds to whatever the database name is then.
os.environ["POSTGRES_DB"] = os.environ.get("TEST_POSTGRES_DB", "webifydb_test")
os.environ["ENVIRONMENT"] = "testing"
# Uploads go to a throwaway directory, removed when the run ends, never into
# the project's own `app/storage/uploads`.
_UPLOAD_DIR = tempfile.mkdtemp(prefix="webify-test-uploads-")
os.environ["UPLOAD_DIR"] = _UPLOAD_DIR
atexit.register(shutil.rmtree, _UPLOAD_DIR, ignore_errors=True)
# Support tickets' attachments, likewise.
_PRIVATE_UPLOAD_DIR = tempfile.mkdtemp(prefix="webify-test-private-")
os.environ["PRIVATE_UPLOAD_DIR"] = _PRIVATE_UPLOAD_DIR
atexit.register(shutil.rmtree, _PRIVATE_UPLOAD_DIR, ignore_errors=True)

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent

#: The layers, in the order they run.
LAYERS = ("unit", "integration")


def layer_of(item: pytest.Item) -> str:
    """The layer a test belongs to, from the directory it lives in."""
    relative = Path(item.path).resolve().relative_to(TESTS_DIR)
    layer = relative.parts[0]
    if layer not in LAYERS:
        raise pytest.UsageError(
            f"{relative} is outside tests/unit and tests/integration; "
            "put every test in one of the two layers."
        )
    return layer


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Mark each test with its layer; run unit tests first, `run_last` last."""
    for item in items:
        item.add_marker(layer_of(item))

    items.sort(
        key=lambda item: (
            LAYERS.index(layer_of(item)),
            item.get_closest_marker("run_last") is not None,
        )
    )
