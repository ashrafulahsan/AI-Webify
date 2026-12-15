"""Messages are keys, rendered in the request's language.

The lookup chain is: the table in the request language, the table in the
default language, then the locale files in the same order, then the key
itself. These tests run against the catalog the client's startup loaded.
"""

import pytest
from fastapi.testclient import TestClient

from app.core.constants import Language
from app.core.exceptions import validation_message
from app.core.i18n import (
    Message,
    interpolate,
    reset_language,
    set_current_language,
)
from app.shared.utils.language import resolve_language
from tests.conftest import API

# -- Rendering ----------------------------------------------------------


def test_a_message_renders_in_each_language(client: TestClient) -> None:
    message = Message("health.healthy")

    assert message.render(Language.EN) == "Service is healthy."
    assert message.render(Language.BN) == "সার্ভিস সচল আছে।"


def test_a_message_follows_the_current_language(client: TestClient) -> None:
    token = set_current_language(Language.BN)
    try:
        assert str(Message("auth.signed_in")) == "সাইন ইন হয়েছে।"
    finally:
        reset_language(token)

    assert str(Message("auth.signed_in")) == "Signed in."


def test_an_unknown_key_renders_as_itself(client: TestClient) -> None:
    assert Message("nowhere.to.be.found").render(Language.BN) == "nowhere.to.be.found"


def test_nested_messages_render_in_the_same_language(client: TestClient) -> None:
    message = Message("errors.resource_not_found", resource=Message("resources.role"))

    assert message.render(Language.EN) == "Role not found."
    assert message.render(Language.BN) == "রোল পাওয়া যায়নি।"


def test_a_list_parameter_is_joined(client: TestClient) -> None:
    message = Message("permissions.unknown_codes", codes=["a.view", "b.view"])

    assert message.render(Language.EN) == "Unknown permission code(s): a.view, b.view."


def test_placeholders_are_not_format_syntax() -> None:
    """Templates are edited through the API, so they must not reach objects."""
    assert interpolate("{value.__class__}", {"value": 1}) == "{value.__class__}"
    assert interpolate("{missing} and {present}", {"present": "x"}) == (
        "{missing} and x"
    )


def test_a_message_survives_storage_with_its_nested_parameters() -> None:
    original = Message(
        "activity.auth.reset_requested",
        name="Casey",
        via=Message("labels.identifier_type.email"),
    )
    stored = original.to_params_json()

    assert stored["via"] == {"$t": "labels.identifier_type.email", "params": {}}
    assert Message.from_stored(original.key, stored) == original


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


def test_the_header_chooses_the_response_language(client: TestClient) -> None:
    english = client.get(f"{API}/nope").json()
    bengali = client.get(f"{API}/nope", headers={"Accept-Language": "bn"}).json()

    assert english["message"] == "The requested resource was not found."
    assert bengali["message"] == "অনুরোধ করা রিসোর্সটি পাওয়া যায়নি।"


def test_the_query_parameter_beats_the_header(client: TestClient) -> None:
    body = client.get(f"{API}/health?lang=bn", headers={"Accept-Language": "en"}).json()

    assert body["message"] == "সার্ভিস সচল আছে।"


# -- Validation errors --------------------------------------------------


def test_validation_errors_are_translated_with_their_context(
    client: TestClient,
) -> None:
    response = client.post(
        f"{API}/auth/login?lang=bn", json={"identifier": "", "password": "x"}
    )

    assert response.status_code == 422
    body = response.json()
    assert body["message"] == "জমা দেওয়া কিছু ঘরের তথ্য সঠিক নয়।"
    assert body["errors"] == [
        {
            "field": "body.identifier",
            "message": "কমপক্ষে 1 অক্ষরের হতে হবে।",
            "type": "string_too_short",
        }
    ]


def test_a_custom_validator_error_has_its_own_message(client: TestClient) -> None:
    response = client.post(
        f"{API}/auth/register",
        json={"full_name": "A", "identifier": "a@b.c", "password": "short"},
    )

    assert response.status_code == 422
    messages = {e["type"]: e["message"] for e in response.json()["errors"]}
    assert messages["password_too_short"] == "Password must be at least 8 characters."


def test_an_unlisted_validation_type_falls_back_to_the_generic_text(
    client: TestClient,
) -> None:
    assert validation_message("no_such_type", {}) == "This value is not valid."


def test_a_label_falls_back_to_the_records_own_text(client: TestClient) -> None:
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
