"""Input rules shared by many schemas: passwords, phones, emails, slugs."""

import pytest
from pydantic_core import PydanticCustomError

from app.core.exceptions import BadRequestException, ConflictException
from app.modules.users.constants import normalize_email, normalize_phone
from app.modules.users.schemas.user import MIN_PASSWORD_LENGTH, validate_password
from app.shared.utils.slug import (
    generate_unique_slug,
    requested_slug,
    slug_candidates,
    slugify,
)
from tests.unit.helpers import raises_message

# -- Passwords ------------------------------------------------------------


def test_a_password_of_the_minimum_length_is_accepted() -> None:
    password = "x" * MIN_PASSWORD_LENGTH

    assert validate_password(password) == password


@pytest.mark.parametrize(
    ("password", "error"),
    [("short", "password_too_short"), ("অ" * 30, "password_too_long")],
)
def test_bad_passwords_are_named_by_their_fault(password: str, error: str) -> None:
    with pytest.raises(PydanticCustomError) as caught:
        validate_password(password)

    # The type is the `validation.<type>` key the reader's message comes from.
    assert caught.value.type == error


# -- Identifiers ----------------------------------------------------------


def test_an_email_is_compared_without_case_or_spaces() -> None:
    assert normalize_email("  Jane@Example.COM ") == "jane@example.com"


@pytest.mark.parametrize(
    "typed",
    ["01712-345678", "+880 1712 345678", "008801712345678", "8801712345678"],
)
def test_a_phone_is_stored_the_same_however_it_is_typed(typed: str) -> None:
    assert normalize_phone(typed) == "+8801712345678"


@pytest.mark.parametrize(
    ("typed", "error"),
    [
        ("   ", "phone_blank"),
        ("+12", "phone_length"),
        ("880+1712345678", "phone_characters"),
    ],
)
def test_an_unusable_phone_says_why(typed: str, error: str) -> None:
    with pytest.raises(PydanticCustomError) as caught:
        normalize_phone(typed)

    assert caught.value.type == error


# -- Slugs ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Café & Bar: São Paulo!", "cafe-and-bar-sao-paulo"),
        ("CEO's Guide", "ceos-guide"),
        ("  Content   Editor  ", "content-editor"),
        ("🎉🎉", ""),
    ],
)
def test_slugify(text: str, slug: str) -> None:
    assert slugify(text) == slug


def test_a_long_slug_is_cut_at_a_word_boundary() -> None:
    assert slugify("alpha beta gamma delta", max_length=15) == "alpha-beta"


def test_candidates_number_from_two() -> None:
    candidates = slug_candidates("post")

    assert [next(candidates) for _ in range(3)] == ["post", "post-2", "post-3"]


async def test_a_unique_slug_skips_the_taken_ones() -> None:
    taken = {"editor", "editor-2"}

    async def exists(slug: str) -> bool:
        return slug in taken

    assert await generate_unique_slug("Editor", exists) == "editor-3"


async def test_a_chosen_slug_is_checked_and_cleaned() -> None:
    async def exists(slug: str) -> bool:
        return slug == "taken"

    assert await requested_slug("My Role", exists) == "my-role"
    assert await requested_slug("taken", exists, current="taken") == "taken"

    with raises_message(ConflictException, "errors.slug_taken"):
        await requested_slug("Taken", exists)
    with raises_message(BadRequestException, "errors.slug_unusable"):
        await requested_slug("!!!", exists)


def test_separators_and_stray_letters_are_dropped() -> None:
    """Only digits and a leading `+` count; everything else is formatting."""
    assert normalize_phone("+880-1712-34x5678") == "+8801712345678"
