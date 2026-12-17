"""A post's featured video given as a YouTube link.

Editors paste whatever address their browser shows: a watch page, a short
`youtu.be` link, an embed, a Short or a live stream. Each names the same
eleven-character video id, which is all a page needs, so the link is reduced
to it and stored in one canonical form. Anything else - another site, a
channel or playlist page, a `javascript:` address - is refused, because the
website turns the value into an `<iframe>`.
"""

import re
from urllib.parse import parse_qs, urlsplit

#: The characters a YouTube video id is made of, eleven of them.
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

_WATCH_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
)
_EMBED_HOSTS = frozenset(
    {*_WATCH_HOSTS, "youtube-nocookie.com", "www.youtube-nocookie.com"}
)
_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
#: Path prefixes that put the id in the next path segment.
_PATH_FORMS = ("embed", "shorts", "live", "v")


def youtube_id(link: str) -> str | None:
    """The video id a YouTube link points at, or `None` if it names none."""
    parts = urlsplit(link.strip())
    if parts.scheme.lower() not in {"http", "https"}:
        return None
    host = (parts.hostname or "").lower()
    segments = [segment for segment in parts.path.split("/") if segment]

    candidate: str | None = None
    if host in _SHORT_HOSTS and segments:
        candidate = segments[0]
    elif host in _WATCH_HOSTS and segments == ["watch"]:
        candidate = parse_qs(parts.query).get("v", [None])[0]
    elif host in _EMBED_HOSTS and len(segments) >= 2 and segments[0] in _PATH_FORMS:
        candidate = segments[1]

    return candidate if candidate and _VIDEO_ID.match(candidate) else None


def watch_url(video_id: str) -> str:
    """The canonical address a link is stored as."""
    return f"https://www.youtube.com/watch?v={video_id}"


def embed_url(video_id: str) -> str:
    """The address an `<iframe>` loads: the privacy-enhanced player, which
    sets no cookies until the visitor presses play."""
    return f"https://www.youtube-nocookie.com/embed/{video_id}"


def thumbnail_url(video_id: str) -> str:
    """The still YouTube serves for the video."""
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
