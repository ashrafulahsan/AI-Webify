"""Reading the `app/locales/<language>.json` files.

The files are the *source* of the platform's text, not where it is served
from: at startup every key they hold that the `translations` table does not
is copied into it, and from then on the table is the authority - an edit made
through the API is never overwritten by a later deploy. The files are also
the last fallback the catalog tries, so a key added in code still renders
before the copy has run.

Files may be nested or flat; both forms produce the same dot-namespaced keys:

    {"users": {"created": "User created."}}   ->  {"users.created": "User created."}
    {"users.created": "User created."}        ->  {"users.created": "User created."}
"""

import json
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.constants import Language

LOCALES_DIR = Path(__file__).resolve().parents[1] / "locales"

#: Separator between the segments of a translation key.
KEY_SEPARATOR = "."


def flatten_translations(
    data: Mapping[str, Any], *, prefix: str = ""
) -> dict[str, str]:
    """Flatten nested translation JSON into dot-separated keys.

    Non-string leaves (numbers, booleans) are coerced to text, so a locale
    file written with `"count": 5` still loads instead of failing.
    """
    flattened: dict[str, str] = {}

    for key, value in data.items():
        path = f"{prefix}{KEY_SEPARATOR}{key}" if prefix else str(key)

        if isinstance(value, Mapping):
            flattened.update(flatten_translations(value, prefix=path))
        elif value is None:
            continue
        else:
            flattened[path] = str(value)

    return flattened


def load_locale_file(path: Path) -> dict[str, str]:
    """Read one locale file into a flat `{key: value}` map."""
    if not path.is_file():
        raise FileNotFoundError(f"Locale file not found: {path}")

    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, Mapping):
        raise ValueError(f"{path.name} must contain a JSON object.")

    return flatten_translations(data)


def locale_path(language: Language, *, directory: Path | None = None) -> Path:
    return (directory or LOCALES_DIR) / f"{language.value}.json"


def load_language(
    language: Language, *, directory: Path | None = None
) -> dict[str, str]:
    """Read the locale file for one language."""
    return load_locale_file(locale_path(language, directory=directory))


def load_all_locales(
    *, directory: Path | None = None
) -> dict[Language, dict[str, str]]:
    """Read every locale file that exists, skipping languages without one."""
    source = directory or LOCALES_DIR
    bundles: dict[Language, dict[str, str]] = {}

    for language in Language:
        path = locale_path(language, directory=source)
        if path.is_file():
            bundles[language] = load_locale_file(path)

    return bundles


@lru_cache(maxsize=1)
def bundled_locales() -> dict[Language, dict[str, str]]:
    """The shipped locale files, read once per process."""
    return load_all_locales()
