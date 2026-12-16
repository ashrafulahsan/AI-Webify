"""Permission codes governing the media library.

`media.*` grants carry a data scope: at `own` they reach only the files the
holder uploaded - see `scopes.py`. The default content editor may delete
only their own uploads that way.

Choosing a file for another record - a category's image, a gallery's items -
needs `media.view` as well as that record's own permission, at a scope that
reaches the file: see `MediaPicker`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class MediaPermission(StrEnum):
    VIEW = "media.view"
    CREATE = "media.create"
    UPDATE = "media.update"
    DELETE = "media.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MediaPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    """Upload files to the library, here or from another record's form."""
    return Depends(require_permission(MediaPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(MediaPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Move files to the trash, restore them, and delete them for good."""
    return Depends(require_permission(MediaPermission.DELETE))
