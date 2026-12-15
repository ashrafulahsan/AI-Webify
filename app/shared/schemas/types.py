"""Field types whose validation errors are translated.

Pydantic's own `EmailStr` reports a bad address as a generic `value_error`
with the email-validator library's English explanation in it, which cannot be
looked up in the `translations` table. `Email` checks the same thing and
reports `email_invalid`, which can (`validation.email_invalid`).
"""

from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, Field
from pydantic_core import PydanticCustomError

EMAIL_MAX_LENGTH = 255


def _check_email(value: str) -> str:
    try:
        result = validate_email(value.strip(), check_deliverability=False)
    except EmailNotValidError:
        raise PydanticCustomError(
            "email_invalid", "Enter a valid email address."
        ) from None
    return result.normalized


#: An email address, syntax-checked (no DNS lookup) and normalized.
Email = Annotated[
    str,
    Field(max_length=EMAIL_MAX_LENGTH, json_schema_extra={"format": "email"}),
    AfterValidator(_check_email),
]
