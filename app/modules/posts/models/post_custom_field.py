"""Post custom field: one extra, typed value attached to one post.

The same columns as a category's custom fields, as `app.shared.custom_fields`
asks of every record type that carries them: a definition and its value,
belonging to the one post.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID  # noqa: N811
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.shared.custom_fields.constants import (
    CUSTOM_FIELD_KEY_MAX_LENGTH,
    CUSTOM_FIELD_NAME_MAX_LENGTH,
    CUSTOM_FIELD_TYPE_MAX_LENGTH,
    FieldType,
)

if TYPE_CHECKING:
    from app.modules.posts.models.post import Post


class PostCustomField(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A field defined on one post, together with that post's value.

    Not soft deleted: a field has no life apart from its post. It is removed
    when an editor drops it from the set.
    """

    post_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        # Posts are soft deleted, so this fires only on a purge.
        ForeignKey("posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field_name: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_NAME_MAX_LENGTH),
        nullable=False,
        doc="The label on the admin form, as the editor wrote it.",
    )
    field_key: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_KEY_MAX_LENGTH),
        nullable=False,
        doc="Stable snake_case name the website reads the value by.",
    )
    field_type: Mapped[str] = mapped_column(
        String(CUSTOM_FIELD_TYPE_MAX_LENGTH),
        default=FieldType.TEXT.value,
        server_default=FieldType.TEXT.value,
        nullable=False,
    )
    field_requiredness: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    options: Mapped[list[str] | None] = mapped_column(
        JSONB,
        default=None,
        doc="The choices of a radio, select or checkbox field; null otherwise.",
    )
    value: Mapped[str | None] = mapped_column(
        Text,
        default=None,
        doc="Normalized to the field's type; a checkbox holds a JSON array of "
        "the ticked options. Null when left blank.",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    post: Mapped["Post"] = relationship(
        back_populates="custom_fields",
        foreign_keys=lambda: [PostCustomField.post_id],
    )

    __table_args__ = (
        # One key per post. Deferred, because saving replaces the whole set
        # in one flush: swapping two keys is briefly a duplicate.
        UniqueConstraint(
            "post_id",
            "field_key",
            name="uq_post_custom_fields_post_key",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    def __repr__(self) -> str:
        return f"<PostCustomField {self.field_key}>"
