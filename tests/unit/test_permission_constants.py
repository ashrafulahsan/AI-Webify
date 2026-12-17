"""The permission catalogue: codes, scopes and the default grant matrix."""

import pytest

from app.core.constants import Language
from app.modules.permissions.constants import (
    ALL_PERMISSIONS,
    DATA_SCOPE_RANK,
    DEFAULT_GRANT_SCOPES,
    DEFAULT_ROLE_PERMISSIONS,
    OWN_ONLY_PERMISSIONS,
    PERMISSION_CODE_PATTERN,
    PERMISSION_SCOPES,
    SYSTEM_PERMISSIONS,
    DataScope,
    PermissionAction,
    PermissionResource,
    all_permission_codes,
    build_code,
    build_label,
    split_code,
    widest_scope,
)
from app.modules.roles.constants import SYSTEM_ROLES

# -- Codes ----------------------------------------------------------------


def test_a_code_is_resource_dot_action() -> None:
    assert build_code("user", "view") == "user.view"
    assert split_code("activity_log.view") == ("activity_log", "view")


def test_every_system_code_is_well_formed_and_unique() -> None:
    codes = all_permission_codes()

    assert len(codes) == len(set(codes))
    for code in codes:
        assert PERMISSION_CODE_PATTERN.match(code), code


def test_system_permissions_use_only_declared_resources_and_actions() -> None:
    for resource, actions in SYSTEM_PERMISSIONS.items():
        assert resource in set(PermissionResource)
        assert set(actions) <= set(PermissionAction), resource


def test_the_activity_log_cannot_be_edited() -> None:
    """No code exists that could alter or remove an audit entry."""
    actions = set(SYSTEM_PERMISSIONS[PermissionResource.ACTIVITY_LOG])

    assert actions & {"create", "update", "delete"} == set()


# -- Scopes ---------------------------------------------------------------


def test_scopes_are_ranked_narrowest_first() -> None:
    ranked = sorted(DataScope, key=DATA_SCOPE_RANK.__getitem__)

    assert ranked == [DataScope.OWN, DataScope.ASSIGNED, DataScope.ALL]


@pytest.mark.parametrize(
    ("scopes", "widest"),
    [
        (["own", "all"], DataScope.ALL),
        ([DataScope.ASSIGNED, DataScope.OWN], DataScope.ASSIGNED),
        ([], None),
    ],
)
def test_the_widest_scope_wins(scopes: list, widest: DataScope | None) -> None:
    assert widest_scope(scopes) is widest


def test_own_only_permissions_are_granted_only_at_own() -> None:
    for code in OWN_ONLY_PERMISSIONS:
        assert PERMISSION_SCOPES[code] == (DataScope.OWN,)


# -- Default grants -------------------------------------------------------


def test_defaults_name_only_system_roles_and_real_codes() -> None:
    slugs = {role["slug"] for role in SYSTEM_ROLES}
    codes = set(all_permission_codes())

    for slug, granted in DEFAULT_ROLE_PERMISSIONS.items():
        assert slug in slugs
        if granted != ALL_PERMISSIONS:
            assert set(granted) <= codes, slug


def test_only_super_admin_holds_everything() -> None:
    holders = [
        slug
        for slug, granted in DEFAULT_ROLE_PERMISSIONS.items()
        if granted == ALL_PERMISSIONS
    ]

    assert holders == ["super-admin"]


def test_a_customer_holds_no_staff_permission() -> None:
    """A customer reaches their own records only: every grant is either
    self-service or narrowed to `own`, like their support tickets."""
    scopes = DEFAULT_GRANT_SCOPES["customer"]

    for code in DEFAULT_ROLE_PERMISSIONS["customer"]:
        assert code in OWN_ONLY_PERMISSIONS or scopes.get(code) is DataScope.OWN, code


def test_a_customer_raises_and_answers_only_their_own_tickets() -> None:
    granted = set(DEFAULT_ROLE_PERMISSIONS["customer"])

    assert {"ticket.view", "ticket.create", "ticket.reply"} <= granted
    assert not granted & {"ticket.view_all", "ticket.assign", "ticket.status"}
    assert not granted & {"ticket.internal_note", "ticket.delete"}


def test_the_whole_ticket_queue_is_granted_at_all_only() -> None:
    """Narrowed, `ticket.view_all` and `ticket.assign` would still filter the
    rows and hide tickets the desk expects to see."""
    assert PERMISSION_SCOPES["ticket.view_all"] == (DataScope.ALL,)
    assert PERMISSION_SCOPES["ticket.assign"] == (DataScope.ALL,)


def test_support_runs_the_desk_but_deletes_no_ticket() -> None:
    granted = set(DEFAULT_ROLE_PERMISSIONS["support"])
    tickets = {f"ticket.{action}" for action in SYSTEM_PERMISSIONS["ticket"]}

    assert tickets - granted == {"ticket.delete"}
    assert tickets <= set(DEFAULT_ROLE_PERMISSIONS["admin"])


def test_narrower_default_scopes_name_granted_codes() -> None:
    for slug, scopes in DEFAULT_GRANT_SCOPES.items():
        assert set(scopes) <= set(DEFAULT_ROLE_PERMISSIONS[slug]), slug


def test_lower_roles_get_no_more_than_higher_ones() -> None:
    """Defaults respect the rank order: a role's grants fit inside admin's."""
    admin = set(DEFAULT_ROLE_PERMISSIONS["admin"])

    for slug in ("support", "content-editor", "customer"):
        assert set(DEFAULT_ROLE_PERMISSIONS[slug]) <= admin, slug


# -- Labels ---------------------------------------------------------------


def test_a_permission_name_is_built_per_language() -> None:
    assert build_label("user", "view", Language.EN) == "View users"
    assert build_label("user", "view", Language.BN) != "View users"


def test_an_unlabelled_permission_still_reads() -> None:
    assert build_label("widget_part", "re_index", Language.EN) == "re index widget part"
