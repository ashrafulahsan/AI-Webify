"""What `own` and `assigned` mean for a support ticket.

Registered in `app/shared/access/registry.py`, so every query on tickets made
after a `ticket.*` check is narrowed to what the grant reaches. The same split
`policy.TicketScope` draws in Python, as SQL. bwin's `assigned` also took in
the tickets of customers assigned to an agent; webify assigns no customers,
so it is the tickets handed to the caller (plus their own, as always).
"""

import uuid

from sqlalchemy import ColumnElement

from app.modules.support.models.support_ticket import SupportTicket


class SupportTicketScope:
    def own(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        """Tickets raised by them, or for them."""
        return SupportTicket.requester_id == user_id

    def assigned(self, user_id: uuid.UUID) -> ColumnElement[bool]:
        """Tickets they were handed."""
        return SupportTicket.assigned_to == user_id


TICKET_SCOPE = SupportTicketScope()
