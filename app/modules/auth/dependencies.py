"""Dependencies that resolve the caller of a request.

`CurrentUser` is the one most routes want: it requires a valid access token
and hands back the `User` behind it. The guard factories build on it to
express "this route needs a permission" declaratively, in the signature, so
the check cannot be forgotten inside a handler body.
"""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.context import bind_access, bind_actor, client_ip
from app.core.dependencies import DbSession
from app.core.exceptions import ForbiddenException, UnauthorizedException
from app.core.i18n import Message
from app.modules.auth.constants import (
    DEVICE_ID_HEADER,
    DEVICE_ID_MAX_LENGTH,
    DEVICE_SIGNATURE_HEADER,
    DEVICE_SIGNATURE_MAX_LENGTH,
)
from app.modules.auth.schemas.auth import SessionContext
from app.modules.auth.services.auth import AuthService
from app.modules.users.models.user import User
from app.shared.access.markers import RoutePolicy
from app.shared.access.scopes import Access

#: `auto_error=False` so a missing header reaches our own handler and comes
#: back in the project's error envelope, rather than Starlette's bare `detail`.
bearer_scheme = HTTPBearer(
    scheme_name="Bearer",
    description="Paste the `access_token` returned by `/auth/login`.",
    auto_error=False,
)

Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]


async def get_current_user(db: DbSession, credentials: Credentials) -> User:
    """The signed-in user, or a 401."""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedException(Message("auth.token_required"))

    user = await AuthService(db).authenticate(credentials.credentials)

    # Who the caller is only becomes known here, after the middleware has
    # built the rest of the request context. Binding it now is what lets a
    # service - which never sees the request - record the name and roles
    # behind the action. FastAPI resolves async dependencies in the same task
    # as the endpoint, so this is the context every service goes on to read.
    bind_actor(user)

    return user


async def get_optional_user(db: DbSession, credentials: Credentials) -> User | None:
    """The signed-in user if there is one, otherwise `None`.

    For endpoints that serve anonymous callers but tailor the response when
    they can - a published page that also shows draft controls to an editor.
    An invalid token is still rejected: silently treating a bad token as
    anonymous would hide expiry bugs from clients.
    """
    if credentials is None or not credentials.credentials:
        return None

    user = await AuthService(db).authenticate(credentials.credentials)
    bind_actor(user)

    return user


def get_session_context(request: Request) -> SessionContext:
    """Where the request came from, recorded against the session it opens.

    `X-Forwarded-For` holds a comma-separated chain when proxies are in play;
    the first entry is the client. Only trustworthy behind a proxy that
    rewrites the header - it is used for recognising your own sessions, never
    for an access decision.
    """
    user_agent = request.headers.get("user-agent")
    device_id = (request.headers.get(DEVICE_ID_HEADER) or "").strip()
    signature = (request.headers.get(DEVICE_SIGNATURE_HEADER) or "").strip()

    return SessionContext(
        user_agent=user_agent[:255] if user_agent else None,
        device_id=device_id[:DEVICE_ID_MAX_LENGTH] or None,
        device_signature=signature[:DEVICE_SIGNATURE_MAX_LENGTH] or None,
        # One definition of "which address the caller is at", shared with the
        # activity log - a session and an audit entry disagreeing about where
        # a request came from would be worse than either being wrong.
        ip_address=client_ip(
            dict(request.headers),
            request.client.host if request.client else None,
        ),
    )


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
SessionContextDep = Annotated[SessionContext, Depends(get_session_context)]


# -- Authorization guards -----------------------------------------------

UserDependency = Callable[[User], Coroutine[Any, Any, User]]
AccessDependency = Callable[[User], Coroutine[Any, Any, Access]]


def _refuse(codes: tuple[str, ...], held: set[str], require_all: bool) -> None:
    missing = sorted(set(codes) - held)
    if len(missing) == 1:
        raise ForbiddenException(
            Message("auth.permission_required", permission=missing[0])
        )

    key = (
        "auth.permissions_required_all"
        if require_all
        else "auth.permissions_required_any"
    )
    raise ForbiddenException(Message(key, permissions=missing))


def _check(user: User, codes: tuple[str, ...], require_all: bool) -> list[Access]:
    """Every code the caller passed on, at its scope - or a 403."""
    scopes = user.permission_scopes
    passed = [
        Access(user=user, code=code, scope=scopes[code])
        for code in codes
        if code in scopes
    ]

    satisfied = len(passed) == len(codes) if require_all else bool(passed)
    if not satisfied:
        _refuse(codes, set(scopes), require_all)

    return passed


def _tag(guard: Any, policy: RoutePolicy, codes: tuple[str, ...]) -> None:
    """Label a guard with what it enforces, for the route audit to read."""
    guard.route_policy = policy
    guard.permission_codes = codes


def require_permission(*codes: str, require_all: bool = True) -> UserDependency:
    """Build a dependency demanding permissions, e.g. `user.create`.

        @router.post("", dependencies=[Depends(require_permission("user.create"))])

    Defaults to requiring every code listed; pass `require_all=False` when any
    one of them is enough.

    Also records, for the rest of the request, the scope each code was passed
    at. That is what scopes the endpoint's data: every query on a model those
    codes govern is narrowed to the rows the grant reaches - see
    `app.shared.access.enforcement`. Nothing else is needed in the handler.
    """

    async def guard(user: CurrentUser) -> User:
        for access in _check(user, codes, require_all):
            bind_access(access)

        return user

    _tag(guard, RoutePolicy.PERMISSION, codes)
    return guard


def require_scoped(code: str) -> AccessDependency:
    """`require_permission(code)`, handing the `Access` to the handler.

        @router.get("")
        async def list_orders(
            access: Annotated[Access, Depends(require_scoped("order.view"))],
        ): ...

    For a handler that needs to know the scope itself - to choose a response,
    or to apply a rule to a query the automatic filter cannot see. The scope
    is recorded for the request either way.
    """

    async def guard(user: CurrentUser) -> Access:
        (access,) = _check(user, (code,), require_all=True)
        bind_access(access)
        return access

    _tag(guard, RoutePolicy.PERMISSION, (code,))
    return guard


def require_self_service(code: str) -> UserDependency:
    """Demand `code` for a self-service route, without scoping its data.

    For the `/my-*` routes, which only ever act on the caller's own records
    and say so by taking the user id from the token. They still need a
    permission - an administrator can take a self-service feature away from
    a role - but recording a scope would narrow the shared catalogue those
    routes also read (the plans on offer, the templates to choose from) to
    rows the caller *owns*, which is nothing.
    """

    async def guard(user: CurrentUser) -> User:
        _check(user, (code,), require_all=True)
        return user

    _tag(guard, RoutePolicy.SELF_SERVICE, (code,))
    return guard
