"""create list tables

The lists module, ported from bwin's master CRUD. A list is a category of the
List Category type (seeded by the next revision):

- `list_fields` defines each list's form - its custom fields, with a key, a
  type, choice options, whether an answer is required, a status and a
  position. A key is unique among a list's live fields.
- `list_items` holds each list's entries, in order, with a title, slug,
  link, picture (a library file) and video link. Titles and descriptions are
  in the default language; other languages live in `translations`, under
  `labels.list_item.*`.
- `list_item_values` holds one answer per item and field.

Revision ID: 1a2b3c4d5e6f
Revises: b3c4d5e6f7a8
Create Date: 2026-12-17 10:32:49.222498

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "1a2b3c4d5e6f"
down_revision: str | None = "b3c4d5e6f7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `list_fields`, `list_items` and `list_item_values`."""
    op.create_table(
        "list_fields",
        sa.Column("list_category_id", sa.UUID(), nullable=False),
        sa.Column("field_name", sa.String(length=150), nullable=False),
        sa.Column("field_key", sa.String(length=150), nullable=False),
        sa.Column(
            "field_type", sa.String(length=20), server_default="text", nullable=False
        ),
        sa.Column(
            "field_requiredness", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_list_fields_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["list_category_id"],
            ["categories.id"],
            name=op.f("fk_list_fields_list_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_list_fields_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_list_fields")),
    )
    op.create_index(
        op.f("ix_list_fields_deleted_at"), "list_fields", ["deleted_at"], unique=False
    )
    op.create_index(
        "ix_list_fields_list_category_id_sort_order",
        "list_fields",
        ["list_category_id", "sort_order"],
        unique=False,
    )
    op.create_index(
        "uq_list_fields_category_key",
        "list_fields",
        ["list_category_id", "field_key"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "list_items",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column("image_media_id", sa.UUID(), nullable=True),
        sa.Column("video_link", sa.String(length=500), nullable=True),
        sa.Column("list_category_id", sa.UUID(), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_list_items_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["image_media_id"],
            ["media_files.id"],
            name=op.f("fk_list_items_image_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["list_category_id"],
            ["categories.id"],
            name=op.f("fk_list_items_list_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_list_items_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_list_items")),
    )
    op.create_index(
        op.f("ix_list_items_deleted_at"), "list_items", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_list_items_image_media_id"),
        "list_items",
        ["image_media_id"],
        unique=False,
    )
    op.create_index(
        "ix_list_items_list_category_id_sort_order",
        "list_items",
        ["list_category_id", "sort_order"],
        unique=False,
    )
    op.create_index(op.f("ix_list_items_slug"), "list_items", ["slug"], unique=True)
    op.create_table(
        "list_item_values",
        sa.Column("list_item_id", sa.UUID(), nullable=False),
        sa.Column("list_field_id", sa.UUID(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["list_field_id"],
            ["list_fields.id"],
            name=op.f("fk_list_item_values_list_field_id_list_fields"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["list_item_id"],
            ["list_items.id"],
            name=op.f("fk_list_item_values_list_item_id_list_items"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_list_item_values")),
        sa.UniqueConstraint(
            "list_item_id", "list_field_id", name="uq_list_item_values_item_field"
        ),
    )
    op.create_index(
        op.f("ix_list_item_values_list_field_id"),
        "list_item_values",
        ["list_field_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the three tables, answers first."""
    op.drop_index(
        op.f("ix_list_item_values_list_field_id"), table_name="list_item_values"
    )
    op.drop_table("list_item_values")
    op.drop_index(op.f("ix_list_items_slug"), table_name="list_items")
    op.drop_index("ix_list_items_list_category_id_sort_order", table_name="list_items")
    op.drop_index(op.f("ix_list_items_image_media_id"), table_name="list_items")
    op.drop_index(op.f("ix_list_items_deleted_at"), table_name="list_items")
    op.drop_table("list_items")
    op.drop_index(
        "uq_list_fields_category_key",
        table_name="list_fields",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_list_fields_list_category_id_sort_order", table_name="list_fields"
    )
    op.drop_index(op.f("ix_list_fields_deleted_at"), table_name="list_fields")
    op.drop_table("list_fields")
