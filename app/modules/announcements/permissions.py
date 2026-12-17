"""Authorization for the announcements module.

`announcement.*` guards managing announcements. What the website shows is
read through `/public/announcements`, marked `public()`: visitors have no
account and customers no `announcement.*` grant. Announcements are not in
the access registry, so grants are at `all`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class AnnouncementPermission(StrEnum):
    """Permission codes for announcements, seeded by migration."""

    VIEW = "announcement.view"
    CREATE = "announcement.create"
    UPDATE = "announcement.update"
    DELETE = "announcement.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read every announcement, active or not."""
    return Depends(require_permission(AnnouncementPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(AnnouncementPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Edit an announcement, change its image, or switch it on and off."""
    return Depends(require_permission(AnnouncementPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete and restore announcements."""
    return Depends(require_permission(AnnouncementPermission.DELETE))
