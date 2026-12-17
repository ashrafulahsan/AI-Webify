"""Authorization for the support desk.

Two layers, as in bwin. A **permission** says what a role may do at all:
assign a ticket, write an internal note, export the queue. A **scope** says
which tickets that reaches: the caller's own, the ones assigned to them, or
every one. The routes check the permission; the data scope narrows every
query on tickets (`scopes.TICKET_SCOPE`); and the service checks the ticket
in hand (`policy`), since holding `ticket.reply` must not let a customer
reply to somebody else's ticket.

`ticket.view_all` and `ticket.assign` open the whole queue, and are granted
at `all` only (`PERMISSION_SCOPES`).
"""

from enum import StrEnum

from fastapi import Depends

from app.modules.auth.dependencies import require_permission


class SupportPermission(StrEnum):
    """Every permission code of the desk, seeded by migration."""

    #: Read tickets within the grant's scope: own, assigned or all.
    VIEW = "ticket.view"
    #: Read every ticket, whoever raised or works it.
    VIEW_ALL = "ticket.view_all"
    CREATE = "ticket.create"
    REPLY = "ticket.reply"
    #: Hand tickets out, and raise one for somebody else.
    ASSIGN = "ticket.assign"
    STATUS = "ticket.status"
    PRIORITY = "ticket.priority"
    CATEGORY = "ticket.category"
    ESCALATE = "ticket.escalate"
    #: Read and write the notes staff keep from the requester.
    INTERNAL_NOTE = "ticket.internal_note"
    MERGE = "ticket.merge"
    EXPORT = "ticket.export"
    REPORT = "ticket.report"
    DELETE = "ticket.delete"


def can_view() -> Depends:  # type: ignore[valid-type]
    """Read tickets within the grant's scope."""
    return Depends(require_permission(SupportPermission.VIEW))


def can_view_all() -> Depends:  # type: ignore[valid-type]
    """Read every ticket, with its assignment and status history."""
    return Depends(require_permission(SupportPermission.VIEW_ALL))


def can_create() -> Depends:  # type: ignore[valid-type]
    """Raise a ticket."""
    return Depends(require_permission(SupportPermission.CREATE))


def can_reply() -> Depends:  # type: ignore[valid-type]
    """Write in a ticket's thread."""
    return Depends(require_permission(SupportPermission.REPLY))


def can_assign() -> Depends:  # type: ignore[valid-type]
    """Hand tickets out, and raise one on somebody's behalf."""
    return Depends(require_permission(SupportPermission.ASSIGN))


def can_change_status() -> Depends:  # type: ignore[valid-type]
    """Move a ticket through its lifecycle."""
    return Depends(require_permission(SupportPermission.STATUS))


def can_change_priority() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.PRIORITY))


def can_change_category() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.CATEGORY))


def can_escalate() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.ESCALATE))


def can_write_internal_note() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.INTERNAL_NOTE))


def can_merge() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.MERGE))


def can_export() -> Depends:  # type: ignore[valid-type]
    return Depends(require_permission(SupportPermission.EXPORT))


def can_report() -> Depends:  # type: ignore[valid-type]
    """Read the desk's statistics."""
    return Depends(require_permission(SupportPermission.REPORT))


def can_delete() -> Depends:  # type: ignore[valid-type]
    """Delete and restore tickets."""
    return Depends(require_permission(SupportPermission.DELETE))
