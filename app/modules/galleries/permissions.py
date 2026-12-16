"""Permission codes governing galleries.

Putting files in a gallery - on create, or through its items - also needs
`media.view`, at a scope that reaches each file added: choosing from the
library is reading it. See `app.modules.media.services.picker`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class GalleryPermission(StrEnum):
    VIEW = "gallery.view"
    CREATE = "gallery.create"
    UPDATE = "gallery.update"
    DELETE = "gallery.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(GalleryPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(GalleryPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(GalleryPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(GalleryPermission.DELETE))
