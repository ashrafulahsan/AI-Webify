"""Permission codes governing lists.

Two resources rather than one, as in bwin's master CRUD, because the module
holds two jobs that belong to different people. `list_field.*` designs a
list's form: it changes what every item of the list means, and a careless
edit can strand answers already stored. `list.*` fills the form in, which is
ordinary content work. Separate codes let an administrator hand out item
editing without handing out the form.

The lists themselves are categories of the List Category taxonomy, created
and named through `/categories` with `category.*`. Giving an item a picture
from the media library also needs `media.view` at a scope that reaches it,
and uploading one needs `media.create`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class ListPermission(StrEnum):
    """Codes for a list's items."""

    VIEW = "list.view"
    CREATE = "list.create"
    UPDATE = "list.update"
    DELETE = "list.delete"


class ListFieldPermission(StrEnum):
    """Codes for a list's field definitions."""

    VIEW = "list_field.view"
    CREATE = "list_field.create"
    UPDATE = "list_field.update"
    DELETE = "list_field.delete"


# -- Items ----------------------------------------------------------------


def can_view() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete an item, or restore one."""
    return Depends(require_permission(ListPermission.DELETE))


# -- Field definitions ------------------------------------------------------


def can_view_fields() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListFieldPermission.VIEW))


def can_create_fields() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListFieldPermission.CREATE))


def can_update_fields() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(ListFieldPermission.UPDATE))


def can_delete_fields() -> Depends:  # type: ignore[valid-type]
    """Delete a field definition, or restore one."""
    return Depends(require_permission(ListFieldPermission.DELETE))
