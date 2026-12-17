"""seed support permissions, settings and taxonomy

Adds bwin's fourteen `ticket.*` permissions and grants them as bwin does:
super-admin and admin all of them; support all but `ticket.delete`; customer
(bwin's student) `ticket.view`, `ticket.create` and `ticket.reply`, at
`own`, so a customer raises tickets and reads and answers their own.
Content-editor gets none, as bwin's content manager.

Adds the desk's four settings in the `support` group, system and not
public, with their labels in English and Bengali: the reopen window and the
attachments' size, number and types. bwin's `.zip` and `.log` are left out
of the types: an attachment's bytes are checked against its extension, and
neither can be.

Adds the **Support Ticket** category type, pinned to the id the support
module refers to, and five starting topics, each with its name in English
and Bengali, as bwin seeds its own (less its course topics). An
administrator adds more as categories of this type.

Startup would create the codes by itself and grant them to super-admin only;
giving them to other existing roles is a data migration's job. Copied, not
imported from the application, so the migration keeps applying the same data
after the application moves on.

Revision ID: 4b5c6d7e8f9a
Revises: 3a4b5c6d7e8f
Create Date: 2026-12-17 20:54:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4b5c6d7e8f9a"
down_revision: str | None = "3a4b5c6d7e8f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: English names stored on the rows: "{action} {resource}", or the code's
#: own `labels.permission.<code>.name` where that reads better.
PERMISSIONS = {
    "ticket.view": "View support tickets",
    "ticket.view_all": "View all support tickets",
    "ticket.create": "Create support tickets",
    "ticket.reply": "Reply to support tickets",
    "ticket.assign": "Assign support tickets",
    "ticket.status": "Change the status of support tickets",
    "ticket.priority": "Change the priority of support tickets",
    "ticket.category": "Change the category of support tickets",
    "ticket.escalate": "Escalate support tickets",
    "ticket.internal_note": "Write internal notes on support tickets",
    "ticket.merge": "Merge support tickets",
    "ticket.export": "Export support tickets",
    "ticket.report": "View support ticket reports",
    "ticket.delete": "Delete support tickets",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
    ("support", "all"): [code for code in PERMISSIONS if code != "ticket.delete"],
    ("customer", "own"): ["ticket.view", "ticket.create", "ticket.reply"],
}

GROUP = "support"

#: The settings, in order: key, type, value, and label and description per
#: language.
SETTINGS: list[dict] = [
    {
        "key": "support_ticket_reopen_days",
        "value_type": "integer",
        "value": "7",
        "text": {
            "en": (
                "Ticket reopen window (days)",
                "How long after a ticket is closed its requester may reopen "
                "it. 0 never allows it; a negative number removes the limit.",
            ),
            "bn": (
                "টিকিট আবার খোলার সময়সীমা (দিন)",
                "টিকিট বন্ধ হওয়ার কত দিন পর পর্যন্ত অনুরোধকারী সেটি আবার "
                "খুলতে পারবেন। ০ দিলে কখনোই নয়; ঋণাত্মক সংখ্যা দিলে কোনো সীমা "
                "থাকে না।",
            ),
        },
    },
    {
        "key": "support_ticket_max_upload_mb",
        "value_type": "integer",
        "value": "10",
        "text": {
            "en": (
                "Attachment size limit (MB)",
                "The largest file that may be attached to a support ticket.",
            ),
            "bn": (
                "সংযুক্তির আকারের সীমা (এমবি)",
                "সাপোর্ট টিকিটে সংযুক্ত করা যায় এমন সবচেয়ে বড় ফাইলের আকার।",
            ),
        },
    },
    {
        "key": "support_ticket_max_attachments",
        "value_type": "integer",
        "value": "20",
        "text": {
            "en": (
                "Attachments per ticket",
                "How many files one support ticket may hold.",
            ),
            "bn": (
                "প্রতি টিকিটে সংযুক্তি",
                "একটি সাপোর্ট টিকিটে সর্বোচ্চ কয়টি ফাইল থাকতে পারে।",
            ),
        },
    },
    {
        "key": "support_ticket_allowed_extensions",
        "value_type": "string",
        "value": ".jpg,.jpeg,.png,.webp,.gif,.pdf,.doc,.docx,.xls,.xlsx,.csv,.txt",
        "text": {
            "en": (
                "Accepted attachment types",
                "Comma-separated file extensions an attachment may have, such "
                "as .pdf. Only types whose contents can be checked are "
                "accepted: images, PDF, Office documents, CSV and plain text.",
            ),
            "bn": (
                "গ্রহণযোগ্য সংযুক্তির ধরন",
                "কমা দিয়ে আলাদা করা ফাইল এক্সটেনশন, যেমন .pdf। যেসব ধরনের "
                "বিষয়বস্তু যাচাই করা যায় শুধু সেগুলোই গ্রহণ করা হয়: ছবি, PDF, "
                "অফিস ডকুমেন্ট, CSV ও সাধারণ টেক্সট।",
            ),
        },
    },
]

#: `app.modules.support.constants.SUPPORT_CATEGORY_TYPE_ID` and `..._SLUG`.
TYPE_ID = "5b8e2f4c-9d1a-4c7e-b3f6-0a2d4e6c8b1f"
TYPE_SLUG = "support-ticket"

#: The type's name and description per language. English is also what the
#: row's own columns hold.
TYPE_TEXT = {
    "en": {
        "name": "Support Ticket",
        "description": (
            "The topics a support ticket is filed under - technical "
            "problems, payments, the account. A ticket may be filed under "
            "one category of this type."
        ),
    },
    "bn": {
        "name": "সাপোর্ট টিকিট",
        "description": (
            "সাপোর্ট টিকিট যে বিষয়ের অধীনে রাখা হয় - কারিগরি সমস্যা, পেমেন্ট, "
            "অ্যাকাউন্ট। একটি টিকিট এই ধরনের একটি ক্যাটাগরির অধীনে রাখা যায়।"
        ),
    },
}

#: `labels.category_type.<slug, hyphens as underscores>.`
TYPE_LABEL_PREFIX = "labels.category_type.support_ticket."

#: The starting topics: slug, then the name per language.
CATEGORIES: list[tuple[str, dict[str, str]]] = [
    ("technical-issue", {"en": "Technical Issue", "bn": "কারিগরি সমস্যা"}),
    ("website-issue", {"en": "Website Issue", "bn": "ওয়েবসাইটের সমস্যা"}),
    ("account-issue", {"en": "Account Issue", "bn": "অ্যাকাউন্টের সমস্যা"}),
    ("payment-issue", {"en": "Payment Issue", "bn": "পেমেন্টের সমস্যা"}),
    ("general-inquiry", {"en": "General Inquiry", "bn": "সাধারণ জিজ্ঞাসা"}),
]


def _setting_prefix(key: str) -> str:
    """`app.modules.settings.constants.setting_label_prefix`."""
    return f"labels.setting.{key}."


def _category_prefix(slug: str) -> str:
    """`app.modules.categories.labels.category_label_key`, less the field."""
    return f"labels.category.{slug.replace('-', '_')}."


def _label(connection: sa.Connection, key: str, language: str, value: str) -> None:
    connection.execute(
        sa.text("""
            INSERT INTO translations (key, namespace, language, value)
            VALUES (:key, 'labels', :language, :value)
            ON CONFLICT (key, language) DO NOTHING
            """),
        {"key": key, "language": language, "value": value},
    )


def upgrade() -> None:
    """Insert the permissions and grants, the settings, and the taxonomy,
    each with its labels.

    Existing rows - a permission, a grant, a setting, a label, a category -
    are kept. A category whose slug is already taken is skipped, labels and
    all.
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
            prefix = _setting_prefix(setting["key"])
            _label(connection, f"{prefix}label", language, label)
            _label(connection, f"{prefix}description", language, description)

    english = TYPE_TEXT["en"]
    connection.execute(
        sa.text("""
            INSERT INTO category_types (id, name, slug, description, status)
            VALUES (:id, :name, :slug, :description, 'active')
            ON CONFLICT DO NOTHING
            """),
        {
            "id": TYPE_ID,
            "name": english["name"],
            "slug": TYPE_SLUG,
            "description": english["description"],
        },
    )
    for language, fields in TYPE_TEXT.items():
        for field, value in fields.items():
            _label(connection, f"{TYPE_LABEL_PREFIX}{field}", language, value)

    # The type as this database has it: by the pinned id, else by its slug.
    type_id = connection.execute(
        sa.text("""
            SELECT id FROM category_types
            WHERE id = :id OR slug = :slug
            ORDER BY (id = :id) DESC
            LIMIT 1
            """),
        {"id": TYPE_ID, "slug": TYPE_SLUG},
    ).scalar_one()

    for position, (slug, names) in enumerate(CATEGORIES):
        added = connection.execute(
            sa.text("""
                INSERT INTO categories (
                    name, slug, category_type_id, sort_order, status
                )
                VALUES (:name, :slug, :type_id, :sort_order, 'active')
                ON CONFLICT DO NOTHING
                RETURNING id
                """),
            {
                "name": names["en"],
                "slug": slug,
                "type_id": type_id,
                "sort_order": position,
            },
        ).first()
        if added is None:
            continue
        for language, name in names.items():
            _label(connection, f"{_category_prefix(slug)}name", language, name)


