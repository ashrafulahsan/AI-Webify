"""Permission codes governing the categories module.

One set of codes covers both category types and categories: a taxonomy and
the tree inside it are managed by the same people.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class CategoryPermission(StrEnum):
    VIEW = "category.view"
    CREATE = "category.create"
    UPDATE = "category.update"
    DELETE = "category.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(CategoryPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(CategoryPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(CategoryPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(CategoryPermission.DELETE))
