"""Constants for the posts module.

Ported from bwin's blogs module, without its blog/article `type`: a **post**
is filed under one category of the **Post Category** taxonomy, which a
migration seeds under a fixed id, so the module works on a fresh database and
every environment agrees on which type it is. A foreign key can only say
"some category", so the services check the taxonomy on every write.

A post is written as a draft and goes live through its own endpoint, which
needs `post.publish` (bwin's rule: whoever writes does not have to be whoever
decides what goes live). It carries its own typed custom fields, search and
social metadata, a picture and a featured video from the media library or
YouTube, and a place in its category's order. Signed-in accounts comment on a
live post and react to it.

Text a reader sees is translated: a post's title, excerpt, content and the
text of its metadata live in the `translations` table under
`labels.post.<slug>.*`; the row's columns hold the default language. Comments
are what their authors wrote, stored once.
"""

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from app.shared.custom_fields.constants import MAX_CUSTOM_FIELDS
from app.shared.seo.constants import SEO_TEXT_FIELDS

if TYPE_CHECKING:
    from app.core.i18n import Message

POST_TITLE_MAX_LENGTH = 200
POST_EXCERPT_MAX_LENGTH = 500
POST_STATUS_MAX_LENGTH = 20
POST_VIDEO_URL_MAX_LENGTH = 500

#: Short enough that the longest label key,
#: `labels.post.<slug>.meta_description`, stays inside the 255 characters a
#: translation key may have.
POST_SLUG_MAX_LENGTH = 200

#: The category type a post's category must come from. Pinned, so every
#: environment resolves the same taxonomy.
POST_CATEGORY_TYPE_ID: Final[uuid.UUID] = uuid.UUID(
    "e5dc421e-58fa-42ff-8f86-9de088e9797e"
)
#: The same row by slug. The id is looked up first and the slug second, so a
#: database that seeded the row under another id still works.
POST_CATEGORY_TYPE_SLUG = "post-category"

#: The same cap as a category's custom fields, for the same reason.
MAX_POST_CUSTOM_FIELDS = MAX_CUSTOM_FIELDS

#: Average adult reading speed, used to estimate `reading_minutes`.
WORDS_PER_MINUTE = 200

#: Columns a free-text search looks at: the default language's wording.
POST_SEARCH_FIELDS = ("title", "slug", "excerpt", "content")
COMMENT_SEARCH_FIELDS = ("body",)

COMMENT_BODY_MAX_LENGTH = 5000
COMMENT_STATUS_MAX_LENGTH = 20
REACTION_MAX_LENGTH = 20


class PostStatus(StrEnum):
    """Where a post is in its life.

    `DRAFT` is being written and is not public. `PUBLISHED` is live, or
    scheduled: a published post whose `published_at` is still to come is not
    served until that moment passes, with no job needed to flip it. `ARCHIVED`
    was live once and is retired. Display names live under
    `labels.post_status.<value>`.
    """

    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class PostOrder(StrEnum):
    """How the website lists posts.

    `LATEST` is newest published first. `MANUAL` is the order editors set
    within each category (`sort_order`), newest first among equals.
    """

    LATEST = "latest"
    MANUAL = "manual"


class CommentStatus(StrEnum):
    """Whether a comment is shown.

    A comment waits as `PENDING` until a moderator approves it, unless its
    author may moderate comments themselves. Only `APPROVED` ones reach the
    website. Display names live under `labels.comment_status.<value>`.
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ReactionType(StrEnum):
    """How a reader reacted to a post: one reaction per account and post.

    Display names live under `labels.reaction_type.<value>`.
    """

    LIKE = "like"
    LOVE = "love"
    HAHA = "haha"
    WOW = "wow"
    SAD = "sad"
    ANGRY = "angry"


def status_label(status: str) -> "Message":
    """A post's status as the reader's language names it."""
    from app.core.i18n import Message

    return Message(f"labels.post_status.{status}")


def comment_status_label(status: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.comment_status.{status}")


def reaction_label(reaction: str) -> "Message":
    from app.core.i18n import Message

    return Message(f"labels.reaction_type.{reaction}")


# -- Label keys -----------------------------------------------------------
#
# A slug's hyphens become underscores, as for categories: translation keys
# allow no hyphens, and slugs have no underscores of their own.

#: A post's fields whose text is translated rather than only stored.
POST_TEXT_FIELDS = ("title", "excerpt", "content")
POST_LABEL_FIELDS = (*POST_TEXT_FIELDS, *SEO_TEXT_FIELDS)


def post_label_prefix(slug: str) -> str:
    """Prefix shared by every label of one post, ending in a dot."""
    return f"labels.post.{slug.replace('-', '_')}."


def post_label_key(slug: str, field: str = "title") -> str:
    """`labels.post.<slug>.<field>`, for a field in `POST_LABEL_FIELDS`."""
    return f"{post_label_prefix(slug)}{field}"
