"""Through the API: the request picks the language, errors arrive translated.

How a message renders is covered in `tests/unit/test_i18n.py`; these check
that the running application applies it to every response.
"""

from fastapi.testclient import TestClient

from tests.integration.support import API

# -- Choosing the language ----------------------------------------------


def test_the_header_chooses_the_response_language(client: TestClient) -> None:
    english = client.get(f"{API}/nope").json()
    bengali = client.get(f"{API}/nope", headers={"Accept-Language": "bn"}).json()

    assert english["message"] == "The requested resource was not found."
    assert bengali["message"] == "অনুরোধ করা রিসোর্সটি পাওয়া যায়নি।"


def test_the_query_parameter_beats_the_header(client: TestClient) -> None:
    body = client.get(f"{API}/health?lang=bn", headers={"Accept-Language": "en"}).json()

    assert body["message"] == "সার্ভিস সচল আছে।"


def test_the_response_names_its_language(client: TestClient) -> None:
    response = client.get(f"{API}/health?lang=bn")

    assert response.headers["Content-Language"] == "bn"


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
