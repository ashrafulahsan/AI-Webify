"""Request language, and the messages the API speaks in it.

Two halves:

- **Language.** `LanguageMiddleware` resolves the request language once
  (`?lang=`, then `Accept-Language`, then the default) and keeps it in a
  `ContextVar`, so services and repositories can read it through
  `get_current_language()` without a request object.
- **Messages.** No user-facing text is written in code. Code names a
  translation key - `Message("users.created")` or `t("users.created")` - and
  the text is looked up in the `translations` table (through
  `app.core.catalog`) when the message is rendered, in the request language.

A `Message` is lazy: it is a key and parameters until something renders it,
so an exception raised deep in a service still comes out in the language of
the request that caught it. Parameters may themselves be messages, which is
how `errors.resource_not_found` says "User not found." in English and
"ব্যবহারকারী পাওয়া যায়নি।" in Bengali from one template per language.
"""

import logging
import re
from collections.abc import Mapping
from contextvars import ContextVar, Token
from enum import Enum
from typing import Any
from urllib.parse import parse_qs

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.types import Message as ASGIMessage

from app.core.catalog import catalog
from app.core.constants import (
    ACCEPT_LANGUAGE_HEADER,
    CONTENT_LANGUAGE_HEADER,
    DEFAULT_LANGUAGE,
    LANGUAGE_QUERY_PARAM,
    Language,
)
from app.shared.utils.language import resolve_language

logger = logging.getLogger(__name__)

_current_language: ContextVar[Language] = ContextVar(
    "current_language", default=DEFAULT_LANGUAGE
)

#: Key under which the resolved language is stashed on the ASGI scope.
SCOPE_LANGUAGE_KEY = "language"

#: Marks a nested message inside stored JSON (activity-log parameters).
STORED_MESSAGE_KEY = "$t"
#: Beside it, the text shown if no language has that key: `Message.label`.
STORED_FALLBACK_KEY = "fallback"


# -- Request language ----------------------------------------------------


def get_current_language() -> Language:
    """The language for the current request, or the default outside one."""
    return _current_language.get()


def set_current_language(language: Language) -> Token[Language]:
    """Set the current language, returning a token for `reset_language`."""
    return _current_language.set(language)


def reset_language(token: Token[Language]) -> None:
    _current_language.reset(token)


def language_from_scope(scope: Scope) -> Language:
    """Resolve the request language from a raw ASGI scope."""
    headers = {key.decode("latin-1").lower(): value for key, value in scope["headers"]}
    accept_language = headers.get(ACCEPT_LANGUAGE_HEADER)

    return resolve_language(
        requested=_query_language(scope.get("query_string", b"")),
        accept_language=accept_language.decode("latin-1") if accept_language else None,
    )


def _query_language(query_string: bytes) -> str | None:
    """Read `?lang=` out of the raw query string."""
    values = parse_qs(query_string.decode("latin-1")).get(LANGUAGE_QUERY_PARAM)
    return values[0] if values else None


# -- Messages ------------------------------------------------------------

#: `{name}` placeholders only. Deliberately not `str.format`: templates are
#: edited through the API, and format syntax such as `{user.__class__}` would
#: let a template reach into whatever object was passed as a parameter.
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def interpolate(template: str, params: Mapping[str, Any]) -> str:
    """Fill `{placeholders}`, leaving any without a value as they are.

    A translator who drops or misspells a placeholder should not break a
    response; the raw `{name}` showing through is the softer failure.
    """
    if not params:
        return template

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in params:
            logger.warning("Missing translation parameter '%s'", name)
            return match.group(0)
        return str(params[name])

    return _PLACEHOLDER.sub(substitute, template)


#: Joins a list parameter. Not translated: a comma reads in both languages,
#: and a sentence that needs "and" belongs in the template.
LIST_SEPARATOR = ", "


def _render_param(value: Any, language: Language) -> Any:
    if isinstance(value, Message):
        return value.render(language)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, list | tuple):
        return LIST_SEPARATOR.join(str(_render_param(item, language)) for item in value)
    return value


