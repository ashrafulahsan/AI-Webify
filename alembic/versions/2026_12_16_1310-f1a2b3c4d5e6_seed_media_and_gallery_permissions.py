"""seed media and gallery permissions and grants

Adds the `media.*` and `gallery.*` permissions and grants them to the roles
that manage content, on databases seeded before the media library existed.
A new database gets the same result: the permissions are created here, and
startup finds nothing left to add.

The content editor's `media.delete` is granted at scope `own`: they may move
to the trash, and delete for good, only the files they uploaded.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from `app.modules.permissions.constants`, so the migration keeps
applying the same data after the application moves on.

Revision ID: f1a2b3c4d5e6
Revises: e0f1a2b3c4d5
Create Date: 2026-12-16 13:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "e0f1a2b3c4d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "media.view": "View media",
    "media.create": "Create media",
    "media.update": "Update media",
    "media.delete": "Delete media",
    "gallery.view": "View galleries",
    "gallery.create": "Create galleries",
    "gallery.update": "Update galleries",
    "gallery.delete": "Delete galleries",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): [
        "media.view",
        "media.create",
        "media.update",
        "gallery.view",
        "gallery.create",
        "gallery.update",
    ],
    ("content-editor", "own"): ["media.delete"],
}


def upgrade() -> None:
    """Insert the permissions, then the grants; existing rows are kept."""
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
    """Remove the permissions; their grants go with them (ON DELETE CASCADE)."""
    op.get_bind().execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )
