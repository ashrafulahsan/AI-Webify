"""Constants for the translations module."""

import re

from app.core.locales import KEY_SEPARATOR

#: Translation keys are dot-namespaced: `users.created`, `errors.not_found`.
#: Requiring a namespace keeps thousands of UI strings navigable and lets the
#: frontend fetch only the group a screen needs.
TRANSLATION_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")

TRANSLATION_KEY_MAX_LENGTH = 255
TRANSLATION_NAMESPACE_MAX_LENGTH = 64

#: Rows written per statement by the bulk importer, well inside PostgreSQL's
#: limit of 65,535 bind parameters (four per row).
IMPORT_BATCH_SIZE = 1000


def namespace_of(key: str) -> str:
    """First segment of a translation key: `users.created` -> `users`."""
    return key.partition(KEY_SEPARATOR)[0]
