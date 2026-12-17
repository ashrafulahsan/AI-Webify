"""Constants for the settings module.

Site settings are the values an administrator changes without a deployment:
the website's name and logo, its contact details and social links, what its
header and footer show. Ported from bwin's settings, where the same table
also holds credentials; anything the application needs *before* it can
reach the database - the DSN, the JWT secret - stays in `.env`.
"""

from enum import StrEnum

SETTING_KEY_MAX_LENGTH = 100
SETTING_GROUP_MAX_LENGTH = 50
SETTING_LABEL_MAX_LENGTH = 150
SETTING_DESCRIPTION_MAX_LENGTH = 1000
SETTING_TYPE_MAX_LENGTH = 20
#: Room for an analytics snippet or a JSON document, not for a page.
SETTING_VALUE_MAX_LENGTH = 20_000

#: A key or group: lower case, digits and underscores, starting with a letter.
#: Keys and groups end up in label keys and URLs, so nothing else is allowed.
SETTING_KEY_PATTERN = r"^[a-z][a-z0-9_]*$"

#: Keys that would collide with a fixed path of the `/settings` router.
RESERVED_SETTING_KEYS: frozenset[str] = frozenset({"groups"})

#: Shown in place of a secret's value whenever it leaves the application.
SECRET_MASK = "********"

#: Places a `decimal` setting is stored with: `4.8` is kept as `4.80`.
DECIMAL_PLACES = 2


class SettingType(StrEnum):
    """How a value is checked, stored and handed to the website.

    Display names live under `labels.setting_type.<value>`.
    """

    #: One line of text.
    STRING = "string"
    #: Several lines of plain text.
    TEXT = "text"
    #: Markup placed on the website as written, such as an analytics snippet.
    HTML = "html"
    BOOLEAN = "boolean"
    INTEGER = "integer"
    #: A number with up to two decimal places.
    DECIMAL = "decimal"
    JSON = "json"
    #: A link: `http://`, `https://` or a path on the website.
    URL = "url"
    EMAIL = "email"
    #: `#rgb`, `#rrggbb` or `#rrggbbaa`, stored in lower case.
    COLOR = "color"
    #: An image of the media library, held by id in `media_file_id`.
    IMAGE = "image"
    #: A navigation: the slug of a category of the Menu Category type, as
    #: `GET /public/menus/{category_slug}` takes it.
    MENU = "menu"


#: Types whose value is text that can differ by language.
TRANSLATABLE_TYPES: frozenset[SettingType] = frozenset(
    {SettingType.STRING, SettingType.TEXT, SettingType.HTML}
)

#: Types a secret may have. A secret is a credential: text, never a picture,
#: a navigation or a number the website reads.
SECRET_TYPES: frozenset[SettingType] = frozenset({SettingType.STRING, SettingType.TEXT})


class SettingGroup(StrEnum):
    """The groups the platform seeds, each a section of the settings screen.

    An administrator may file a setting of their own under a new group; the
    built-in ones come first, in this order. Display names live under
    `labels.setting_group.<value>`.
    """

    GENERAL = "general"
    CONTACT = "contact"
    #: How the contact forms behave; read by the inquiries module, never
    #: shown on the website.
    CONTACT_FORM = "contact_form"
    #: The newsletter's pages and signup limit; read by the subscriptions
    #: module, never shown on the website.
    NEWSLETTER = "newsletter"
    #: The support desk's reopen window and attachment rules; read by the
    #: support module, never shown on the website.
    SUPPORT = "support"
    SOCIAL = "social"
    HEADER = "header"
    FOOTER = "footer"
    SEO = "seo"
    APPEARANCE = "appearance"


DEFAULT_SETTING_GROUP = SettingGroup.GENERAL

#: Position of each built-in group; other groups follow, alphabetically.
GROUP_RANK: dict[str, int] = {
    group.value: rank for rank, group in enumerate(SettingGroup)
}


def group_sort_key(group: str) -> tuple[int, str]:
    """Orders groups: the built-in ones first, then the rest by name."""
    return GROUP_RANK.get(group, len(GROUP_RANK)), group


# -- Label keys -----------------------------------------------------------
#
# A setting's text lives in the `translations` table under its key, which
# never changes: `labels.setting.<key>.label|description`, and `.value` for
# a translatable value. The row's columns hold the default language.

#: The fields of a setting kept as labels.
SETTING_LABEL_FIELDS = ("label", "description")


def setting_label_prefix(key: str) -> str:
    """Prefix shared by every label of one setting, ending in a dot."""
    return f"labels.setting.{key}."


def setting_label_key(key: str, field: str = "label") -> str:
    return f"{setting_label_prefix(key)}{field}"


def group_label_key(group: str) -> str:
    return f"labels.setting_group.{group}"


def type_label_key(value_type: str) -> str:
    return f"labels.setting_type.{value_type}"


def humanize(group: str) -> str:
    """`"top_bar"` -> `"Top bar"`: a custom group's name when it has no label."""
    return group.replace("_", " ").capitalize()
