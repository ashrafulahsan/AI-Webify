"""A post's featured YouTube video and its reading time."""

import pytest

from app.modules.posts.reading import estimate_reading_minutes, plain_text
from app.modules.posts.video import embed_url, thumbnail_url, watch_url, youtube_id

VIDEO_ID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "link",
    [
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
        f"https://youtube.com/watch?v={VIDEO_ID}&t=42s",
        f"http://m.youtube.com/watch?feature=share&v={VIDEO_ID}",
        f"https://music.youtube.com/watch?v={VIDEO_ID}",
        f"https://youtu.be/{VIDEO_ID}?si=abc",
        f"https://www.youtube.com/embed/{VIDEO_ID}",
        f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}?rel=0",
        f"https://www.youtube.com/shorts/{VIDEO_ID}",
        f"https://www.youtube.com/live/{VIDEO_ID}",
        f"  https://www.youtube.com/v/{VIDEO_ID}  ",
    ],
)
def test_every_youtube_link_names_its_video(link: str) -> None:
    assert youtube_id(link) == VIDEO_ID


@pytest.mark.parametrize(
    "link",
    [
        "https://vimeo.com/123456",
        f"javascript:alert('{VIDEO_ID}')",
        f"ftp://youtu.be/{VIDEO_ID}",
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/@channel",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch",
        "https://youtu.be/",
        f"https://evil.example.com/watch?v={VIDEO_ID}",
        "not a link",
    ],
)
def test_anything_else_names_no_video(link: str) -> None:
    assert youtube_id(link) is None


def test_a_video_has_one_address_of_each_kind() -> None:
    assert watch_url(VIDEO_ID) == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert embed_url(VIDEO_ID) == f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}"
    assert thumbnail_url(VIDEO_ID) == f"https://i.ytimg.com/vi/{VIDEO_ID}/hqdefault.jpg"


def test_markup_is_not_read() -> None:
    html = (
        "<h1>Title</h1><script>var hidden = 1;</script>"
        "<STYLE>p { color: red }</STYLE><p>Fish &amp; chips</p>"
    )

    assert plain_text(html) == "Title Fish & chips"
    assert plain_text(None) == ""


@pytest.mark.parametrize(
    ("words", "minutes"), [(0, 1), (1, 1), (200, 1), (201, 2), (450, 3)]
)
def test_reading_time_is_rounded_up(words: int, minutes: int) -> None:
    assert estimate_reading_minutes("<p>" + "word " * words + "</p>") == minutes
