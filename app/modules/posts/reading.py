"""What a post's content reads as: its plain text and how long it takes.

Content is HTML from the admin panel's editor. Counting its markup as words
would make a post with a table look twice as long as it is, so the tags go
first, along with scripts and styles whose text is never read.
"""

import html
import math
import re

from app.modules.posts.constants import WORDS_PER_MINUTE

_INVISIBLE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_TAG = re.compile(r"<[^>]+>")


def plain_text(content: str | None) -> str:
    """The words of `content`, without markup, on one line."""
    if not content:
        return ""
    text = _TAG.sub(" ", _INVISIBLE.sub(" ", content))
    return " ".join(html.unescape(text).split())


def estimate_reading_minutes(content: str | None) -> int:
    """Minutes an adult takes to read `content`; never less than one."""
    words = len(plain_text(content).split())
    return max(1, math.ceil(words / WORDS_PER_MINUTE))
