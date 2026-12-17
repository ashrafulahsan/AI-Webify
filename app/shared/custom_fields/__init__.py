"""Custom fields: typed extra values an administrator attaches to a record.

A record (a category today, a page or a site later) carries its own set of
fields - a name, a key, a type, whether it is required, the options of a
choice field, and the value. This package is what every such record shares:
the types, the limits, the schemas and the rules that turn the set an
editor sent into rows. Each owning module keeps its own table.

A list keeps the two halves apart - its fields are defined once, and each
item stores only its answers - so `clean_options` and `clean_value` check a
definition and a value on their own (`app.modules.lists`).
"""

from app.shared.custom_fields.constants import CHOICE_TYPES, FieldType
from app.shared.custom_fields.resolve import (
    clean_options,
    clean_value,
    describe,
    image_urls,
    normalize_value,
    resolve_custom_fields,
    to_field_key,
)
from app.shared.custom_fields.schemas import (
    CustomFieldInput,
    CustomFieldRead,
    public_custom_fields,
    stored_value,
    typed_value,
)

__all__ = [
    "CHOICE_TYPES",
    "CustomFieldInput",
    "CustomFieldRead",
    "FieldType",
    "clean_options",
    "clean_value",
    "describe",
    "image_urls",
    "normalize_value",
    "public_custom_fields",
    "resolve_custom_fields",
    "stored_value",
    "to_field_key",
    "typed_value",
]
