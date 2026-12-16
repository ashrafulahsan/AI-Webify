"""seed menu taxonomy and permissions

Adds the **Menu Category** category type, which the menus module files its
items under - one category per navigation: the main bar, the footer, a
sidebar. It is pinned to the id the module refers to, with its name and
description in English and Bengali. No navigations are seeded: an
administrator makes them as categories of this type.

Adds the `menu.*` permissions too, and grants them: super-admin and admin
get all four, content-editor all but `menu.delete`, as for categories.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from the application, so the migration keeps applying the same data
after the application moves on.

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-16 14:05:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3c4d5e6f7a8"
down_revision: str | None = "a2b3c4d5e6f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: `app.modules.menus.constants.MENU_CATEGORY_TYPE_ID` and `..._SLUG`.
MENU_TYPE_ID = "ae340508-652a-414a-b5b9-2daf24a728d8"
MENU_TYPE_SLUG = "menu-type"

#: The type's name and description per language. English is also what the
#: row's own columns hold.
MENU_TYPE_TEXT = {
    "en": {
        "name": "Menu Category",
        "description": (
            "Which navigation a menu item belongs to - the main bar, the "
            "footer, a sidebar. One category per navigation."
        ),
    },
    "bn": {
        "name": "মেনু ক্যাটাগরি",
        "description": (
            "মেনু আইটেম কোন নেভিগেশনের অংশ - প্রধান বার, ফুটার, সাইডবার। "
            "প্রতিটি নেভিগেশনের জন্য একটি ক্যাটাগরি।"
        ),
    },
}

#: `labels.category_type.<slug, hyphens as underscores>.`
LABEL_PREFIX = "labels.category_type.menu_type."

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "menu.view": "View menus",
    "menu.create": "Create menus",
    "menu.update": "Update menus",
    "menu.delete": "Delete menus",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): ["menu.view", "menu.create", "menu.update"],
}


def upgrade() -> None:
    """Insert the taxonomy and its labels, then the permissions and grants.

    Existing rows are kept. `DO NOTHING` on any conflict rather than on the
    id alone: a database that already has this taxonomy under another id,
    or a type of the same name, keeps what it has - the module looks the
    type up by id and then by slug.
    """
    connection = op.get_bind()

    english = MENU_TYPE_TEXT["en"]
    connection.execute(
        sa.text("""
            INSERT INTO category_types (id, name, slug, description, status)
            VALUES (:id, :name, :slug, :description, 'active')
            ON CONFLICT DO NOTHING
            """),
        {
            "id": MENU_TYPE_ID,
            "name": english["name"],
            "slug": MENU_TYPE_SLUG,
            "description": english["description"],
        },
    )

    for language, fields in MENU_TYPE_TEXT.items():
        for field, value in fields.items():
            connection.execute(
                sa.text("""
                    INSERT INTO translations (key, namespace, language, value)
                    VALUES (:key, 'labels', :language, :value)
                    ON CONFLICT (key, language) DO NOTHING
                    """),
                {"key": f"{LABEL_PREFIX}{field}", "language": language, "value": value},
            )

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
    """Remove the permissions, and the taxonomy if no category uses it.

    Grants go with their permissions (ON DELETE CASCADE). A taxonomy that
    still holds navigations, live or deleted, stays: removing it would take
    an administrator's work with it.
    """
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )

    removed = connection.execute(
        sa.text("""
            DELETE FROM category_types t
            WHERE t.id = :id AND NOT EXISTS (
                SELECT 1 FROM categories c WHERE c.category_type_id = t.id
            )
            RETURNING t.id
            """),
        {"id": MENU_TYPE_ID},
    ).all()
    if removed:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": LABEL_PREFIX},
        )
