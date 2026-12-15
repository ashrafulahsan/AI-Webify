"""Standard API response envelopes used by every endpoint.

The helpers take a `Message` (or text that is already final) and render it in
the request language, so a router writes `success_response(user,
Message("users.fetched"))` and the client reads the wording the
`translations` table holds for its language.
"""

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

from app.core.constants import ErrorCode
from app.core.i18n import Message, Text, render
from app.shared.schemas.pagination import Page, SupportsPagination

T = TypeVar("T")

SUCCESS_KEY = "messages.success"
CREATED_KEY = "messages.created"
DELETED_KEY = "messages.deleted"
ERROR_KEY = "errors.internal"


class APIResponse(BaseModel, Generic[T]):
    """Uniform success envelope: `{success, message, data}`."""

    success: bool = Field(default=True, description="Whether the request succeeded.")
    message: str = Field(
        default="", description="Human readable result message, translated."
    )
    data: T | None = Field(default=None, description="Response payload.")


class ErrorDetail(BaseModel):
    """A single field level problem, used for validation failures."""

    field: str | None = Field(default=None, description="Offending field path.")
    message: str = Field(description="What went wrong with this field, translated.")
    type: str | None = Field(default=None, description="Machine readable error type.")


class ErrorResponse(BaseModel):
    """Uniform failure envelope.

    Keeps the `{success, message, data}` shape and adds `error_code` plus an
    optional `errors` list so clients can map failures onto form fields.
    """

    success: bool = Field(default=False)
    message: str = Field(default="")
    data: None = Field(default=None)
    error_code: ErrorCode = Field(default=ErrorCode.INTERNAL_ERROR)
    errors: list[ErrorDetail] | None = Field(default=None)


def _text(message: Text | None, default_key: str) -> str:
    return render(message if message is not None else Message(default_key)) or ""


def success_response(
    data: T | None = None, message: Text | None = None
) -> APIResponse[T]:
    """Build a successful `APIResponse` envelope."""
    return APIResponse[T](success=True, message=_text(message, SUCCESS_KEY), data=data)


def created_response(data: T, message: Text | None = None) -> APIResponse[T]:
    """Envelope for a 201. The status code is set on the route decorator."""
    return APIResponse[T](success=True, message=_text(message, CREATED_KEY), data=data)


def deleted_response(message: Text | None = None) -> APIResponse[None]:
    """Envelope for a delete, where there is no payload to return."""
    return APIResponse[None](
        success=True, message=_text(message, DELETED_KEY), data=None
    )


def paginated_response(
    items: list[T],
    total_items: int,
    pagination: SupportsPagination,
    message: Text | None = None,
) -> APIResponse[Page[T]]:
    """Envelope wrapping a page of results and its metadata.

    `total_items` is the count of every row matching the query, not the
    length of `items` - the repository returns both.
    """
    return APIResponse[Page[T]](
        success=True,
        message=_text(message, SUCCESS_KEY),
        data=Page[T].from_params(items, total_items, pagination),
    )


def error_response(
    message: Text | None = None,
    error_code: ErrorCode = ErrorCode.INTERNAL_ERROR,
    errors: list[ErrorDetail] | None = None,
) -> dict[str, Any]:
    """Build a failure envelope as a JSON-ready dict."""
    return ErrorResponse(
        message=_text(message, ERROR_KEY), error_code=error_code, errors=errors
    ).model_dump(mode="json")
