"""seed contact inquiry permissions and settings

Adds the `inquiry.*` permissions, granted as bwin grants them: super-admin
and admin get all three, support reads and handles inquiries
(`view`, `update`), and content-editor reads them (`view`), as bwin's
content manager does. There is no `create` - only the public form makes an
inquiry - and bwin's unused `inquiry.export` is left out.

Adds the two settings the public form's rate limit reads, in a new
`contact_form` group: five submissions per address in fifteen minutes, as
in bwin. They are system settings (cleared, never deleted) and not public:
the website has no use for them. Their labels and descriptions are seeded
in English and Bengali. A row that exists already is left alone.

Copied, not imported from the application, so the migration keeps applying
the same data after the application moves on.

Revision ID: 8b9c0d1e2f3a
Revises: 7a8b9c0d1e2f
Create Date: 2026-12-17 16:29:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8b9c0d1e2f3a"
down_revision: str | None = "7a8b9c0d1e2f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "inquiry.view": "View contact inquiries",
    "inquiry.update": "Update contact inquiries",
    "inquiry.delete": "Delete contact inquiries",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("support", "all"): ["inquiry.view", "inquiry.update"],
    ("content-editor", "all"): ["inquiry.view"],
}

GROUP = "contact_form"

#: The settings, in order: key, type, value, and label and description per
#: language.
SETTINGS: list[dict] = [
    {
        "key": "contact_inquiry_rate_limit_max",
        "value_type": "integer",
        "value": "5",
        "text": {
            "en": (
                "Submissions allowed per visitor",
                "How many messages one address may send through the contact "
                "forms within the window below. 0 turns the limit off.",
            ),
            "bn": (
                "প্রতি দর্শকের জন্য অনুমোদিত জমা",
                "নিচের সময়সীমার মধ্যে একটি ঠিকানা থেকে যোগাযোগ ফর্মে কতগুলো "
                "বার্তা পাঠানো যাবে। ০ দিলে সীমা বন্ধ থাকে।",
            ),
        },
    },
    {
        "key": "contact_inquiry_rate_limit_window_minutes",
        "value_type": "integer",
        "value": "15",
        "text": {
            "en": (
                "Submission limit window (minutes)",
                "How long the number of submissions above is counted over.",
            ),
            "bn": (
                "জমার সীমার সময়সীমা (মিনিট)",
                "উপরের জমার সংখ্যা কত সময় ধরে গোনা হয়।",
            ),
        },
    },
]


def _prefix(key: str) -> str:
    """`app.modules.settings.constants.setting_label_prefix`."""
    return f"labels.setting.{key}."


def upgrade() -> None:
    """Insert the permissions and grants, then the settings and their labels.

    Existing rows - a permission, a grant, a setting, a label - are kept.
    """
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

    for position, setting in enumerate(SETTINGS):
        label, description = setting["text"]["en"]
        connection.execute(
            sa.text("""
                INSERT INTO settings (
                    key, value, value_type, "group", sort_order, label,
                    description, is_secret, is_system, is_public,
                    is_translatable
                )
                VALUES (
                    :key, :value, :value_type, :group, :sort_order, :label,
                    :description, false, true, false, false
                )
                ON CONFLICT (key) DO NOTHING
                """),
            {
                "key": setting["key"],
                "value": setting["value"],
                "value_type": setting["value_type"],
                "group": GROUP,
                "sort_order": position,
                "label": label,
                "description": description,
            },
        )

        for language, (label, description) in setting["text"].items():
            for field, value in (("label", label), ("description", description)):
                connection.execute(
                    sa.text("""
                        INSERT INTO translations (key, namespace, language, value)
                        VALUES (:key, 'labels', :language, :value)
                        ON CONFLICT (key, language) DO NOTHING
                        """),
                    {
                        "key": f"{_prefix(setting['key'])}{field}",
                        "language": language,
                        "value": value,
                    },
                )


def downgrade() -> None:
    """Remove the settings with their labels, and the permissions.

    Grants go with their permissions (ON DELETE CASCADE).
    """
    connection = op.get_bind()
    keys = [setting["key"] for setting in SETTINGS]
    connection.execute(
        sa.text("DELETE FROM settings WHERE key = ANY(:keys)"), {"keys": keys}
    )
    for key in keys:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": _prefix(key)},
        )
    connection.execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )
