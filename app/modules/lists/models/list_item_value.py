"""List item value: one item's answer to one field of its list.

A table rather than a JSON column on the item, as in bwin's master CRUD. The
answers are read, filtered and checked per field, and a JSON blob would let
an answer name a field of another list, or the same field twice, with
nothing to stop it.

The value is text whatever the field's type, normalized on the way in by the
shared custom-field rules, so what is stored always parses as the type the
field declares; a checkbox's ticks are a JSON array.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.lists.models.list_field import ListField

if TYPE_CHECKING:
    from app.modules.lists.models.list_item import ListItem


class ListItemValue(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """What one item answered for one field.

    Not soft deleted: an answer has no life of its own. It is replaced in
    place when the item is edited and goes when the item is purged.
    """

    list_item_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # Items are soft deleted, so this fires only on a purge.
        ForeignKey("list_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    list_field_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`: a field items have answered cannot be dropped from under
        # them. The field service refuses first and says how many answers
        # are in the way.
        ForeignKey("list_fields.id", ondelete="RESTRICT"),
        nullable=False,
        # "Which items answered this field": what that refusal counts.
        index=True,
    )
    value: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc=(
            "Normalized to the field's type. A blank answer is no row at all, "
            "so a row always holds a value."
        ),
    )

    item: Mapped["ListItem"] = relationship(
        back_populates="values", foreign_keys=lambda: [ListItemValue.list_item_id]
    )
    field: Mapped[ListField] = relationship(
        lazy="selectin", foreign_keys=lambda: [ListItemValue.list_field_id]
    )

    __table_args__ = (
        # One answer per field per item; also the index "this item's answers".
        UniqueConstraint(
            "list_item_id", "list_field_id", name="uq_list_item_values_item_field"
        ),
    )

    @property
    def field_type(self) -> str:
        """The answer's type, from its field: what the custom-field readers
        (`stored_value`, `typed_value`) go by."""
        return self.field.field_type

    def __repr__(self) -> str:
        return f"<ListItemValue field={self.list_field_id}>"
