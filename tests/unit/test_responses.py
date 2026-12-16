"""The response envelope, pagination maths, and the exception hierarchy."""

import pytest

from app.core.constants import ErrorCode, Language
from app.core.exceptions import (
    AppException,
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    TooManyRequestsException,
    UnauthorizedException,
    ValidationException,
)
from app.core.i18n import Message, reset_language, set_current_language
from app.shared.schemas.pagination import Page
from app.shared.schemas.response import (
    created_response,
    deleted_response,
    error_response,
    paginated_response,
    success_response,
)
from app.shared.utils.pagination import calculate_offset, calculate_total_pages

# -- Envelope -------------------------------------------------------------


def test_a_success_carries_data_and_a_default_message() -> None:
    body = success_response({"id": 1})

    assert body.success is True
    assert body.data == {"id": 1}
    assert body.message == "Request completed successfully."


def test_created_and_deleted_have_their_own_messages() -> None:
    assert created_response({"id": 1}).message != success_response().message
    deleted = deleted_response()
    assert deleted.data is None
    assert deleted.message != success_response().message


def test_messages_render_in_the_request_language() -> None:
    token = set_current_language(Language.BN)
    try:
        assert success_response(message=Message("health.healthy")).message == (
            "সার্ভিস সচল আছে।"
        )
    finally:
        reset_language(token)


def test_an_error_is_a_json_ready_envelope() -> None:
    body = error_response(Message("errors.forbidden"), ErrorCode.FORBIDDEN)

    assert body["success"] is False
    assert body["error_code"] == "FORBIDDEN"
    assert body["data"] is None
    assert isinstance(body["message"], str)


class _Page:
    def __init__(self, page: int, page_size: int) -> None:
        self.page = page
        self.page_size = page_size


def test_a_page_knows_where_it_is() -> None:
    body = paginated_response(["a", "b"], total_items=5, pagination=_Page(2, 2))

    meta = body.data.meta
    assert (meta.total_pages, meta.has_next, meta.has_previous) == (3, True, True)
    assert body.data.items == ["a", "b"]


def test_the_last_and_only_pages() -> None:
    last = Page.create(["e"], total_items=5, page=3, page_size=2).meta
    empty = Page.create([], total_items=0, page=1, page_size=20).meta

    assert not last.has_next and last.has_previous
    assert empty.total_pages == 0 and not empty.has_next and not empty.has_previous


@pytest.mark.parametrize(
    ("page", "size", "offset"), [(1, 20, 0), (2, 20, 20), (5, 10, 40)]
)
def test_offsets(page: int, size: int, offset: int) -> None:
    assert calculate_offset(page, size) == offset


@pytest.mark.parametrize(
    "call",
    [
        lambda: calculate_offset(0, 20),
        lambda: calculate_offset(1, 0),
        lambda: calculate_total_pages(-1, 20),
    ],
)
def test_impossible_pages_are_refused(call) -> None:
    with pytest.raises(ValueError):
        call()


# -- Exceptions -----------------------------------------------------------


@pytest.mark.parametrize(
    ("exception", "status", "code"),
    [
        (BadRequestException, 400, ErrorCode.BAD_REQUEST),
        (UnauthorizedException, 401, ErrorCode.UNAUTHORIZED),
        (ForbiddenException, 403, ErrorCode.FORBIDDEN),
        (NotFoundException, 404, ErrorCode.NOT_FOUND),
        (ConflictException, 409, ErrorCode.CONFLICT),
        (ValidationException, 422, ErrorCode.VALIDATION_ERROR),
        (TooManyRequestsException, 429, ErrorCode.RATE_LIMITED),
    ],
)
def test_each_exception_has_its_status_and_code(
    exception: type[AppException], status: int, code: ErrorCode
) -> None:
    error = exception()

    assert error.status_code == status
    assert error.error_code is code
    assert isinstance(error.text, Message)
    assert error.text.key == exception.message_key


def test_an_unauthorized_answer_asks_for_a_bearer_token() -> None:
    assert UnauthorizedException().headers == {"WWW-Authenticate": "Bearer"}


def test_not_found_names_the_missing_thing_in_each_language() -> None:
    error = NotFoundException("role")

    assert error.text.render(Language.EN) == "Role not found."
    assert error.text.render(Language.BN) == "রোল পাওয়া যায়নি।"


def test_an_exception_keeps_the_message_it_was_given() -> None:
    error = ConflictException(Message("users.email_taken", email="a@b.c"))

    assert error.text == Message("users.email_taken", email="a@b.c")
    assert "a@b.c" in error.text.render(Language.EN)
