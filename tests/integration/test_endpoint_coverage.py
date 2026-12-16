"""Every endpoint has a test that calls it successfully.

A new feature is not done until its endpoints are tested, and this is what
holds that line: after the whole integration suite has run, every operation
in the OpenAPI schema must have been called at least once *and* answered
with a success (status below 400). Testing only the refusals does not count.

Runs last, and only judges a full, green run: when tests were picked by
file, name or marker, or one failed, it skips rather than blame endpoints
whose tests simply did not run.
"""

import re
from functools import cache

import pytest

from app.main import app
from tests.integration.support import RECORDED_CALLS, RUN_STATE

pytestmark = pytest.mark.run_last

Operation = tuple[str, str]

#: Operations allowed to go without a successful test, each with the reason.
#: Keep this empty: an entry is a gap in the suite, written down.
EXEMPT: dict[Operation, str] = {}


@cache
def _pattern(template: str) -> re.Pattern[str]:
    return re.compile("^" + re.sub(r"\{[^}/]+\}", "[^/]+", template) + "$")


def _operations() -> list[Operation]:
    return [
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    ]


def _answered(operations: list[Operation]) -> dict[Operation, set[int]]:
    """The statuses each operation answered with, from the recorded calls."""
    statuses: dict[Operation, set[int]] = {operation: set() for operation in operations}

    for method, path, status in RECORDED_CALLS:
        matches = [
            operation
            for operation in operations
            if operation[0] == method and _pattern(operation[1]).match(path)
        ]
        if matches:
            # `/users/me` matches `/users/{user_id}` too: the literal route,
            # with the fewest parameters, is the one that served it.
            statuses[min(matches, key=lambda op: op[1].count("{"))].add(status)

    return statuses


def test_every_endpoint_has_a_passing_test(request: pytest.FixtureRequest) -> None:
    state = request.config.stash[RUN_STATE]
    if not state.full_run:
        pytest.skip("Judged only when the whole integration suite runs.")
    if state.failed:
        pytest.skip("Integration tests failed; endpoint coverage is judged when green.")

    gaps = []
    for (method, path), statuses in sorted(_answered(_operations()).items()):
        if (method, path) in EXEMPT or any(status < 400 for status in statuses):
            continue
        seen = f"only answered {sorted(statuses)}" if statuses else "never called"
        gaps.append(f"  {method:6} {path}  - {seen}")

    assert not gaps, (
        "These endpoints have no integration test that calls them successfully. "
        "Add one for each (tests/integration/test_<module>.py):\n" + "\n".join(gaps)
    )


def test_no_exemption_is_stale() -> None:
    """An exemption for an endpoint that no longer exists is just noise."""
    assert set(EXEMPT) <= set(_operations())
