"""Types and limits of custom fields."""

from enum import StrEnum


class FieldType(StrEnum):
    """What kind of input a field is, and how its value is checked.

    A closed set rather than free text, so "number" cannot arrive spelled four
    ways. Display names live under `labels.field_type.<value>`.
    """

    TEXT = "text"
    TEXTAREA = "textarea"
    NUMBER = "number"
    DATE = "date"
    DATETIME = "datetime"
    BOOLEAN = "boolean"
    EMAIL = "email"
    URL = "url"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    SELECT = "select"
    #: An uploaded picture: the value is the stored file's URL.
    IMAGE = "image"


DEFAULT_FIELD_TYPE = FieldType.TEXT

#: Types whose value is picked from the field's own `options`.
CHOICE_TYPES: frozenset[FieldType] = frozenset(
    {FieldType.RADIO, FieldType.SELECT, FieldType.CHECKBOX}
)

#: Accepted spellings of a boolean, compared lowercased. Stored as "true" or
#: "false", so a reader never has to know which one was sent.
TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
FALSE_VALUES = frozenset({"false", "0", "no", "off"})

#: URL schemes a `url` or `image` value may use. A value is rendered into an
#: attribute on the website, so `javascript:` and friends are refused.
URL_PREFIXES = ("http://", "https://", "/")

CUSTOM_FIELD_NAME_MAX_LENGTH = 150
CUSTOM_FIELD_KEY_MAX_LENGTH = 150
CUSTOM_FIELD_TYPE_MAX_LENGTH = 20
CUSTOM_FIELD_OPTION_MAX_LENGTH = 200
CUSTOM_FIELD_VALUE_MAX_LENGTH = 20_000

#: Caps that keep one record's form usable rather than describing anything
#: real.
MAX_CUSTOM_FIELDS = 50
MAX_CUSTOM_FIELD_OPTIONS = 50


def field_type_label_key(field_type: str) -> str:
    """`labels.field_type.number`: the type's name in the reader's language."""
    return f"labels.field_type.{field_type}"
