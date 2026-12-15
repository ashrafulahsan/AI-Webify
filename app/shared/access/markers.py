"""How every route declares who may call it.

Each route is exactly one of:

- **permission** - guarded by `require_permission` / `require_scoped`, on
  codes that exist in the role-permission catalogue. The default, and what
  any new endpoint is expected to be.
- **self-service** - `require_self_service`: still a catalogue permission,
  for `/my-*` routes that act only on the caller's own records.
- **own account** - `own_account()`: needs a signed-in caller and nothing
  else - their profile, sessions, inbox. A permission here would let an
  administrator stop someone signing out.
- **public** - `public()`: no sign-in at all - sign-in itself, the public
  catalogue, payment-gateway callbacks.

The two markers do nothing at run time. They exist so the exemption is
written at the route, where a reviewer sees it, and so the route audit in
`app.shared.access.audit` - run by the test suite - can tell a deliberate
exemption from a forgotten guard.
"""

from enum import StrEnum

from fastapi import Depends


class RoutePolicy(StrEnum):
    PERMISSION = "permission"
    SELF_SERVICE = "self_service"
    OWN_ACCOUNT = "own_account"
    PUBLIC = "public"


async def _public_route() -> None:
    """Marker: callable without signing in."""


async def _own_account_route() -> None:
    """Marker: needs a signed-in caller, and acts only on their own account."""


_public_route.route_policy = RoutePolicy.PUBLIC  # type: ignore[attr-defined]
_own_account_route.route_policy = RoutePolicy.OWN_ACCOUNT  # type: ignore[attr-defined]


def public() -> Depends:  # type: ignore[valid-type]
    """Declare a route (or router) public."""
    return Depends(_public_route)


def own_account() -> Depends:  # type: ignore[valid-type]
    """Declare a route (or router) as acting on the caller's own account.

    Pair it with `CurrentUser` in the handler - the marker does not check the
    token itself.
    """
    return Depends(_own_account_route)
