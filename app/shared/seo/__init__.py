"""Search and social metadata for records with a public address.

`SEOFieldsMixin` adds the columns, `SEOInput` is what an editor sends,
`SEOValues` what an edit form shows and `SEORead` what a page renders, with
every gap filled from the content. The text fields are translated: an owner
stores the default language in the columns and other languages under its own
label keys, one per name in `SEO_TEXT_FIELDS`, then passes them to
`seo_values`.
"""

from app.shared.seo.constants import (
    DEFAULT_META_ROBOTS,
    SEO_FIELDS,
    SEO_TEXT_FIELDS,
)
from app.shared.seo.model import SEOFieldsMixin, robots_directives
from app.shared.seo.schemas import (
    SEOInput,
    SEORead,
    SEOValues,
    normalize_robots,
    seo_values,
    shorten,
)

__all__ = [
    "DEFAULT_META_ROBOTS",
    "SEO_FIELDS",
    "SEO_TEXT_FIELDS",
    "SEOFieldsMixin",
    "SEOInput",
    "SEORead",
    "SEOValues",
    "normalize_robots",
    "robots_directives",
    "seo_values",
    "shorten",
]
