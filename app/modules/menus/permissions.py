"""Permission codes governing menus.

The navigations themselves are categories of the Menu Category taxonomy,
created and named through `/categories` with `category.*`. These codes
cover the items inside them. Giving an item a picture from the media library
also needs `media.view` at a scope that reaches it, and uploading one needs
`media.create`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class MenuPermission(StrEnum):
    VIEW = "menu.view"
    CREATE = "menu.create"
    UPDATE = "menu.update"
    DELETE = "menu.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MenuPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MenuPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MenuPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MenuPermission.DELETE))
