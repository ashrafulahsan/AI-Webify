"""RoleService's rules, with its repository and collaborators faked.

This is the pattern for unit-testing a service: build it on a mock session,
swap `repository`, `activity` and the other collaborators it constructs for
`AsyncMock`s, and assert on the decisions - what it refused, what it wrote,
that it committed. What the SQL does is the integration tests' business.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import ConflictException, ForbiddenException
from app.modules.activity_logs.models.activity_log import ActivityAction
from app.modules.roles.schemas.role import RoleCreate
from app.modules.roles.services.role import RoleService
from tests.unit.factories import make_role, make_user
from tests.unit.helpers import raises_message


@pytest.fixture
def service() -> RoleService:
    service = RoleService(AsyncMock())
    service.repository = AsyncMock()
    service.activity = AsyncMock()
    service.labels = MagicMock(write=AsyncMock())
    return service


@pytest.fixture
def admin():
    return make_user(make_role("admin", level=90, is_system=True))


# -- Create -----------------------------------------------------------------


async def test_a_role_is_created_logged_and_committed(service, admin) -> None:
    service.repository.get_by_name.return_value = None
    service.repository.slug_exists.return_value = False
    service.repository.create.side_effect = lambda **fields: make_role(**_role(fields))

    role = await service.create(RoleCreate(name="Site Manager", level=40), actor=admin)

    assert role.slug == "site-manager"
    service.labels.write.assert_awaited_once()
    action = service.activity.record.await_args.args[0]
    assert action is ActivityAction.CREATE
    service.session.commit.assert_awaited_once()
    service.labels.publish.assert_called_once()


async def test_a_role_cannot_be_created_at_your_own_level(service, admin) -> None:
    with raises_message(ForbiddenException, "roles.policy.level_below_own"):
        await service.create(RoleCreate(name="Peer", level=90), actor=admin)

    service.repository.create.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_name_in_use_is_refused(service, admin) -> None:
    service.repository.get_by_name.return_value = SimpleNamespace(
        id="other", deleted_at=None
    )

    with raises_message(ConflictException, "roles.name_taken"):
        await service.create(RoleCreate(name="Editor", level=10), actor=admin)


async def test_a_deleted_roles_name_says_it_is_deleted(service, admin) -> None:
    service.repository.get_by_name.return_value = SimpleNamespace(
        id="other", deleted_at="yesterday"
    )

    with raises_message(ConflictException, "roles.deleted_name_taken"):
        await service.create(RoleCreate(name="Editor", level=10), actor=admin)


# -- Delete -----------------------------------------------------------------


async def test_a_system_role_is_never_deleted(service, admin) -> None:
    service.repository.get_or_raise.return_value = make_role(
        "customer", level=10, is_system=True
    )

    with raises_message(ForbiddenException, "roles.system_undeletable"):
        await service.delete("role-id", actor=admin)

    service.repository.soft_delete.assert_not_awaited()
    service.session.commit.assert_not_awaited()


async def test_a_role_you_do_not_outrank_stays(service, admin) -> None:
    service.repository.get_or_raise.return_value = make_role("peer", level=90)

    with raises_message(ForbiddenException, "roles.policy.must_outrank"):
        await service.delete("role-id", actor=admin)

    service.repository.soft_delete.assert_not_awaited()


async def test_a_custom_role_is_deleted_logged_and_committed(service, admin) -> None:
    role = make_role("reviewer", level=20)
    service.repository.get_or_raise.return_value = role

    await service.delete(role.id, actor=admin)

    service.repository.soft_delete.assert_awaited_once_with(role)
    record = service.activity.record.await_args
    assert record.args[0] is ActivityAction.DELETE
    # The role is named by its label, so each reader sees it in their language.
    assert record.kwargs["description"].params["role"].fallback == "Reviewer"
    service.session.commit.assert_awaited_once()


def _role(fields: dict) -> dict:
    """`repository.create(**fields)` arguments, as `make_role` takes them."""
    return {
        "slug": fields["slug"],
        "level": fields["level"],
        "name": fields["name"],
        "is_system": fields["is_system"],
    }
