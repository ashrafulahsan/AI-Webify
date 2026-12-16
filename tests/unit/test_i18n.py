"""Messages are keys, rendered in the reader's language.

The lookup chain is: the table in the request language, the table in the
default language, then the locale files in the same order, then the key
itself. Here the table is the in-memory catalog (empty unless a test puts
text in it), so most messages render from the locale files - the same
fallback the API uses before the table is loaded.
"""

from collections.abc import Callable

import pytest

from app.core.constants import Language
from app.core.exceptions import validation_message
from app.core.i18n import (
    Message,
    interpolate,
    key_segment,
    render,
    reset_language,
    set_current_language,
)
from app.modules.users.constants import UserStatus
from app.shared.utils.language import resolve_language

Put = Callable[[str, Language, str], None]

# -- Rendering ----------------------------------------------------------


def test_a_message_renders_in_each_language() -> None:
    message = Message("health.healthy")

    assert message.render(Language.EN) == "Service is healthy."
    assert message.render(Language.BN) == "সার্ভিস সচল আছে।"


def test_a_message_follows_the_current_language() -> None:
    token = set_current_language(Language.BN)
    try:
        assert str(Message("auth.signed_in")) == "সাইন ইন হয়েছে।"
    finally:
        reset_language(token)

    assert str(Message("auth.signed_in")) == "Signed in."


def test_the_table_beats_the_locale_files(translations: Put) -> None:
    translations("health.healthy", Language.EN, "All good.")
    translations("health.healthy", Language.BN, "সব ঠিক আছে।")

    assert Message("health.healthy").render(Language.EN) == "All good."
    assert Message("health.healthy").render(Language.BN) == "সব ঠিক আছে।"


def test_the_english_row_beats_the_bengali_file(translations: Put) -> None:
    """Both table languages come before either file: the table is the authority."""
    translations("health.healthy", Language.EN, "All good.")

    assert Message("health.healthy").render(Language.BN) == "All good."


def test_a_key_missing_in_a_language_falls_back_to_english(translations: Put) -> None:
    translations("qa.only_in_english", Language.EN, "Only in English.")

    assert Message("qa.only_in_english").render(Language.BN) == "Only in English."


def test_an_unknown_key_renders_as_itself() -> None:
    assert Message("nowhere.to.be.found").render(Language.BN) == "nowhere.to.be.found"


def test_nested_messages_render_in_the_same_language() -> None:
    message = Message("errors.resource_not_found", resource=Message("resources.role"))

    assert message.render(Language.EN) == "Role not found."
    assert message.render(Language.BN) == "রোল পাওয়া যায়নি।"


def test_a_list_parameter_is_joined() -> None:
    message = Message("permissions.unknown_codes", codes=["a.view", "b.view"])

    assert message.render(Language.EN) == "Unknown permission code(s): a.view, b.view."


def test_an_enum_parameter_renders_as_its_value(translations: Put) -> None:
    translations("qa.status", Language.EN, "Status: {status}")

    assert Message("qa.status", status=UserStatus.ACTIVE).render(Language.EN) == (
        "Status: active"
    )


def test_placeholders_are_not_format_syntax() -> None:
    """Templates are edited through the API, so they must not reach objects."""
    assert interpolate("{value.__class__}", {"value": 1}) == "{value.__class__}"
    assert interpolate("{missing} and {present}", {"present": "x"}) == (
        "{missing} and x"
    )


def test_render_passes_plain_text_through() -> None:
    assert render("Already text") == "Already text"
    assert render(None) is None
    assert render(Message("health.healthy"), Language.EN) == "Service is healthy."


@pytest.mark.parametrize(
    ("value", "segment"),
    [("super-admin", "super_admin"), (" Content Editor ", "content_editor")],
)
def test_a_slug_becomes_a_key_segment(value: str, segment: str) -> None:
    assert key_segment(value) == segment


# -- Storage ------------------------------------------------------------


def test_a_message_survives_storage_with_its_nested_parameters() -> None:
    original = Message(
        "activity.auth.reset_requested",
        name="Casey",
        via=Message("labels.identifier_type.email"),
    )
    stored = original.to_params_json()

    assert stored["via"] == {"$t": "labels.identifier_type.email", "params": {}}
    assert Message.from_stored(original.key, stored) == original


def test_a_label_falls_back_to_the_records_own_text() -> None:
    """A role whose key is gone - its slug renamed since - keeps its name."""
    label = Message.label("labels.role.renamed_since.name", "Reviewer")
    entry = Message("activity.roles.deleted", role=label)

    assert label.render(Language.BN) == "Reviewer"
    stored = entry.to_params_json()
    assert stored["role"] == {
        "$t": "labels.role.renamed_since.name",
        "params": {},
        "fallback": "Reviewer",
    }
    assert Message.from_stored(entry.key, stored).render(Language.EN) == (
        "Deleted the role Reviewer."
    )


def test_a_fallback_is_part_of_a_messages_identity() -> None:
    assert Message.label("labels.x", "One") != Message.label("labels.x", "Two")
    assert Message.label("labels.x", "One") != Message("labels.x")


# -- Choosing the language ----------------------------------------------


@pytest.mark.parametrize(
    ("requested", "header", "expected"),
    [
        (None, None, Language.EN),
        (None, "bn-BD,bn;q=0.9,en;q=0.8", Language.BN),
        (None, "fr-FR,fr;q=0.9", Language.EN),
        ("bn", "en", Language.BN),
        ("xx", "bn", Language.BN),
    ],
)
def test_language_resolution(
    requested: str | None, header: str | None, expected: Language
) -> None:
    assert resolve_language(requested=requested, accept_language=header) is expected


def test_an_unlisted_validation_type_falls_back_to_the_generic_text() -> None:
    assert validation_message("no_such_type", {}) == "This value is not valid."
