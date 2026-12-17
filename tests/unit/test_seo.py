"""Search and social metadata: what an editor may send, and what a page gets."""

import pytest
from pydantic import ValidationError

from app.shared.seo import SEOInput, SEORead, SEOValues, normalize_robots, shorten
from app.shared.seo.model import robots_directives
from app.shared.seo.schemas import seo_values


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("NOINDEX, Follow", "noindex, follow"),
        ("noindex,noindex , nofollow", "noindex, nofollow"),
        (" , ", "index, follow"),
    ],
)
def test_robots_are_tidied(value: str, expected: str) -> None:
    assert normalize_robots(value) == expected


@pytest.mark.parametrize("value", ["noindx", "max-snippet:50"])
def test_an_unknown_robots_directive_is_refused(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        SEOInput(meta_robots=value)

    assert caught.value.errors()[0]["type"] == "robots_unknown"


def test_blank_boxes_mean_unset() -> None:
    seo = SEOInput(meta_title="  ", meta_description=" Text ", meta_robots="")

    assert (seo.meta_title, seo.meta_description, seo.meta_robots) == (
        None,
        "Text",
        None,
    )


@pytest.mark.parametrize("url", ["https://example.com/a", "/guides/one", "HTTP://x"])
def test_a_canonical_url_is_a_web_address_or_a_path(url: str) -> None:
    assert SEOInput(canonical_url=url).canonical_url == url


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,x", "x.com"])
def test_a_canonical_url_cannot_run_script(url: str) -> None:
    with pytest.raises(ValidationError) as caught:
        SEOInput(canonical_url=url)

    assert caught.value.errors()[0]["type"] == "seo_url_not_allowed"


def test_shorten_prefers_a_word_boundary() -> None:
    assert shorten("short", 10) == "short"
    assert shorten("one two three four", 12) == "one two…"
    # No usable boundary: cut mid-word rather than lose most of the text.
    assert shorten("abcdefghijklmnop", 8) == "abcdefg…"


def test_the_page_gets_every_gap_filled() -> None:
    resolved = SEORead.resolve(
        SEOValues(),
        title="Five things",
        summary="word " * 60,
        image_url="/media/cover.png",
    )

    assert (resolved.meta_title, resolved.og_title) == ("Five things",) * 2
    assert resolved.meta_description is not None
    assert len(resolved.meta_description) <= 160
    assert resolved.og_description == resolved.meta_description
    assert resolved.og_image == "/media/cover.png"
    assert (resolved.meta_robots, resolved.is_indexable) == ("index, follow", True)


def test_what_an_editor_set_wins() -> None:
    values = SEOValues(
        meta_title="Meta",
        meta_description="Described",
        og_title="Social",
        og_image="/media/preview.png",
        meta_robots="none",
    )

    resolved = SEORead.resolve(values, title="Title", image_url="/media/cover.png")

    assert (resolved.meta_title, resolved.og_title) == ("Meta", "Social")
    assert resolved.og_description == "Described"
    assert resolved.og_image == "/media/preview.png"
    assert resolved.is_indexable is False


def test_robots_directives_are_a_set() -> None:
    assert robots_directives(None) == set()
    assert robots_directives("NoIndex, follow") == {"noindex", "follow"}


def test_stored_values_take_the_readers_text() -> None:
    class Source:
        canonical_url = "/a"
        meta_robots = ""
        og_image_media_id = None
        og_image = None

    values = seo_values(Source(), {"meta_title": "শিরোনাম"})

    assert values.meta_title == "শিরোনাম"
    assert values.meta_description is None
    assert values.meta_robots == "index, follow"
    assert values.canonical_url == "/a"
