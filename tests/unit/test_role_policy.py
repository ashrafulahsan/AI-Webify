"""The rank policy: nobody hands out, grants or manages beyond their own rank.

`app/modules/roles/policy.py` decides *which* roles, grants and accounts a
caller may touch, once a permission has said *whether* they may at all.
"""

import pytest

from app.core.exceptions import ForbiddenException
from app.core.i18n import Message
from app.modules.permissions.constants import DataScope
from app.modules.roles.policy import (
    beyond_holder,
    ensure_can_choose_roles,
    ensure_can_grant,
    ensure_can_hand_out,
    ensure_can_manage,
    ensure_level_below,
    ensure_outranks,
)
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message


def refused_with(key: str):
    return raises_message(ForbiddenException, key)


ADMIN_LEVEL = 90


@pytest.fixture
def admin():
    return make_user(
        make_role(
            "admin",
            level=ADMIN_LEVEL,
            grants={"user.view": DataScope.ALL, "role.assign": DataScope.ALL},
        )
    )


# -- Grants ---------------------------------------------------------------


def test_grants_within_your_own_are_allowed(admin) -> None:
    assert beyond_holder(admin, {"user.view": DataScope.OWN}) == []
    ensure_can_grant(admin, {"user.view": DataScope.ALL})


def test_a_permission_you_do_not_hold_cannot_be_granted(admin) -> None:
    assert beyond_holder(admin, {"user.delete": DataScope.ALL}) == ["user.delete"]

    with refused_with("roles.policy.grant_beyond_own"):
        ensure_can_grant(admin, {"user.delete": DataScope.ALL})


def test_a_scope_wider_than_yours_cannot_be_granted() -> None:
    narrow = make_user(make_role(grants={"user.view": DataScope.OWN}))

    [beyond] = beyond_holder(narrow, {"user.view": DataScope.ALL})

    assert isinstance(beyond, Message)
    assert beyond.key == "roles.policy.wider_scope"
    assert beyond.params["code"] == "user.view"


def test_two_roles_give_the_wider_scope() -> None:
    user = make_user(
        make_role("own", grants={"user.view": DataScope.OWN}),
        make_role("all", grants={"user.view": DataScope.ALL}),
    )

    assert beyond_holder(user, {"user.view": DataScope.ALL}) == []


# -- Handing out roles ------------------------------------------------------


def test_a_role_at_or_below_your_level_can_be_handed_out(admin) -> None:
    ensure_can_hand_out(admin, [make_role(level=ADMIN_LEVEL, grants=["user.view"])])


def test_a_role_above_your_level_cannot_be_handed_out(admin) -> None:
    with refused_with("roles.policy.assign_outranks"):
        ensure_can_hand_out(admin, [make_role(level=ADMIN_LEVEL + 1)])


def test_a_role_granting_more_than_you_hold_cannot_be_handed_out(admin) -> None:
    with refused_with("roles.policy.assign_grants_beyond"):
        ensure_can_hand_out(admin, [make_role(level=10, grants=["user.delete"])])


def test_choosing_a_new_accounts_roles_needs_role_assign() -> None:
    no_assign = make_user(make_role(level=ADMIN_LEVEL, grants=["user.create"]))

    with refused_with("roles.policy.choose_roles_requires"):
        ensure_can_choose_roles(no_assign, [make_role(level=10)])


def test_choosing_roles_still_checks_their_rank(admin) -> None:
    ensure_can_choose_roles(admin, [make_role(level=10)])

    with refused_with("roles.policy.assign_outranks"):
        ensure_can_choose_roles(admin, [make_role(level=100)])


# -- Managing accounts and roles --------------------------------------------


def test_an_account_at_or_below_your_level_can_be_managed(admin) -> None:
    ensure_can_manage(admin, make_user(make_role(level=ADMIN_LEVEL)))
    ensure_can_manage(admin, make_user())


def test_an_account_above_your_level_cannot_be_managed(admin) -> None:
    with refused_with("roles.policy.account_outranks"):
        ensure_can_manage(admin, make_user(make_role(level=100)))


def test_your_own_account_is_always_yours() -> None:
    nobody = make_user()

    ensure_can_manage(nobody, nobody)


def test_a_role_is_edited_only_by_someone_who_outranks_it(admin) -> None:
    ensure_outranks(admin, make_role(level=ADMIN_LEVEL - 1))

    with refused_with("roles.policy.must_outrank"):
        ensure_outranks(admin, make_role(level=ADMIN_LEVEL))


def test_a_role_is_placed_strictly_below_your_level(admin) -> None:
    ensure_level_below(admin, ADMIN_LEVEL - 1)

    with refused_with("roles.policy.level_below_own"):
        ensure_level_below(admin, ADMIN_LEVEL)


def test_an_account_without_roles_ranks_lowest() -> None:
    assert make_user().highest_level == 0
