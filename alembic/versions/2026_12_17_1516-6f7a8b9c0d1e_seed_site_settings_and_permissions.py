"""seed site settings and permissions

Adds the settings a personal website commonly reads, with working values,
in seven groups: general (name, tagline, description, address, logo,
favicon, time zone, posts per page, maintenance mode), contact, social links,
header, footer, search & analytics, and appearance. Each is a system setting
(it can be cleared, not deleted) and public, since the website reads every
one of them. Their labels and descriptions are seeded in English and
Bengali, and so are the values of the translatable ones. The images and
navigations start empty: they name a library file or a menu category, and
there are none yet. A row that exists already is left alone.

Adds the `setting.*` permissions and grants them to super-admin and admin,
as bwin does. Content-editor gets none: the site's settings are an
administrator's.

Copied, not imported from the application, so the migration keeps applying
the same data after the application moves on.

Revision ID: 6f7a8b9c0d1e
Revises: 5e6f7a8b9c0d
Create Date: 2026-12-17 15:16:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6f7a8b9c0d1e"
down_revision: str | None = "5e6f7a8b9c0d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _setting(
    key: str,
    value_type: str,
    value: str | None,
    en: tuple[str, str],
    bn: tuple[str, str],
    *,
    bn_value: str | None = None,
) -> dict:
    """One setting: its type and value, and its label and description per
    language. A `bn_value` makes the value translatable."""
    return {
        "key": key,
        "value_type": value_type,
        "value": value,
        "text": {"en": en, "bn": bn},
        "bn_value": bn_value,
    }


#: `group` -> its settings, in order.
SETTINGS: dict[str, list[dict]] = {
    "general": [
        _setting(
            "site_name",
            "string",
            "My Website",
            (
                "Site name",
                "The website's name, shown in the browser tab, the header and "
                "search results.",
            ),
            (
                "সাইটের নাম",
                "ওয়েবসাইটের নাম, যা ব্রাউজারের ট্যাবে, হেডারে এবং সার্চের "
                "ফলাফলে দেখা যায়।",
            ),
            bn_value="আমার ওয়েবসাইট",
        ),
        _setting(
            "site_tagline",
            "string",
            "Ideas, work and stories",
            (
                "Tagline",
                "A short line that sums the website up, shown under its name.",
            ),
            (
                "ট্যাগলাইন",
                "ওয়েবসাইটের সারকথা বলা একটি ছোট লাইন, নামের নিচে দেখা যায়।",
            ),
            bn_value="ভাবনা, কাজ আর গল্প",
        ),
        _setting(
            "site_description",
            "text",
            "Welcome to my personal website: my work, my writing and how to "
            "reach me.",
            (
                "Site description",
                "A sentence or two about the website. Search engines and social "
                "networks show it when a page has no description of its own.",
            ),
            (
                "সাইটের বিবরণ",
                "ওয়েবসাইট সম্পর্কে এক-দুই বাক্য। কোনো পেজের নিজের বিবরণ না "
                "থাকলে সার্চ ইঞ্জিন ও সোশ্যাল নেটওয়ার্ক এটি দেখায়।",
            ),
            bn_value="আমার ব্যক্তিগত ওয়েবসাইটে স্বাগতম: আমার কাজ, লেখা এবং "
            "আমার সাথে যোগাযোগের উপায়।",
        ),
        _setting(
            "site_url",
            "url",
            "http://localhost:3000",
            (
                "Website address",
                "The website's public address, used to build full links in "
                "sitemaps and shared posts.",
            ),
            (
                "ওয়েবসাইটের ঠিকানা",
                "ওয়েবসাইটের পাবলিক ঠিকানা, সাইটম্যাপ ও শেয়ার করা পোস্টে পূর্ণ "
                "লিংক তৈরিতে ব্যবহৃত হয়।",
            ),
        ),
        _setting(
            "logo",
            "image",
            None,
            (
                "Logo",
                "The website's logo, shown in the header. Choose or upload an "
                "image in the media library.",
            ),
            (
                "লোগো",
                "ওয়েবসাইটের লোগো, হেডারে দেখা যায়। মিডিয়া লাইব্রেরি থেকে একটি "
                "ছবি বেছে নিন বা আপলোড করুন।",
            ),
        ),
        _setting(
            "favicon",
            "image",
            None,
            (
                "Favicon",
                "The small icon in the browser tab and bookmarks: a square PNG, "
                "at least 48×48 pixels.",
            ),
            (
                "ফেভিকন",
                "ব্রাউজারের ট্যাব ও বুকমার্কে দেখানো ছোট আইকন: অন্তত ৪৮×৪৮ "
                "পিক্সেলের একটি বর্গাকার PNG।",
            ),
        ),
        _setting(
            "timezone",
            "string",
            "Asia/Dhaka",
            (
                "Time zone",
                "The time zone dates and times are shown in, as a tz database "
                "name such as Asia/Dhaka or Europe/London.",
            ),
            (
                "টাইম জোন",
                "যে টাইম জোনে তারিখ ও সময় দেখানো হয়, tz ডেটাবেসের নামে, যেমন "
                "Asia/Dhaka বা Europe/London।",
            ),
        ),
        _setting(
            "posts_per_page",
            "integer",
            "10",
            (
                "Posts per page",
                "How many posts a listing shows before it moves on to the next "
                "page.",
            ),
            (
                "প্রতি পেজে পোস্ট",
                "পরের পেজে যাওয়ার আগে একটি তালিকায় কতগুলো পোস্ট দেখানো হয়।",
            ),
        ),
        _setting(
            "maintenance_mode",
            "boolean",
            "false",
            (
                "Maintenance mode",
                "While on, visitors see the maintenance message instead of the "
                "website.",
            ),
            (
                "রক্ষণাবেক্ষণ মোড",
                "চালু থাকলে দর্শকরা ওয়েবসাইটের বদলে রক্ষণাবেক্ষণের বার্তা " "দেখেন।",
            ),
        ),
        _setting(
            "maintenance_message",
            "text",
            "The website is being updated. Please check back soon.",
            (
                "Maintenance message",
                "What visitors see while maintenance mode is on.",
            ),
            (
                "রক্ষণাবেক্ষণের বার্তা",
                "রক্ষণাবেক্ষণ মোড চালু থাকার সময় দর্শকরা যা দেখেন।",
            ),
            bn_value="ওয়েবসাইটটি হালনাগাদ করা হচ্ছে। একটু পরে আবার দেখুন।",
        ),
    ],
    "contact": [
        _setting(
            "contact_email",
            "email",
            "hello@example.com",
            (
                "Email address",
                "Where visitors can write to you; shown on the contact page and "
                "in the footer.",
            ),
            (
                "ইমেইল ঠিকানা",
                "দর্শকরা যেখানে আপনাকে লিখতে পারেন; যোগাযোগ পেজে ও ফুটারে দেখা "
                "যায়।",
            ),
        ),
        _setting(
            "contact_phone",
            "string",
            "+1 202 555 0100",
            (
                "Phone number",
                "Shown as written; include the country code.",
            ),
            (
                "ফোন নম্বর",
                "যেমন লেখা হয় তেমনই দেখায়; দেশের কোডসহ লিখুন।",
            ),
        ),
        _setting(
            "contact_address",
            "text",
            "123 Example Street, Dhaka 1000, Bangladesh",
            (
                "Address",
                "A postal address, or the area you work in, shown on the contact "
                "page.",
            ),
            (
                "ঠিকানা",
                "ডাক ঠিকানা, বা যে এলাকায় কাজ করেন, যোগাযোগ পেজে দেখা যায়।",
            ),
            bn_value="১২৩ উদাহরণ সড়ক, ঢাকা ১০০০, বাংলাদেশ",
        ),
        _setting(
            "office_hours",
            "string",
            "Sunday to Thursday, 9 am to 6 pm",
            (
                "Opening hours",
                "When you can be reached.",
            ),
            (
                "কাজের সময়",
                "কখন আপনাকে পাওয়া যায়।",
            ),
            bn_value="রবিবার থেকে বৃহস্পতিবার, সকাল ৯টা থেকে সন্ধ্যা ৬টা",
        ),
        _setting(
            "map_embed_url",
            "url",
            None,
            (
                "Map link",
                "From Google Maps: Share, then Embed a map; paste the address "
                'inside src="...". Leave blank for no map.',
            ),
            (
                "ম্যাপের লিংক",
                'গুগল ম্যাপস থেকে: Share, তারপর Embed a map; src="..." এর '
                "ভেতরের ঠিকানাটি দিন। ম্যাপ না চাইলে খালি রাখুন।",
            ),
        ),
    ],
    "social": [
        _setting(
            key,
            "url",
            url,
            (name, f"Link to your {name} profile. Leave blank to hide its icon."),
            (
                bn_name,
                f"আপনার {bn_name} প্রোফাইলের লিংক। আইকন লুকাতে খালি রাখুন।",
            ),
        )
        for key, url, name, bn_name in (
            ("facebook_url", "https://www.facebook.com/", "Facebook", "ফেসবুক"),
            ("x_url", "https://x.com/", "X", "এক্স"),
            ("linkedin_url", "https://www.linkedin.com/", "LinkedIn", "লিংকডইন"),
            (
                "instagram_url",
                "https://www.instagram.com/",
                "Instagram",
                "ইনস্টাগ্রাম",
            ),
            ("youtube_url", "https://www.youtube.com/", "YouTube", "ইউটিউব"),
            ("github_url", "https://github.com/", "GitHub", "গিটহাব"),
        )
    ],
    "header": [
        _setting(
            "header_menu",
            "menu",
            None,
            (
                "Header navigation",
                "The navigation shown in the header: the slug of a Menu "
                "Category category.",
            ),
            (
                "হেডারের নেভিগেশন",
                "হেডারে দেখানো নেভিগেশন: মেনু ক্যাটাগরির একটি ক্যাটাগরির স্লাগ।",
            ),
        ),
        _setting(
            "header_button_label",
            "string",
            "Contact me",
            (
                "Header button text",
                "The call-to-action button at the end of the header. Leave "
                "blank to hide it.",
            ),
            (
                "হেডার বাটনের লেখা",
                "হেডারের শেষে কল-টু-অ্যাকশন বাটন। লুকাতে খালি রাখুন।",
            ),
            bn_value="যোগাযোগ করুন",
        ),
        _setting(
            "header_button_link",
            "url",
            "/contact",
            (
                "Header button link",
                "Where the button leads: a page of this website, such as "
                "/contact, or a full address.",
            ),
            (
                "হেডার বাটনের লিংক",
                "বাটনটি যেখানে নিয়ে যায়: এই ওয়েবসাইটের একটি পেজ, যেমন "
                "/contact, বা একটি পূর্ণ ঠিকানা।",
            ),
        ),
        _setting(
            "sticky_header",
            "boolean",
            "true",
            (
                "Sticky header",
                "Keep the header at the top of the screen while visitors " "scroll.",
            ),
            (
                "স্থির হেডার",
                "দর্শকরা স্ক্রল করার সময় হেডারকে স্ক্রিনের ওপরে রাখা।",
            ),
        ),
    ],
    "footer": [
        _setting(
            "footer_about",
            "text",
            "Thanks for stopping by. Have a look around, and get in touch any " "time.",
            (
                "About text",
                "A short paragraph shown in the footer.",
            ),
            (
                "পরিচিতি",
                "ফুটারে দেখানো একটি ছোট অনুচ্ছেদ।",
            ),
            bn_value="ঘুরে যাওয়ার জন্য ধন্যবাদ। চারপাশ দেখে নিন, আর যেকোনো সময় "
            "যোগাযোগ করুন।",
        ),
        _setting(
            "footer_menu",
            "menu",
            None,
            (
                "Footer navigation",
                "The navigation shown in the footer: the slug of a Menu "
                "Category category. Leave blank for none.",
            ),
            (
                "ফুটারের নেভিগেশন",
                "ফুটারে দেখানো নেভিগেশন: মেনু ক্যাটাগরির একটি ক্যাটাগরির স্লাগ। "
                "না চাইলে খালি রাখুন।",
            ),
        ),
        _setting(
            "footer_copyright",
            "string",
            "© My Website. All rights reserved.",
            (
                "Copyright notice",
                "The small print at the bottom of every page.",
            ),
            (
                "কপিরাইট নোটিশ",
                "প্রতিটি পেজের নিচের ছোট লেখা।",
            ),
            bn_value="© আমার ওয়েবসাইট। সর্বস্বত্ব সংরক্ষিত।",
        ),
        _setting(
            "show_social_links",
            "boolean",
            "true",
            (
                "Show social links",
                "Show the social links as icons in the footer.",
            ),
            (
                "সোশ্যাল লিংক দেখান",
                "সোশ্যাল লিংকগুলো ফুটারে আইকন হিসেবে দেখানো।",
            ),
        ),
    ],
    "seo": [
        _setting(
            "default_og_image",
            "image",
            None,
            (
                "Default social image",
                "Shown when a page without an image of its own is shared on a "
                "social network; 1200×630 pixels works best.",
            ),
            (
                "ডিফল্ট সোশ্যাল ছবি",
                "নিজের ছবি নেই এমন কোনো পেজ সোশ্যাল নেটওয়ার্কে শেয়ার হলে এটি "
                "দেখায়; ১২০০×৬৩০ পিক্সেল সবচেয়ে ভালো।",
            ),
        ),
        _setting(
            "search_engine_indexing",
            "boolean",
            "true",
            (
                "Let search engines index the site",
                "Off asks search engines to keep the whole website out of their "
                "results.",
            ),
            (
                "সার্চ ইঞ্জিনকে সাইট ইনডেক্স করতে দিন",
                "বন্ধ থাকলে সার্চ ইঞ্জিনকে পুরো ওয়েবসাইট তাদের ফলাফলের বাইরে "
                "রাখতে বলা হয়।",
            ),
        ),
        _setting(
            "google_site_verification",
            "string",
            None,
            (
                "Google Search Console verification code",
                "From Search Console's HTML tag method: only the value inside "
                'content="...". Leave blank for none.',
            ),
            (
                "গুগল সার্চ কনসোল যাচাই কোড",
                'সার্চ কনসোলের HTML ট্যাগ পদ্ধতি থেকে: শুধু content="..." এর '
                "ভেতরের মান। না থাকলে খালি রাখুন।",
            ),
        ),
        _setting(
            "google_analytics",
            "html",
            None,
            (
                "Google Analytics",
                "The Google Analytics or Tag Manager snippet, pasted as Google "
                "gives it, <script> tags included. Added to the head of every "
                "page; leave blank for none.",
            ),
            (
                "গুগল অ্যানালিটিক্স",
                "গুগল অ্যানালিটিক্স বা ট্যাগ ম্যানেজারের কোড, গুগল যেভাবে দেয় "
                "সেভাবে, <script> ট্যাগসহ। প্রতিটি পেজের head-এ যোগ হয়; না "
                "থাকলে খালি রাখুন।",
            ),
        ),
    ],
    "appearance": [
        _setting(
            "primary_color",
            "color",
            "#2563eb",
            (
                "Primary color",
                "The color of buttons, links and highlights.",
            ),
            (
                "প্রধান রং",
                "বাটন, লিংক ও হাইলাইটের রং।",
            ),
        ),
        _setting(
            "accent_color",
            "color",
            "#f59e0b",
            (
                "Accent color",
                "The color of secondary highlights, such as badges.",
            ),
            (
                "সহায়ক রং",
                "ব্যাজের মতো দ্বিতীয় স্তরের হাইলাইটের রং।",
            ),
        ),
    ],
}

#: English names stored on the rows, "{action} {resource}" - the same words
#: `labels.permission_action.*` and `labels.permission_resource.*` hold in
#: `en`.
PERMISSIONS = {
    "setting.view": "View settings",
    "setting.create": "Create settings",
    "setting.update": "Update settings",
    "setting.delete": "Delete settings",
}

#: `(role slug, scope)` -> the codes granted at that scope.
GRANTS: dict[tuple[str, str], list[str]] = {
    ("super-admin", "all"): list(PERMISSIONS),
    ("admin", "all"): list(PERMISSIONS),
}


def _prefix(key: str) -> str:
    """`app.modules.settings.constants.setting_label_prefix`."""
    return f"labels.setting.{key}."


def _keys() -> list[str]:
    return [setting["key"] for group in SETTINGS.values() for setting in group]


def upgrade() -> None:
    """Insert the settings and their labels, then the permissions and grants.

    Existing rows - a setting, a label, a permission, a grant - are kept.
    """
    connection = op.get_bind()

    for group, settings in SETTINGS.items():
        for position, setting in enumerate(settings):
            translatable = setting["bn_value"] is not None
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
                        :description, false, true, true, :translatable
                    )
                    ON CONFLICT (key) DO NOTHING
                    """),
                {
                    "key": setting["key"],
                    "value": setting["value"],
                    "value_type": setting["value_type"],
                    "group": group,
                    "sort_order": position,
                    "label": label,
                    "description": description,
                    "translatable": translatable,
                },
            )

            labels: dict[tuple[str, str], str] = {}
            for language, (label, description) in setting["text"].items():
                labels[(language, "label")] = label
                labels[(language, "description")] = description
            if translatable:
                labels[("en", "value")] = setting["value"]
                labels[("bn", "value")] = setting["bn_value"]

            for (language, field), value in labels.items():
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
    """Remove the permissions, and the seeded settings with their labels.

    Grants go with their permissions (ON DELETE CASCADE). Settings an
    administrator added stay; the previous revision drops the table anyway.
    """
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "DELETE FROM permissions WHERE is_system = true AND code = ANY(:codes)"
        ),
        {"codes": list(PERMISSIONS)},
    )
    keys = _keys()
    connection.execute(
        sa.text("DELETE FROM settings WHERE key = ANY(:keys)"), {"keys": keys}
    )
    for key in keys:
        connection.execute(
            # Not LIKE: `_` would be a wildcard there.
            sa.text("DELETE FROM translations WHERE starts_with(key, :prefix)"),
            {"prefix": _prefix(key)},
        )
