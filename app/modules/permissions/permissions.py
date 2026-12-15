"""Permission codes governing the permissions module itself."""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class PermissionPermission(StrEnum):
    VIEW = "permission.view"
    CREATE = "permission.create"
    UPDATE = "permission.update"
    DELETE = "permission.delete"
    ASSIGN = "permission.assign"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(PermissionPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(PermissionPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(PermissionPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(PermissionPermission.DELETE))


def can_view_role_mapping() -> Depends:  # type: ignore[valid-type]
    """Gate for reading which permissions a role holds.

    Accepts either `permission.view` or `role.view` - inspecting a role's
    grants is legitimately either resource's business, and both are held
    together by every built-in role that has either.
    """
    return Depends(
        require_permission(PermissionPermission.VIEW, "role.view", require_all=False)
    )


def can_assign() -> Depends:  # type: ignore[valid-type]
    """Gate for changing which permissions a role holds.

    Accepts either `permission.assign` or `role.assign` - the same action
    described from the two resources it touches.
    """
    return Depends(
        require_permission(
            PermissionPermission.ASSIGN, "role.assign", require_all=False
        )
    )
