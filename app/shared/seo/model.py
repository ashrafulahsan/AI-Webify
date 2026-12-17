"""Columns describing how a record appears in search results and shares.

Three groups, as in bwin: the `meta_*` fields feed the standard tags, the
`og_*` fields feed Open Graph previews on social platforms, and
`canonical_url` names the address that is authoritative when the same
content is reachable from more than one URL.

Every field is nullable except `meta_robots`, because an author who fills
none of them should still get a correct page: the read schema derives what is
missing from the content itself (`SEORead.resolve`). The text fields hold
the default language; other languages live in the owner's labels. Unlike
bwin, the social image is a file of the media library, by id, like every
other picture in Webify.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from app.shared.seo.constants import (
    DEFAULT_META_ROBOTS,
    NOT_INDEXED,
    SEO_DESCRIPTION_MAX_LENGTH,
    SEO_KEYWORDS_MAX_LENGTH,
    SEO_ROBOTS_MAX_LENGTH,
    SEO_TITLE_MAX_LENGTH,
    SEO_URL_MAX_LENGTH,
)

if TYPE_CHECKING:
    from app.modules.media.models.media_file import MediaFile


def robots_directives(value: str | None) -> set[str]:
    """The directives in a `meta_robots` value, lowercased."""
    return {part.strip().lower() for part in (value or "").split(",") if part.strip()}


class SEOFieldsMixin:
    """Search and social metadata, for a record with a public address."""

    meta_title: Mapped[str | None] = mapped_column(
        String(SEO_TITLE_MAX_LENGTH),
        default=None,
        doc="Overrides the content title in search results.",
    )
    meta_description: Mapped[str | None] = mapped_column(
        String(SEO_DESCRIPTION_MAX_LENGTH),
        default=None,
        doc="The snippet under the title in search results.",
    )
    meta_keywords: Mapped[str | None] = mapped_column(
        String(SEO_KEYWORDS_MAX_LENGTH),
        default=None,
        doc="Comma separated. Ignored by most engines, still asked for.",
    )
    canonical_url: Mapped[str | None] = mapped_column(
        String(SEO_URL_MAX_LENGTH),
        default=None,
        doc="Authoritative address when the content is reachable twice.",
    )
    meta_robots: Mapped[str] = mapped_column(
        String(SEO_ROBOTS_MAX_LENGTH),
        default=DEFAULT_META_ROBOTS,
        server_default=text(f"'{DEFAULT_META_ROBOTS}'"),
        nullable=False,
        doc="Crawler directives, e.g. 'noindex, nofollow'.",
    )
    og_title: Mapped[str | None] = mapped_column(
        String(SEO_TITLE_MAX_LENGTH),
        default=None,
        doc="Title of the preview a social platform shows.",
    )
    og_description: Mapped[str | None] = mapped_column(
        String(SEO_DESCRIPTION_MAX_LENGTH),
        default=None,
        doc="Description of the preview a social platform shows.",
    )

    @declared_attr
    def og_image_media_id(cls) -> Mapped[uuid.UUID | None]:  # noqa: N805
        return mapped_column(
            PgUUID(as_uuid=True),
            # A file is deleted for good only once no live record uses it, so
            # this clears the image of deleted records alone.
            ForeignKey("media_files.id", ondelete="SET NULL"),
            default=None,
            index=True,
            doc="The preview's image: an image from the media library.",
        )

    @declared_attr
    def og_image_media(cls) -> Mapped["MediaFile | None"]:  # noqa: N805
        return relationship(
            "MediaFile",
            lazy="selectin",
            foreign_keys=f"{cls.__name__}.og_image_media_id",
        )

    @property
    def is_indexable(self) -> bool:
        """Whether the robots directives let this content into an index."""
        return not robots_directives(self.meta_robots) & NOT_INDEXED

    @property
    def og_image(self) -> str | None:
        """The preview image's URL, if one was chosen."""
        media = self.og_image_media
        return media.url if media is not None else None
