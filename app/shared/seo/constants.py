"""Limits and defaults for search and social metadata.

Ported from bwin's `app.shared.models.seo`. A post needs these today; a page
or a site will tomorrow, so they live here once and the field names cannot
drift between them.
"""

SEO_TITLE_MAX_LENGTH = 255
SEO_DESCRIPTION_MAX_LENGTH = 500
SEO_KEYWORDS_MAX_LENGTH = 255
SEO_URL_MAX_LENGTH = 500
SEO_ROBOTS_MAX_LENGTH = 100

#: Lengths search engines actually display. Not enforced - an author may have
#: a reason to go longer - but used when a value is derived, and reported in
#: the OpenAPI descriptions so the choice is informed.
RECOMMENDED_META_TITLE_LENGTH = 60
RECOMMENDED_META_DESCRIPTION_LENGTH = 160

#: What a page gets when nobody says otherwise: visible, and links followed.
DEFAULT_META_ROBOTS = "index, follow"

#: The directives a `meta_robots` value may be built from. An allowlist
#: because a typo here is invisible - "nofollw" silently indexes a page the
#: author meant to hide, and nothing in the response would say so.
ROBOTS_DIRECTIVES = frozenset(
    {
        "index",
        "noindex",
        "follow",
        "nofollow",
        "all",
        "none",
        "noarchive",
        "nosnippet",
        "noimageindex",
        "notranslate",
    }
)

#: Directives that keep a page out of an index.
NOT_INDEXED = frozenset({"noindex", "none"})

#: The fields a reader reads, so they are translated like any other record
#: text: the owner keeps them under its own label keys, one per field.
SEO_TEXT_FIELDS = (
    "meta_title",
    "meta_description",
    "meta_keywords",
    "og_title",
    "og_description",
)

#: Every field an editor sets, text or not.
SEO_FIELDS = (*SEO_TEXT_FIELDS, "canonical_url", "meta_robots", "og_image_media_id")

#: How a canonical URL may begin: absolute on the web, or a path on the site.
SEO_URL_PREFIXES = ("http://", "https://", "/")
