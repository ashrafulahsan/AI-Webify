"""Application exception hierarchy and the handlers that render it.

Services raise these instead of `HTTPException`, which keeps HTTP concerns out
of the business layer. The handlers registered here turn every failure - ours,
FastAPI's, Pydantic's and unexpected ones - into the standard error envelope.

Every message is a translation key. An exception carries a `Message`, not
text, and is rendered by the handler in the language of the request that
caught it; with no message given, the class's `message_key` is used.
Validation errors are translated the same way: Pydantic's error type becomes
`validation.<type>`, its context the template's parameters.
"""

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.catalog import catalog
from app.core.config import settings
from app.core.constants import ErrorCode
from app.core.i18n import (
    SCOPE_LANGUAGE_KEY,
    Message,
    Text,
    get_current_language,
    key_segment,
    render,
)
from app.shared.schemas.response import ErrorDetail, error_response

logger = logging.getLogger(__name__)


class AppException(Exception):
    """Base class for every expected application failure."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: ErrorCode = ErrorCode.INTERNAL_ERROR
    message_key: str = "errors.internal"

    def __init__(
        self,
        message: Text | None = None,
        *,
        error_code: ErrorCode | None = None,
        errors: list[ErrorDetail] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.text: Text = message if message is not None else Message(self.message_key)
        self.error_code = error_code or self.error_code
        self.errors = errors
        self.headers = headers
        super().__init__(self.text)

    @property
    def message(self) -> str:
        """The message, rendered in the current request language."""
        return render(self.text) or ""

    def __str__(self) -> str:
        return self.message


class BadRequestException(AppException):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = ErrorCode.BAD_REQUEST
    message_key = "errors.bad_request"


class UnauthorizedException(AppException):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = ErrorCode.UNAUTHORIZED
    message_key = "errors.unauthorized"

    def __init__(self, message: Text | None = None, **kwargs: Any) -> None:
        kwargs.setdefault("headers", {"WWW-Authenticate": "Bearer"})
        super().__init__(message, **kwargs)


class ForbiddenException(AppException):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = ErrorCode.FORBIDDEN
    message_key = "errors.forbidden"


class NotFoundException(AppException):
    """A missing record.

    `resource` names what was missing as a `resources.*` key segment -
    `NotFoundException("user")` reads "User not found." - so the noun is
    translated along with the sentence.
    """

    status_code = status.HTTP_404_NOT_FOUND
    error_code = ErrorCode.NOT_FOUND
    message_key = "errors.not_found"

    def __init__(
        self,
        resource: str | None = None,
        message: Text | None = None,
        **kwargs: Any,
    ) -> None:
        if message is None and resource is not None:
            message = Message(
                "errors.resource_not_found", resource=resource_label(resource)
            )
        super().__init__(message, **kwargs)


class ConflictException(AppException):
    status_code = status.HTTP_409_CONFLICT
    error_code = ErrorCode.CONFLICT
    message_key = "errors.conflict"


class ValidationException(AppException):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = ErrorCode.VALIDATION_ERROR
    message_key = "errors.validation_failed"


class TooManyRequestsException(AppException):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = ErrorCode.RATE_LIMITED
    message_key = "errors.rate_limited"


class ServiceUnavailableException(AppException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = ErrorCode.SERVICE_UNAVAILABLE
    message_key = "errors.service_unavailable"


def resource_label(resource: str) -> Message:
    """The translated noun for a resource: `"user"` -> `resources.user`."""
    return Message(f"resources.{key_segment(resource)}")


# -- Handlers -----------------------------------------------------------

_STATUS_TO_ERROR_CODE: dict[int, ErrorCode] = {
    status.HTTP_400_BAD_REQUEST: ErrorCode.BAD_REQUEST,
    status.HTTP_401_UNAUTHORIZED: ErrorCode.UNAUTHORIZED,
    status.HTTP_403_FORBIDDEN: ErrorCode.FORBIDDEN,
    status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND,
    status.HTTP_405_METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
    status.HTTP_409_CONFLICT: ErrorCode.CONFLICT,
    status.HTTP_422_UNPROCESSABLE_CONTENT: ErrorCode.VALIDATION_ERROR,
    status.HTTP_429_TOO_MANY_REQUESTS: ErrorCode.RATE_LIMITED,
    status.HTTP_503_SERVICE_UNAVAILABLE: ErrorCode.SERVICE_UNAVAILABLE,
}

_ERROR_CODE_TO_KEY: dict[ErrorCode, str] = {
    ErrorCode.BAD_REQUEST: "errors.bad_request",
    ErrorCode.UNAUTHORIZED: "errors.unauthorized",
    ErrorCode.FORBIDDEN: "errors.forbidden",
    ErrorCode.NOT_FOUND: "errors.not_found",
    ErrorCode.METHOD_NOT_ALLOWED: "errors.method_not_allowed",
    ErrorCode.CONFLICT: "errors.conflict",
    ErrorCode.VALIDATION_ERROR: "errors.validation_failed",
    ErrorCode.RATE_LIMITED: "errors.rate_limited",
    ErrorCode.SERVICE_UNAVAILABLE: "errors.service_unavailable",
    ErrorCode.INTERNAL_ERROR: "errors.internal",
}

#: Used for a validation error whose type has no `validation.*` entry.
GENERIC_VALIDATION_KEY = "validation.invalid"


def _error_code_for(status_code: int) -> ErrorCode:
    """Map an HTTP status onto an error code, defaulting by status class."""
    if status_code in _STATUS_TO_ERROR_CODE:
        return _STATUS_TO_ERROR_CODE[status_code]
    return (
        ErrorCode.BAD_REQUEST if 400 <= status_code < 500 else ErrorCode.INTERNAL_ERROR
    )


def _context_params(context: Any) -> dict[str, Any]:
    """Pydantic's error context as template parameters.

    Only plain values are kept - `value_error` puts the exception object
    itself in the context, and its English text is exactly what is being
    replaced.
    """
    if not isinstance(context, dict):
        return {}
    return {
        name: value
        for name, value in context.items()
        if isinstance(value, str | int | float | bool)
    }


def validation_message(error_type: str | None, context: Any) -> str:
    """Translate one Pydantic error through `validation.<type>`."""
    language = get_current_language()
    key = f"validation.{error_type}" if error_type else GENERIC_VALIDATION_KEY

    if catalog.lookup(key, language) is None:
        key = GENERIC_VALIDATION_KEY

    return Message(key, **_context_params(context)).render(language)


def _to_error_details(raw_errors: list[dict[str, Any]]) -> list[ErrorDetail]:
    """Flatten Pydantic's error list into the API's `errors` shape."""
    details: list[ErrorDetail] = []
    for error in raw_errors:
        location = [str(part) for part in error.get("loc", ())]
        error_type = str(error["type"]) if error.get("type") else None
        details.append(
            ErrorDetail(
                field=".".join(location) or None,
                message=validation_message(error_type, error.get("ctx")),
                type=error_type,
            )
        )
    return details


async def app_exception_handler(_: Request, exc: AppException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=error_response(
            message=exc.message, error_code=exc.error_code, errors=exc.errors
        ),
        headers=exc.headers,
    )


async def http_exception_handler(
    _: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Render FastAPI's own aborts (404 routing, 405, security guards).

    Their `detail` is Starlette's English text, so it is replaced by the
    translated message for the status - unless the detail is a `Message`.
    """
    error_code = _error_code_for(exc.status_code)
    detail = exc.detail
    message = (
        detail.render()
        if isinstance(detail, Message)
        else Message(_ERROR_CODE_TO_KEY[error_code]).render()
    )

    return JSONResponse(
        status_code=exc.status_code,
        content=error_response(message=message, error_code=error_code),
        headers=getattr(exc, "headers", None),
    )


