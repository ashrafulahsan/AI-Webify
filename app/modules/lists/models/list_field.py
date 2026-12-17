"""List field model: one input in a list's form."""

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.categories.models.category import Category
from app.modules.lists.constants import LIST_STATUS_MAX_LENGTH, ListStatus
from app.shared.custom_fields.constants import (
    CUSTOM_FIELD_KEY_MAX_LENGTH,
    CUSTOM_FIELD_NAME_MAX_LENGTH,
    CUSTOM_FIELD_TYPE_MAX_LENGTH,
    FieldType,
)


class ListField(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """One question every item of a list answers: a custom field of the list.

    Defined per list rather than per item, which is what makes the answers
    comparable: every item of "Team" answers the same set, so a page can put
    them side by side. The columns are those of a record's custom field
    (`app.shared.custom_fields`) less the value, which each item keeps in
    `list_item_values`.
    """

    list_category_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # `RESTRICT`: retiring a list must not silently take its form, and
        # with it the meaning of every stored answer. The category service
        # refuses first and says what is in the way.
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    field_name: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_NAME_MAX_LENGTH),
        nullable=False,
        doc="Default-language label; other languages are in `translations`.",
    )
    field_key: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_KEY_MAX_LENGTH),
        nullable=False,
        doc="Stable snake_case name the website reads an answer by.",
    )
    field_type: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_TYPE_MAX_LENGTH),
        default=FieldType.TEXT.value,
        server_default=FieldType.TEXT.value,
        nullable=False,
        doc="How an answer is checked and how the form renders the input.",
    )
    field_requiredness: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        doc="Whether an item may be saved without answering this.",
    )
    options: Mapped[list[str] | None] = mapped_column(
        JSONB,
        default=None,
        doc="The choices of a radio, select or checkbox field; null otherwise.",
    )
    status: Mapped[str] = mapped_column(
        String(LIST_STATUS_MAX_LENGTH),
        default=ListStatus.ACTIVE.value,
        server_default=ListStatus.ACTIVE.value,
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        doc="Ascending position on the form, from 0.",
    )

    # -- Audit ----------------------------------------------------------
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        default=None,
    )

    list_category: Mapped[Category] = relationship(
        lazy="selectin", foreign_keys=lambda: [ListField.list_category_id]
    )

    __table_args__ = (
        # A list's form in order: every item form and every answer check.
        Index(
            "ix_list_fields_list_category_id_sort_order",
            "list_category_id",
            "sort_order",
        ),
        # One key per list among its live fields: the key is what an answer
        # is read by, so two "phone" fields would make every page ambiguous.
        # A deleted field lets go of its key; restoring it checks again.
        Index(
            "uq_list_fields_category_key",
            "list_category_id",
            "field_key",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    @property
    def is_active(self) -> bool:
        return self.status == ListStatus.ACTIVE

    @property
    def is_choice(self) -> bool:
        return self.field_type in {
            FieldType.RADIO.value,
            FieldType.SELECT.value,
            FieldType.CHECKBOX.value,
        }

    def __repr__(self) -> str:
        return f"<ListField {self.field_key}>"
