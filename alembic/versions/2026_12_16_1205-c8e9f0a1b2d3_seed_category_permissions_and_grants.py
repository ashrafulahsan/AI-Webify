"""seed category permissions and grants

Adds the `category.*` permissions and grants them to the roles that manage
content, on databases seeded before categories existed. A new database gets
the same result: the permissions are created here, and startup finds nothing
left to add.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from `app.modules.permissions.constants`, so the migration keeps
applying the same data after the application moves on.

Revision ID: c8e9f0a1b2d3
Revises: b7d8e9f0a1c2
Create Date: 2026-12-16 12:05:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8e9f0a1b2d3"
down_revision: str | None = "b7d8e9f0a1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RESOURCE = "category"

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.category` hold
#: in `en`.
ACTIONS = {
    "view": "View categories",
    "create": "Create categories",
    "update": "Update categories",
    "delete": "Delete categories",
}

#: Every grant here is at scope `all`.
GRANTS: dict[str, list[str]] = {
    "super-admin": ["view", "create", "update", "delete"],
    "admin": ["view", "create", "update", "delete"],
    "content-editor": ["view", "create", "update"],
}


def _code(action: str) -> str:
    return f"{RESOURCE}.{action}"


def upgrade() -> None:
    """Insert the permissions, then the grants; existing rows are kept."""
    connection = op.get_bind()

    for action, name in ACTIONS.items():
        connection.execute(
            sa.text("""
                INSERT INTO permissions (code, resource, action, name, is_system)
                VALUES (:code, :resource, :action, :name, true)
                ON CONFLICT (code) DO NOTHING
                """),
            {
                "code": _code(action),
                "resource": RESOURCE,
                "action": action,
                "name": name,
            },
        )

    for slug, actions in GRANTS.items():
        connection.execute(
            sa.text("""
                INSERT INTO role_permissions (role_id, permission_id, scope)
                SELECT r.id, p.id, 'all' FROM roles r JOIN permissions p ON true
                WHERE r.slug = :slug AND p.code = ANY(:codes)
                ON CONFLICT DO NOTHING
                """),
            {"slug": slug, "codes": [_code(action) for action in actions]},
        )


def downgrade() -> None:
    """Remove the permissions; their grants go with them (ON DELETE CASCADE)."""
    op.get_bind().execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": [_code(action) for action in ACTIONS]},
    )