async def validation_exception_handler(
    _: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=error_response(
            message=Message("errors.request_validation_failed").render(),
            error_code=ErrorCode.VALIDATION_ERROR,
            errors=_to_error_details(list(exc.errors())),
        ),
    )


async def pydantic_validation_exception_handler(
    _: Request, exc: ValidationError
) -> JSONResponse:
    """Catch model validation raised outside request parsing (e.g. in services)."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=error_response(
            message=Message("errors.validation_failed").render(),
            error_code=ErrorCode.VALIDATION_ERROR,
            errors=_to_error_details(list(exc.errors())),  # type: ignore[arg-type]
        ),
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last resort: log the traceback, never leak internals to the client.

    In debug the exception is added under `errors`, for the developer; the
    message stays the translated one either way. This handler runs outside
    the language middleware, so the language is read from the scope it left.
    """
    logger.exception(
        "Unhandled error on %s %s", request.method, request.url.path, exc_info=exc
    )
    errors = (
        [ErrorDetail(message=f"{type(exc).__name__}: {exc}", type="exception")]
        if settings.debug
        else None
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=error_response(
            message=Message("errors.unexpected").render(
                request.scope.get(SCOPE_LANGUAGE_KEY)
            ),
            error_code=ErrorCode.INTERNAL_ERROR,
            errors=errors,
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Wire every handler onto the application."""
    app.add_exception_handler(AppException, app_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(ValidationError, pydantic_validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