class Message:
    """A translation key and its parameters, rendered on demand.

    `str(message)` renders in the current request language;
    `message.render(language)` in a given one.
    """

    __slots__ = ("key", "params", "fallback")

    def __init__(self, key: str, /, **params: Any) -> None:
        self.key = key
        self.params = params
        #: Shown instead of the key when no language has it - see `label`.
        self.fallback: str | None = None

    @classmethod
    def label(cls, key: str, fallback: str) -> "Message":
        """A record's label: `key` in the reader's language, else `fallback`.

        For names kept in the table that may be missing from it - a role
        named only in Bengali, or one whose slug, and so its key, changed
        after a message mentioning it was stored. The record's own text then
        stands in, rather than the raw key.
        """
        message = cls(key)
        message.fallback = fallback
        return message

    def render(self, language: Language | None = None) -> str:
        language = language or get_current_language()
        template = catalog.lookup(self.key, language)

        if template is None:
            if self.fallback is not None:
                return self.fallback
            logger.warning("No translation for '%s'", self.key)
            return self.key

        return interpolate(
            template,
            {
                name: _render_param(value, language)
                for name, value in self.params.items()
            },
        )

    def __str__(self) -> str:
        return self.render()

    def __repr__(self) -> str:
        if not self.params:
            return f"Message({self.key!r})"
        rendered = ", ".join(f"{name}={value!r}" for name, value in self.params.items())
        return f"Message({self.key!r}, {rendered})"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Message):
            return NotImplemented
        return (self.key, self.params, self.fallback) == (
            other.key,
            other.params,
            other.fallback,
        )

    def __hash__(self) -> int:
        return hash(self.key)

    # -- Storage --------------------------------------------------------

    def to_params_json(self) -> dict[str, Any]:
        """Parameters in a JSON-safe form, nested messages kept as keys.

        Stored next to the key so the text can be rendered again later, in
        any language, from whatever the table says then.
        """
        return {name: _param_to_json(value) for name, value in self.params.items()}

    @classmethod
    def from_stored(cls, key: str, params: Mapping[str, Any] | None) -> "Message":
        """Rebuild a message from `key` plus `to_params_json()` output."""
        return cls(
            key,
            **{name: _param_from_json(value) for name, value in (params or {}).items()},
        )


def _param_to_json(value: Any) -> Any:
    if isinstance(value, Message):
        stored = {STORED_MESSAGE_KEY: value.key, "params": value.to_params_json()}
        if value.fallback is not None:
            stored[STORED_FALLBACK_KEY] = value.fallback
        return stored
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, list | tuple):
        return [_param_to_json(item) for item in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def _param_from_json(value: Any) -> Any:
    if isinstance(value, Mapping) and STORED_MESSAGE_KEY in value:
        message = Message.from_stored(
            str(value[STORED_MESSAGE_KEY]), value.get("params") or {}
        )
        if value.get(STORED_FALLBACK_KEY) is not None:
            message.fallback = str(value[STORED_FALLBACK_KEY])
        return message
    if isinstance(value, list):
        return [_param_from_json(item) for item in value]
    return value


#: Anything that becomes user-facing text: a message, or text that is
#: already final (a user's own data, an already rendered message).
Text = str | Message


def t(key: str, /, **params: Any) -> Message:
    """Shorthand for `Message(key, **params)`."""
    return Message(key, **params)


def translate(key: str, /, language: Language | None = None, **params: Any) -> str:
    """Render a key right away, in `language` or the request language."""
    return Message(key, **params).render(language)


def render(value: Text | None, language: Language | None = None) -> str | None:
    """Text as a string: messages are rendered, strings passed through."""
    if value is None:
        return None
    if isinstance(value, Message):
        return value.render(language)
    return value


def lookup_or(
    key: str, default: str | None, language: Language | None = None
) -> str | None:
    """The table's text for `key`, or `default` when no language has one.

    For labels of records - a role's name - where the record's own column is
    the last fallback rather than the key: a role created in Bengali has its
    name in the column even before anyone translates it.
    """
    value = catalog.lookup(key, language or get_current_language())
    return value if value is not None else default


def key_segment(value: str) -> str:
    """Turn a slug or name into a key segment: `super-admin` -> `super_admin`."""
    return re.sub(r"[^a-z0-9_]", "_", value.strip().lower())


# -- Middleware ----------------------------------------------------------


class LanguageMiddleware:
    """Resolve the request language and advertise it on the response.

    Also where the translation catalog is kept fresh: a request starts with
    a copy no older than the configured TTL.

    Written as raw ASGI rather than `BaseHTTPMiddleware` so the downstream
    application runs in the same task, which is what keeps the `ContextVar`
    visible to the endpoint and everything it calls.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        await catalog.ensure_fresh()

        language = language_from_scope(scope)
        scope[SCOPE_LANGUAGE_KEY] = language
        token = set_current_language(language)

        async def send_with_language(message: ASGIMessage) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.append(CONTENT_LANGUAGE_HEADER, language.value)
                # Responses differ by language, so a shared cache must key on
                # the header as well as the URL.
                headers.append("vary", "Accept-Language")
            await send(message)

        try:
            await self.app(scope, receive, send_with_language)
        finally:
            reset_language(token)
