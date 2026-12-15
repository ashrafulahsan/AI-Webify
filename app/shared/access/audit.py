"""Check that every route declares its access policy, in catalogue terms.

Walks the API's routers - including router-level dependencies, which FastAPI
applies lazily in this version and so are not on the route itself - and reads
the policy each guard and marker is tagged with (see `markers`). The test
suite runs `audit()` and fails on any problem, which is what makes "every
endpoint is in the role-permission database" hold for endpoints added later:

- a route with no guard and no marker fails;
- a route guarded by a code missing from `SYSTEM_PERMISSIONS` fails - and
  every code there is synced into the database on startup;
- an `own_account` route that does not require a signed-in user fails.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter
from fastapi.dependencies.utils import get_dependant
from fastapi.params import Depends
from fastapi.routing import APIRoute

from app.shared.access.markers import RoutePolicy


@dataclass
class RouteRecord:
    method: str
    path: str
    endpoint: str
    policies: set[RoutePolicy] = field(default_factory=set)
    codes: set[str] = field(default_factory=set)
    signed_in: bool = False

    @property
    def label(self) -> str:
        return f"{self.method} {self.path} ({self.endpoint})"


def _inspect(call: Callable[..., Any], record: RouteRecord, seen: set[int]) -> None:
    if id(call) in seen:
        return
    seen.add(id(call))

    policy = getattr(call, "route_policy", None)
    if policy is not None:
        record.policies.add(RoutePolicy(policy))
        record.codes |= set(getattr(call, "permission_codes", ()))

    if getattr(call, "__name__", "") == "get_current_user":
        record.signed_in = True

    try:
        dependant = get_dependant(path="/", call=call)
    except Exception:  # noqa: BLE001 - not every callable is introspectable
        return

    for sub in dependant.dependencies:
        if sub.call is not None:
            _inspect(sub.call, record, seen)


def _walk(
    router: APIRouter, prefix: str, inherited: list[Depends]
) -> Iterable[tuple[str, APIRoute, list[Depends]]]:
    for route in router.routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            context = route.include_context  # type: ignore[attr-defined]
            yield from _walk(
                included,
                prefix + context.prefix,
                inherited + list(context.dependencies) + list(included.dependencies),
            )
        elif isinstance(route, APIRoute):
            yield prefix, route, inherited


def collect(router: APIRouter, prefix: str = "") -> list[RouteRecord]:
    """One record per method of every route under `router`."""
    records = []

    for route_prefix, route, inherited in _walk(
        router, prefix, list(router.dependencies)
    ):
        template = RouteRecord(
            method="",
            path=route_prefix + route.path,
            endpoint=f"{route.endpoint.__module__}.{route.endpoint.__name__}",
        )
        seen: set[int] = set()
        for dependency in [*inherited, *route.dependencies]:
            if dependency.dependency is not None:
                _inspect(dependency.dependency, template, seen)
        _inspect(route.endpoint, template, seen)

        for method in sorted(route.methods or ()):
            records.append(
                RouteRecord(
                    method=method,
                    path=template.path,
                    endpoint=template.endpoint,
                    policies=set(template.policies),
                    codes=set(template.codes),
                    signed_in=template.signed_in,
                )
            )

    return records


def audit(router: APIRouter, catalogue: set[str], prefix: str = "") -> list[str]:
    """Everything wrong with how `router`'s routes declare access."""
    problems = []

    for record in collect(router, prefix):
        if not record.policies:
            problems.append(
                f"{record.label}: no access policy. Guard it with a permission, "
                "or mark it `public()` / `own_account()`."
            )
            continue

        unknown = record.codes - catalogue
        if unknown:
            problems.append(
                f"{record.label}: uses {', '.join(sorted(unknown))}, which "
                "SYSTEM_PERMISSIONS does not define."
            )

        if RoutePolicy.OWN_ACCOUNT in record.policies and not record.signed_in:
            problems.append(
                f"{record.label}: marked own_account but takes no CurrentUser."
            )

    return problems


@dataclass(frozen=True)
class EndpointEntry:
    """One method of one route, as the role-permission screens list it."""

    group: str
    method: str
    path: str
    summary: str
    #: How the route is reached: `permission`, `self_service`, `own_account`
    #: (any signed-in caller) or `public`.
    access: RoutePolicy
    #: The permissions it requires - empty for own-account and public routes.
    codes: tuple[str, ...]


def _access_of(policies: set[RoutePolicy], codes: set[str]) -> RoutePolicy:
    if codes:
        if RoutePolicy.SELF_SERVICE in policies:
            return RoutePolicy.SELF_SERVICE
        return RoutePolicy.PERMISSION
    if RoutePolicy.OWN_ACCOUNT in policies:
        return RoutePolicy.OWN_ACCOUNT
    return RoutePolicy.PUBLIC


def endpoint_catalogue(router: APIRouter, prefix: str = "") -> list[EndpointEntry]:
    """Every endpoint under `router`, grouped by Swagger tag, in a stable order.

    Read from the routers on each call, so the list is always the running
    code's - a new endpoint appears in it the moment it is mounted.
    """
    entries = []

    for route_prefix, route, inherited in _walk(
        router, prefix, list(router.dependencies)
    ):
        record = RouteRecord(method="", path=route_prefix + route.path, endpoint="")
        seen: set[int] = set()
        for dependency in [*inherited, *route.dependencies]:
            if dependency.dependency is not None:
                _inspect(dependency.dependency, record, seen)
        _inspect(route.endpoint, record, seen)

        group = str(route.tags[0]) if route.tags else "Other"
        summary = route.summary or route.name.replace("_", " ").capitalize()
        access = _access_of(record.policies, record.codes)
        for method in sorted(route.methods or ()):
            entries.append(
                EndpointEntry(
                    group=group,
                    method=method,
                    path=record.path,
                    summary=summary,
                    access=access,
                    codes=tuple(sorted(record.codes)),
                )
            )

    return sorted(entries, key=lambda e: (e.group, e.path, e.method))
