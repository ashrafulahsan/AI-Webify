"""seed list taxonomy and permissions

Adds the **List Category** category type, which the lists module files its
fields and items under - one category per list: an FAQ, a team, a set of
testimonials. It is pinned to the id the module refers to (the one bwin's
database gives its `list-type`), with its name and description in English
and Bengali. No lists are seeded: an administrator makes them as categories
of this type.

Adds the `list.*` (items) and `list_field.*` (a list's form) permissions
too, and grants them: super-admin and admin get all eight; content-editor
fills lists in - `list.view`, `list.create`, `list.update` - and may read the
forms (`list_field.view`), but neither deletes nor designs them, as in bwin.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from the application, so the migration keeps applying the same data
after the application moves on.

Revision ID: 2b3c4d5e6f7a
Revises: 1a2b3c4d5e6f
Create Date: 2026-12-17 10:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2b3c4d5e6f7a"
down_revision: str | None = "1a2b3c4d5e6f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: `app.modules.lists.constants.LIST_CATEGORY_TYPE_ID` and `..._SLUG`.
LIST_TYPE_ID = "b647dcef-e40f-41aa-b77d-c24da36d9113"
LIST_TYPE_SLUG = "list-type"

#: The type's name and description per language. English is also what the
#: row's own columns hold.
LIST_TYPE_TEXT = {
    "en": {
        "name": "List Category",
        "description": (
            "Which list a field or an item belongs to - an FAQ, a team, a set "
            "of testimonials. One category per list."
        ),
    },
    "bn": {
        "name": "তালিকা ক্যাটাগরি",
        "description": (
            "কোনো ফিল্ড বা আইটেম কোন তালিকার অংশ - প্রশ্নোত্তর, টিম, "
            "প্রশংসাপত্র। প্রতিটি তালিকার জন্য একটি ক্যাটাগরি।"
        ),
    },
}

#: `labels.category_type.<slug, hyphens as underscores>.`
LABEL_PREFIX = "labels.category_type.list_type."

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "list.view": "View list items",
    "list.create": "Create list items",
    "list.update": "Update list items",
    "list.delete": "Delete list items",
    "list_field.view": "View list fields",
    "list_field.create": "Create list fields",
    "list_field.update": "Update list fields",
    "list_field.delete": "Delete list fields",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): [
        "list.view",
        "list.create",
        "list.update",
        "list_field.view",
    ],
}


def upgrade() -> None:
    """Insert the taxonomy and its labels, then the permissions and grants.

    Existing rows are kept. `DO NOTHING` on any conflict rather than on the
    id alone: a database that already has this taxonomy under another id
    keeps what it has - the module looks the type up by id and then by slug.
    """
    connection = op.get_bind()

    english = LIST_TYPE_TEXT["en"]
    connection.execute(
        sa.text("""
            INSERT INTO category_types (id, name, slug, description, status)
            VALUES (:id, :name, :slug, :description, 'active')
            ON CONFLICT DO NOTHING
            """),
        {
            "id": LIST_TYPE_ID,
            "name": english["name"],
            "slug": LIST_TYPE_SLUG,
            "description": english["description"],
        },
    )

    for language, fields in LIST_TYPE_TEXT.items():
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
    still holds lists, live or deleted, stays: removing it would take an
    administrator's work with it.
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
        {"id": LIST_TYPE_ID},
    ).all()
    if removed:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": LABEL_PREFIX},
        )
