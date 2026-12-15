"""Constants for the roles module."""

from enum import StrEnum
from typing import TypedDict

ROLE_NAME_MAX_LENGTH = 100
ROLE_SLUG_MAX_LENGTH = 100

#: Highest and lowest assignable privilege levels.
MIN_ROLE_LEVEL = 0
MAX_ROLE_LEVEL = 100


class SystemRole(StrEnum):
    """Slugs of the roles seeded with the platform.

    Code refers to roles by these slugs rather than by display name, so an
    administrator renaming "Support" to "Customer Success" does not break
    authorization.
    """

    SUPER_ADMIN = "super-admin"
    ADMIN = "admin"
    SUPPORT = "support"
    CONTENT_EDITOR = "content-editor"
    CUSTOMER = "customer"


#: The role a self-registered account receives.
DEFAULT_SIGNUP_ROLE = SystemRole.CUSTOMER


class SystemRoleDefinition(TypedDict):
    slug: str
    name: str
    description: str
    level: int


#: Seeded by migration, so every environment starts with the same roles.
#:
#: `name` and `description` are the default-language text stored on the row;
#: what a reader sees comes from `labels.role.<slug>.name` / `.description`
#: in the `translations` table, in their language.
#:
#: `level` orders privilege for comparisons such as "may this user edit that
#: one". Higher wins; gaps are deliberate, leaving room for custom roles to
#: slot between the built-in ones.
SYSTEM_ROLES: list[SystemRoleDefinition] = [
    {
        "slug": SystemRole.SUPER_ADMIN,
        "name": "Super Admin",
        "description": "Unrestricted access to every part of the platform.",
        "level": 100,
    },
    {
        "slug": SystemRole.ADMIN,
        "name": "Admin",
        "description": "Manages users, roles and platform settings.",
        "level": 90,
    },
    {
        "slug": SystemRole.SUPPORT,
        "name": "Support",
        "description": "Helps customers with their accounts and websites.",
        "level": 60,
    },
    {
        "slug": SystemRole.CONTENT_EDITOR,
        "name": "Content Editor",
        "description": "Maintains the platform's wording and translations.",
        "level": 50,
    },
    {
        "slug": SystemRole.CUSTOMER,
        "name": "Customer",
        "description": "Builds and runs their own website on the platform.",
        "level": 10,
    },
]


def role_label_key(slug: str, field: str = "name") -> str:
    """Key holding a role's `name` or `description`: `labels.role.admin.name`.

    The slug's hyphens become underscores - translation keys allow neither
    hyphens nor capitals.
    """
    return f"{role_label_prefix(slug)}{field}"


def role_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one role, ending in a dot."""
    return f"labels.role.{slug.replace('-', '_')}."
