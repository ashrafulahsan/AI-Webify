"""Authorization for the newsletter.

Only the list's administration is guarded. Signing up, confirming and
unsubscribing are for visitors without an account, so the `/newsletter`
routes are marked `public()`: the signup is rate limited, and the other two
act only for whoever holds a link's token.

A subscriber list is personal data, so the grants are narrower than a
content module's, as in bwin: the roles that run the newsletter get it, and
support can look an address up. Subscriptions are not in the access
registry, so grants are at `all`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class SubscriptionPermission(StrEnum):
    """Permission codes for the list, seeded by migration."""

    VIEW = "subscription.view"
    CREATE = "subscription.create"
    UPDATE = "subscription.update"
    DELETE = "subscription.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read the list and its counts."""
    return Depends(require_permission(SubscriptionPermission.VIEW))


def can_create() -> Depends:  # type: ignore[valid-type]
    """Add an address, already confirmed."""
    return Depends(require_permission(SubscriptionPermission.CREATE))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Correct an address, and confirm, unsubscribe or retire one by hand."""
    return Depends(require_permission(SubscriptionPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete and restore subscriptions."""
    return Depends(require_permission(SubscriptionPermission.DELETE))
