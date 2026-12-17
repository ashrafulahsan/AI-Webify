"""seed announcement permissions

Adds the `announcement.*` permissions, granted as bwin grants them:
super-admin, admin and content-editor (bwin's content manager) get all
four, and support reads them (`view`), as bwin's editor does, so it can
answer about what the website shows. Reading the active announcements on the
website needs no account.

Copied, not imported from the application, so the migration keeps applying
the same data after the application moves on.

Revision ID: 6d7e8f9a0b1c
Revises: 5c6d7e8f9a0b
Create Date: 2026-12-17 22:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6d7e8f9a0b1c"
down_revision: str | None = "5c6d7e8f9a0b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "announcement.view": "View announcements",
    "announcement.create": "Create announcements",
    "announcement.update": "Update announcements",
    "announcement.delete": "Delete announcements",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): list(PERMISSIONS),
    ("support", "all"): ["announcement.view"],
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
