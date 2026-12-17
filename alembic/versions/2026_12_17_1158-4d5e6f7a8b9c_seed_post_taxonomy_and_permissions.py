"""seed post taxonomy and permissions

Adds the **Post Category** category type, which every post is filed under -
news, guides, announcements. It is pinned to the id the posts module refers
to, with its name and description in English and Bengali. No categories are
seeded: an administrator makes them as categories of this type.

Adds the `post.*` permissions, `publish` among them, and `post_comment.*`
(moderation; writing a comment needs only an account), and grants them:
super-admin and admin get all eight; content-editor writes posts -
`post.view`, `post.create`, `post.update` - and moderates comments -
`post_comment.view`, `post_comment.update` - but neither publishes nor
deletes, as in bwin, where whoever writes need not be whoever decides what
goes live.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from the application, so the migration keeps applying the same data
after the application moves on.

Revision ID: 4d5e6f7a8b9c
Revises: 3c4d5e6f7a8b
Create Date: 2026-12-17 11:58:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4d5e6f7a8b9c"
down_revision: str | None = "3c4d5e6f7a8b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: `app.modules.posts.constants.POST_CATEGORY_TYPE_ID` and `..._SLUG`.
POST_TYPE_ID = "e5dc421e-58fa-42ff-8f86-9de088e9797e"
POST_TYPE_SLUG = "post-category"

#: The type's name and description per language. English is also what the
#: row's own columns hold.
POST_TYPE_TEXT = {
    "en": {
        "name": "Post Category",
        "description": (
            "Where a post is filed - news, guides, announcements. Every post "
            "belongs to one category of this type."
        ),
    },
    "bn": {
        "name": "পোস্ট ক্যাটাগরি",
        "description": (
            "পোস্ট কোথায় রাখা হয় - খবর, গাইড, ঘোষণা। প্রতিটি পোস্ট এই "
            "ধরনের একটি ক্যাটাগরির অংশ।"
        ),
    },
}

#: `labels.category_type.<slug, hyphens as underscores>.`
LABEL_PREFIX = "labels.category_type.post_category."

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "post.view": "View posts",
    "post.create": "Create posts",
    "post.update": "Update posts",
    "post.delete": "Delete posts",
    "post.publish": "Publish posts",
    "post_comment.view": "View post comments",
    "post_comment.update": "Update post comments",
    "post_comment.delete": "Delete post comments",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): [
        "post.view",
        "post.create",
        "post.update",
        "post_comment.view",
        "post_comment.update",
    ],
}


def upgrade() -> None:
    """Insert the taxonomy and its labels, then the permissions and grants.

    Existing rows are kept. `DO NOTHING` on any conflict rather than on the
    id alone: a database that already has this taxonomy under another id
    keeps what it has - the module looks the type up by id and then by slug.
    """
    connection = op.get_bind()

    english = POST_TYPE_TEXT["en"]
    connection.execute(
        sa.text("""
            INSERT INTO category_types (id, name, slug, description, status)
            VALUES (:id, :name, :slug, :description, 'active')
            ON CONFLICT DO NOTHING
            """),
        {
            "id": POST_TYPE_ID,
            "name": english["name"],
            "slug": POST_TYPE_SLUG,
            "description": english["description"],
        },
    )

    for language, fields in POST_TYPE_TEXT.items():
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
    still holds categories, live or deleted, stays: removing it would take an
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
        {"id": POST_TYPE_ID},
    ).all()
    if removed:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": LABEL_PREFIX},
        )
