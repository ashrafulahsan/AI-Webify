"""Authorization for the settings module.

`setting.*` guards the settings screen. bwin had `view` and `update` only;
here adding and removing a setting have codes of their own, as for every
other resource, so a role can change values without inventing keys the
website does not read. Settings are not in the access registry, so grants
of these codes are at `all`.

What the website reads is under `/public/settings`, marked `public()`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class SettingPermission(StrEnum):
    """Permission codes for settings, seeded by migration."""

    VIEW = "setting.view"
    CREATE = "setting.create"
    UPDATE = "setting.update"
    DELETE = "setting.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read every setting; a secret's value comes back masked."""
    return Depends(require_permission(SettingPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    """Add a setting of one's own."""
    return Depends(require_permission(SettingPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Change values, visibility and order."""
    return Depends(require_permission(SettingPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete a setting that did not ship with the platform."""
    return Depends(require_permission(SettingPermission.DELETE))
