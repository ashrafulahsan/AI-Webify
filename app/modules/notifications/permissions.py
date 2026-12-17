"""Authorization for the notifications module.

`notification.*` guards writing, sending and measuring announcements. An
account's own notifications are reached through `/my-notifications`, marked
`own_account()`: any signed-in account may use it, and every lookup goes
through the caller's own recipient row, a rule a permission cannot express.

bwin's `notification.send` predates its module and no route uses it, so it
is not carried over. Notifications are not in the access registry, so grants
are at `all`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class NotificationPermission(StrEnum):
    """Permission codes for notifications, seeded by migration."""

    VIEW = "notification.view"
    CREATE = "notification.create"
    UPDATE = "notification.update"
    DELETE = "notification.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read every notification with its recipients and figures."""
    return Depends(require_permission(NotificationPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    """Write and send a notification."""
    return Depends(require_permission(NotificationPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Edit a notification before it is published; withdraw it after."""
    return Depends(require_permission(NotificationPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Withdraw and restore notifications."""
    return Depends(require_permission(NotificationPermission.DELETE))
