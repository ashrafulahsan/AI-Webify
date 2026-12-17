"""Authorization for the inquiries module.

Only the inbox is guarded. Submitting a form is open to anyone - a visitor
without an account is who it is for - so `POST /contact-form` is marked
`public()` and carries a rate limit instead of a permission.

There is no `create`: only the public form creates an inquiry. bwin's
`inquiry.export` was never used by a route, so it is not carried over.
Inquiries are not in the access registry, so grants are at `all`.
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class InquiryPermission(StrEnum):
    """Permission codes for the inbox, seeded by migration."""

    VIEW = "inquiry.view"
    UPDATE = "inquiry.update"
    DELETE = "inquiry.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read inquiries and their counts; opening one marks it read."""
    return Depends(require_permission(InquiryPermission.VIEW))


def can_update() -> Depends:  # type: ignore[valid-type]
    """Move an inquiry along, correct it, or mark it unread."""
    return Depends(require_permission(InquiryPermission.UPDATE))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete and restore inquiries."""
    return Depends(require_permission(InquiryPermission.DELETE))
