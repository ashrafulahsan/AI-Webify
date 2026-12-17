"""seed notification permissions

Adds the `notification.*` permissions, granted as bwin grants them:
super-admin and admin get all four, and support reads them (`view`), so it
can answer for what was announced. Content-editor gets none. bwin's
`notification.send`, which no route used, is left out; reading one's own
notifications needs only an account.

Copied, not imported from the application, so the migration keeps applying
the same data after the application moves on.

Revision ID: 0d1e2f3a4b5c
Revises: 9c0d1e2f3a4b
Create Date: 2026-12-17 17:14:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0d1e2f3a4b5c"
down_revision: str | None = "9c0d1e2f3a4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "notification.view": "View notifications",
    "notification.create": "Create notifications",
    "notification.update": "Update notifications",
    "notification.delete": "Delete notifications",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("support", "all"): ["notification.view"],
}


def upgrade() -> None:
    """Insert the permissions and grants; existing rows are kept."""
    connection = op.get_bind()

    for code, name in PERMISSIONS.items():
        resource, _, action = code.partition(".")
        connection.execute(
            sa.text("""
                INSERT INTO permissions (code, resource, action, name, is_system)
                VALUES (:code, :resource, :action, :name, true)
                ON CONFLICT (code) DO NOTHING
                """),
            {"code": code, "resource": resource, "action": action, "name": name},
        )

    for (slug, scope), codes in GRANTS.items():
        connection.execute(
            sa.text("""
                INSERT INTO role_permissions (role_id, permission_id, scope)
                SELECT r.id, p.id, :scope FROM roles r JOIN permissions p ON true
                WHERE r.slug = :slug AND p.code = ANY(:codes)
                ON CONFLICT DO NOTHING
                """),
            {"slug": slug, "scope": scope, "codes": codes},
        )


def downgrade() -> None:
    """Remove the permissions; grants go with them (ON DELETE CASCADE)."""
    op.get_bind().execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )
