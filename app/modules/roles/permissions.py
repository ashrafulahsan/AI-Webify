"""Permission codes governing the roles module.

Codes follow the platform format `resource.action`, matching the seeded
permissions in `app.modules.permissions.constants`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class RolePermission(StrEnum):
    VIEW = "role.view"
    CREATE = "role.create"
    UPDATE = "role.update"
    DELETE = "role.delete"
    ASSIGN = "role.assign"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(RolePermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(RolePermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(RolePermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(RolePermission.DELETE))


# `role.assign` itself is guarded from the permissions module - see
# `app.modules.permissions.permissions.can_assign` - since that is where the
# role-permission mapping endpoints live (PUT/POST /roles/{id}/permissions).
