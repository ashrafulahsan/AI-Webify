"""A post's text as the reader sees it.

Exceptions render at once and use `post_title`; activity entries are stored
and rendered again for each reader, so they keep the key, through
`post_label`.
"""

from typing import TYPE_CHECKING

from app.core.i18n import Message, lookup_or
from app.modules.posts.constants import post_label_key

if TYPE_CHECKING:
    from app.modules.posts.models.post import Post


def post_text(post: "Post", field: str) -> str | None:
    """One translated field of the post, in the request language: its label,
    else the default-language column."""
    return lookup_or(post_label_key(post.slug, field), getattr(post, field))


def post_title(post: "Post") -> str:
    """The post's title in the request language."""
    return post_text(post, "title") or post.title


def post_label(post: "Post") -> Message:
    """The post's title for a message that is stored and read again later."""
    return Message.label(post_label_key(post.slug), post.title)
