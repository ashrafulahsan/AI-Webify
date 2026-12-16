"""Assertions shared by unit tests."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from app.core.exceptions import AppException
from app.core.i18n import Message


@contextmanager
def raises_message(exception: type[AppException], key: str) -> Iterator[None]:
    """Expect `exception`, carrying the translation key `key`.

    Asserting the key rather than the text keeps the test independent of the
    wording, which translators may change at any time.
    """
    with pytest.raises(exception) as caught:
        yield

    assert isinstance(caught.value.text, Message), caught.value.text
    assert caught.value.text.key == key
