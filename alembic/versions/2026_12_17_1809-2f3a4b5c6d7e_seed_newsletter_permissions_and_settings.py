"""seed newsletter permissions and settings

Adds the `subscription.*` permissions, granted as bwin grants them:
super-admin and admin get all four, content-editor too (bwin's content
manager runs the newsletter), and support reads the list (`view`), to look
an address up when somebody asks.

Adds the four settings the newsletter reads, in a new `newsletter` group:
the website's confirmation and unsubscribe pages (bwin's two settings), and
the signup's rate limit, five per connection in fifteen minutes, as the
contact form's. They are system settings (cleared, never deleted) and not
public. Their labels and descriptions are seeded in English and Bengali. A
row that exists already is left alone.

Copied, not imported from the application, so the migration keeps applying
the same data after the application moves on.

Revision ID: 2f3a4b5c6d7e
Revises: 1e2f3a4b5c6d
Create Date: 2026-12-17 18:09:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2f3a4b5c6d7e"
down_revision: str | None = "1e2f3a4b5c6d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "subscription.view": "View newsletter subscriptions",
    "subscription.create": "Create newsletter subscriptions",
    "subscription.update": "Update newsletter subscriptions",
    "subscription.delete": "Delete newsletter subscriptions",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("content-editor", "all"): list(PERMISSIONS),
    ("support", "all"): ["subscription.view"],
}

GROUP = "newsletter"

#: The settings, in order: key, type, value, and label and description per
#: language.
SETTINGS: list[dict] = [
    {
        "key": "newsletter_confirm_path",
        "value_type": "url",
        "value": "/newsletter/confirm",
        "text": {
            "en": (
                "Confirmation page",
                "The website page a newsletter confirmation link opens: a "
                "path, or a full address. The link's token is added as "
                "?token=, for the page to send on to the API.",
            ),
            "bn": (
                "নিশ্চিতকরণ পেজ",
                "নিউজলেটারের নিশ্চিতকরণ লিংক ওয়েবসাইটের যে পেজ খোলে: একটি "
                "পাথ বা পূর্ণ ঠিকানা। লিংকের টোকেন ?token= হিসেবে যোগ হয়, যা "
                "পেজটি API-তে পাঠায়।",
            ),
        },
    },
    {
        "key": "newsletter_unsubscribe_path",
        "value_type": "url",
        "value": "/newsletter/unsubscribe",
        "text": {
            "en": (
                "Unsubscribe page",
                "The website page the unsubscribe link in every newsletter "
                "opens: a path, or a full address. The token is added as "
                "?token=.",
            ),
            "bn": (
                "আনসাবস্ক্রাইব পেজ",
                "প্রতিটি নিউজলেটারের আনসাবস্ক্রাইব লিংক ওয়েবসাইটের যে পেজ "
                "খোলে: একটি পাথ বা পূর্ণ ঠিকানা। টোকেন ?token= হিসেবে যোগ হয়।",
            ),
        },
    },
    {
        "key": "newsletter_rate_limit_max",
        "value_type": "integer",
        "value": "5",
        "text": {
            "en": (
                "Signups allowed per visitor",
                "How many newsletter signups one connection (IP address) may "
                "make within the window below. 0 turns the limit off.",
            ),
            "bn": (
                "প্রতি দর্শকের জন্য অনুমোদিত সাইন-আপ",
                "নিচের সময়সীমার মধ্যে একটি সংযোগ (আইপি ঠিকানা) থেকে কতবার "
                "নিউজলেটারে সাইন-আপ করা যাবে। ০ দিলে সীমা বন্ধ থাকে।",
            ),
        },
    },
    {
        "key": "newsletter_rate_limit_window_minutes",
        "value_type": "integer",
        "value": "15",
        "text": {
            "en": (
                "Signup limit window (minutes)",
                "How long the number of signups above is counted over.",
            ),
            "bn": (
                "সাইন-আপ সীমার সময়সীমা (মিনিট)",
                "উপরের সাইন-আপের সংখ্যা কত সময় ধরে গোনা হয়।",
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
