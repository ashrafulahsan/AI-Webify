"""Request and response schemas for search and social metadata.

`SEOInput` is what an editor sends: every field optional, because asking an
author to fill eight boxes before publishing is how those boxes end up holding
the title eight times. `SEORead` is what a page renders, and it is always
complete: the meta title falls back to the content title, the description to
its summary, the Open Graph fields to the meta fields and the content's own
picture - so a client rendering `<head>` never implements that cascade, and
two clients cannot implement it differently. Ported from bwin's
`app.shared.schemas.seo`; refusals carry translation keys rather than text.
"""

import uuid
from collections.abc import Mapping
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

from app.shared.seo.constants import (
    DEFAULT_META_ROBOTS,
    NOT_INDEXED,
    RECOMMENDED_META_DESCRIPTION_LENGTH,
    RECOMMENDED_META_TITLE_LENGTH,
    ROBOTS_DIRECTIVES,
    SEO_DESCRIPTION_MAX_LENGTH,
    SEO_KEYWORDS_MAX_LENGTH,
    SEO_ROBOTS_MAX_LENGTH,
    SEO_TEXT_FIELDS,
    SEO_TITLE_MAX_LENGTH,
    SEO_URL_MAX_LENGTH,
    SEO_URL_PREFIXES,
)
from app.shared.seo.model import robots_directives


def normalize_robots(value: str) -> str:
    """Check and tidy a `meta_robots` value.

    Refuses an unknown directive rather than storing it: a misspelled
    `noindex` fails open, publishing a page the author meant to keep out of
    search, and nothing in a successful response would hint at it. Repeats
    are dropped, keeping the order the author wrote.
    """
    directives = [part.strip().lower() for part in value.split(",") if part.strip()]
    if not directives:
        return DEFAULT_META_ROBOTS
    if any(part not in ROBOTS_DIRECTIVES for part in directives):
        # Translated through `validation.robots_unknown`.
        raise PydanticCustomError(
            "robots_unknown", "Use only known crawler directives."
        )
    return ", ".join(dict.fromkeys(directives))


def shorten(value: str, limit: int) -> str:
    """Trim to `limit`, preferring a word boundary and an ellipsis."""
    stripped = " ".join(value.split())
    if len(stripped) <= limit:
        return stripped

    clipped = stripped[: limit - 1]
    head, separator, _ = clipped.rpartition(" ")
    # Only honour the word boundary when it keeps most of the text.
    if separator and len(head) >= limit // 2:
        clipped = head
    return f"{clipped.rstrip(' ,.;:-')}…"