def downgrade() -> None:
    """Remove the permissions, the settings, and the taxonomy where unused.

    Grants go with their permissions (ON DELETE CASCADE). A starting topic
    goes unless a ticket was filed under it or it has subcategories; the
    type goes once nothing is filed under it. What stays keeps its labels.
    """
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )

    keys = [setting["key"] for setting in SETTINGS]
    connection.execute(
        sa.text("DELETE FROM settings WHERE key = ANY(:keys)"), {"keys": keys}
    )
    for key in keys:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": _setting_prefix(key)},
        )

    removed = (
        connection.execute(
            sa.text("""
            DELETE FROM categories c
            WHERE c.category_type_id = :type_id
              AND c.slug = ANY(:slugs)
              AND NOT EXISTS (
                  SELECT 1 FROM support_tickets t WHERE t.category_id = c.id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM categories child
                  WHERE child.parent_category_id = c.id
              )
            RETURNING c.slug
            """),
            {"type_id": TYPE_ID, "slugs": [slug for slug, _ in CATEGORIES]},
        )
        .scalars()
        .all()
    )
    for slug in removed:
        connection.execute(
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": _category_prefix(slug)},
        )

    gone = connection.execute(
        sa.text("""
            DELETE FROM category_types t
            WHERE t.id = :id AND NOT EXISTS (
                SELECT 1 FROM categories c WHERE c.category_type_id = t.id
            )
            RETURNING t.id
            """),
        {"id": TYPE_ID},
    ).all()
    if gone:
        connection.execute(
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": TYPE_LABEL_PREFIX},
        )
