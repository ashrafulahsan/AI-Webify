"""seed system roles, permissions and grants

Seeds the built-in roles, the system permissions and the starting grant
matrix, so a fresh database comes up with working roles rather than empty
shells. Kept apart from the schema revisions so the data can be rolled back on
its own.

The definitions are copied here rather than imported from
`app.modules.roles.constants` and `app.modules.permissions.constants`, because
a migration must keep applying the same data after the application moves on.

Only the default-language name is stored on each row. What a reader sees comes
from the `translations` table - `labels.role.<slug>.name`,
`labels.permission.<code>.description`, the `labels.permission_*` parts - which
the application fills from `app/locales` at startup.

Revision ID: a6c7d8e9f0b1
Revises: f5b6c7d8e9a0
Create Date: 2026-12-16 09:40:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6c7d8e9f0b1"
down_revision: str | None = "f5b6c7d8e9a0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


SYSTEM_ROLES = [
    {
        "slug": "super-admin",
        "name": "Super Admin",
        "description": "Unrestricted access to every part of the platform.",
        "level": 100,
    },
    {
        "slug": "admin",
        "name": "Admin",
        "description": "Manages users, roles and platform settings.",
        "level": 90,
    },
    {
        "slug": "support",
        "name": "Support",
        "description": "Helps customers with their accounts and websites.",
        "level": 60,
    },
    {
        "slug": "content-editor",
        "name": "Content Editor",
        "description": "Maintains the platform's wording and translations.",
        "level": 50,
    },
    {
        "slug": "customer",
        "name": "Customer",
        "description": "Builds and runs their own website on the platform.",
        "level": 10,
    },
]

SYSTEM_PERMISSIONS: dict[str, list[str]] = {
    "user": ["view", "create", "update", "delete"],
    "role": ["view", "create", "update", "delete", "assign"],
    "permission": ["view", "create", "update", "delete", "assign"],
    "translation": ["view", "create", "update", "delete", "import"],
    "activity_log": ["view", "export"],
}

#: English parts of the stored name, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in `en`.
ACTION_NAMES = {
    "view": "View",
    "create": "Create",
    "update": "Update",
    "delete": "Delete",
    "assign": "Assign",
    "import": "Import",
    "export": "Export",
}
RESOURCE_NAMES = {
    "user": "users",
    "role": "roles",
    "permission": "permissions",
    "translation": "translations",
    "activity_log": "activity logs",
}


def _codes(resource: str, *actions: str) -> list[str]:
    return [f"{resource}.{action}" for action in actions]


ALL_PERMISSIONS = "*"

#: Every grant here is at scope `all`; the column's default.
DEFAULT_ROLE_PERMISSIONS: dict[str, list[str] | str] = {
    "super-admin": ALL_PERMISSIONS,
    "admin": [
        *_codes("user", "view", "create", "update", "delete"),
        *_codes("role", "view", "create", "update", "delete", "assign"),
        *_codes("permission", "view", "assign"),
        *_codes("translation", "view", "create", "update", "delete", "import"),
        *_codes("activity_log", "view", "export"),
    ],
    "support": [
        *_codes("user", "view"),
        *_codes("activity_log", "view"),
        *_codes("translation", "view"),
    ],
    "content-editor": [
        *_codes("translation", "view", "update"),
    ],
    "customer": [],
}


def upgrade() -> None:
    """Insert the roles and permissions, then the default grants."""
    connection = op.get_bind()

    for role in SYSTEM_ROLES:
        connection.execute(
            sa.text("""
                INSERT INTO roles (slug, name, description, level, is_system)
                VALUES (:slug, :name, :description, :level, true)
                ON CONFLICT (slug) DO NOTHING
                """),
            role,
        )

    for resource, actions in SYSTEM_PERMISSIONS.items():
        for action in actions:
            connection.execute(
                sa.text("""
                    INSERT INTO permissions (code, resource, action, name, is_system)
                    VALUES (:code, :resource, :action, :name, true)
                    ON CONFLICT (code) DO NOTHING
                    """),
                {
                    "code": f"{resource}.{action}",
                    "resource": resource,
                    "action": action,
                    "name": f"{ACTION_NAMES[action]} {RESOURCE_NAMES[resource]}",
                },
            )

    for slug, codes in DEFAULT_ROLE_PERMISSIONS.items():
        if codes == ALL_PERMISSIONS:
            connection.execute(
                sa.text("""
                    INSERT INTO role_permissions (role_id, permission_id, scope)
                    SELECT r.id, p.id, 'all' FROM roles r CROSS JOIN permissions p
                    WHERE r.slug = :slug
                    ON CONFLICT DO NOTHING
                    """),
                {"slug": slug},
            )
            continue

        if not codes:
            continue

        connection.execute(
            sa.text("""
                INSERT INTO role_permissions (role_id, permission_id, scope)
                SELECT r.id, p.id, 'all' FROM roles r JOIN permissions p ON true
                WHERE r.slug = :slug AND p.code = ANY(:codes)
                ON CONFLICT DO NOTHING
                """),
            {"slug": slug, "codes": list(codes)},
        )


def downgrade() -> None:
    """Remove the seeded grants, permissions and roles; custom ones stay."""
    connection = op.get_bind()
    slugs = [role["slug"] for role in SYSTEM_ROLES]
    codes = [
        f"{resource}.{action}"
        for resource, actions in SYSTEM_PERMISSIONS.items()
        for action in actions
    ]

    # Grants on a seeded role or permission go with it (ON DELETE CASCADE).
    connection.execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": codes},
    )
    connection.execute(
        sa.text("DELETE FROM roles WHERE is_system = true AND slug = ANY(:slugs)"),
        {"slugs": slugs},
    )