class SEOInput(BaseModel):
    """Search and social metadata as an editor supplies it.

    On an update only the fields sent change, and `null` clears one. The
    text fields are stored as the request language's wording.
    """

    meta_title: str | None = Field(
        default=None,
        max_length=SEO_TITLE_MAX_LENGTH,
        description=(
            "Title shown in search results. Defaults to the content title. "
            f"Around {RECOMMENDED_META_TITLE_LENGTH} characters is displayed."
        ),
    )
    meta_description: str | None = Field(
        default=None,
        max_length=SEO_DESCRIPTION_MAX_LENGTH,
        description=(
            "Snippet shown under the title. Defaults to the summary. Around "
            f"{RECOMMENDED_META_DESCRIPTION_LENGTH} characters is displayed."
        ),
    )
    meta_keywords: str | None = Field(
        default=None,
        max_length=SEO_KEYWORDS_MAX_LENGTH,
        description="Comma separated keywords.",
    )
    canonical_url: str | None = Field(
        default=None,
        max_length=SEO_URL_MAX_LENGTH,
        description=(
            "Authoritative address for this content, `http(s)://` or a path "
            "on the site, when it is reachable from more than one URL."
        ),
    )
    meta_robots: str | None = Field(
        default=None,
        max_length=SEO_ROBOTS_MAX_LENGTH,
        description=(
            "Crawler directives, e.g. `noindex, nofollow`. Defaults to "
            f"`{DEFAULT_META_ROBOTS}`."
        ),
    )
    og_title: str | None = Field(
        default=None,
        max_length=SEO_TITLE_MAX_LENGTH,
        description="Social preview title. Defaults to the meta title.",
    )
    og_description: str | None = Field(
        default=None,
        max_length=SEO_DESCRIPTION_MAX_LENGTH,
        description="Social preview text. Defaults to the meta description.",
    )
    og_image_media_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Social preview image: an image from the media library, by id. "
            "Defaults to the content's own picture."
        ),
    )

    @field_validator(*SEO_TEXT_FIELDS, "canonical_url", "meta_robots", mode="before")
    @classmethod
    def _blank_is_absent(cls, value: Any) -> Any:
        """An empty box in a form means "unset", not an empty meta tag."""
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("meta_robots")
    @classmethod
    def _check_robots(cls, value: str | None) -> str | None:
        return normalize_robots(value) if value is not None else None

    @field_validator("canonical_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        """`http(s)` or a site path: a `javascript:` canonical ends up
        rendered straight into an attribute."""
        if value is None or value.lower().startswith(SEO_URL_PREFIXES):
            return value
        # Translated through `validation.seo_url_not_allowed`.
        raise PydanticCustomError(
            "seo_url_not_allowed",
            "Use an address starting with http://, https:// or /.",
        )


class SEOValues(BaseModel):
    """The metadata as stored, in the request language: what an edit form
    shows. Nothing is derived here."""

    model_config = ConfigDict(from_attributes=True)

    meta_title: str | None = None
    meta_description: str | None = None
    meta_keywords: str | None = None
    canonical_url: str | None = None
    meta_robots: str = DEFAULT_META_ROBOTS
    og_title: str | None = None
    og_description: str | None = None
    og_image_media_id: uuid.UUID | None = None
    og_image: str | None = Field(
        default=None, description="The chosen preview image's URL."
    )


class SEORead(BaseModel):
    """The metadata a page renders: complete, every gap filled."""

    meta_title: str
    meta_description: str | None
    meta_keywords: str | None
    canonical_url: str | None
    meta_robots: str
    is_indexable: bool
    og_title: str
    og_description: str | None
    og_image: str | None

    @classmethod
    def resolve(
        cls,
        values: SEOValues,
        *,
        title: str,
        summary: str | None = None,
        image_url: str | None = None,
    ) -> Self:
        """Fill the gaps in `values` from the content itself.

        `title`, `summary` and `image_url` are the content's own title,
        summary and picture, already in the reader's language. A description
        taken from the summary is shortened to what search engines show, so
        it is not cut off mid-sentence by the engine instead.
        """
        meta_title = values.meta_title or title
        described = values.meta_description
        if not described and summary:
            described = shorten(summary, RECOMMENDED_META_DESCRIPTION_LENGTH)
        robots = values.meta_robots or DEFAULT_META_ROBOTS

        return cls(
            meta_title=meta_title,
            meta_description=described,
            meta_keywords=values.meta_keywords,
            canonical_url=values.canonical_url,
            meta_robots=robots,
            is_indexable=not robots_directives(robots) & NOT_INDEXED,
            og_title=values.og_title or meta_title,
            og_description=values.og_description or described,
            og_image=values.og_image or image_url,
        )


def seo_values(source: Any, texts: Mapping[str, str | None]) -> SEOValues:
    """The stored metadata of `source`, with its text in the reader's
    language.

    `source` is any record carrying `SEOFieldsMixin`; `texts` holds its
    translated text fields, which the owner looks up under its own keys.
    """
    return SEOValues(
        **{field: texts.get(field) for field in SEO_TEXT_FIELDS},
        canonical_url=source.canonical_url,
        meta_robots=source.meta_robots or DEFAULT_META_ROBOTS,
        og_image_media_id=source.og_image_media_id,
        og_image=source.og_image,
    )
