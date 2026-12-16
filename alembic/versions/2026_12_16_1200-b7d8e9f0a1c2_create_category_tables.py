"""create category tables

`category_types` names a taxonomy; `categories` is the tree inside one, each
row pointing at its parent, with an optional image URL; and
`category_custom_fields` holds each category's own typed extra fields. Names
and descriptions in other languages live in `translations`, under
`labels.category.*` and `labels.category_type.*`.

Revision ID: b7d8e9f0a1c2
Revises: a6c7d8e9f0b1
Create Date: 2026-12-16 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b7d8e9f0a1c2"
down_revision: str | None = "a6c7d8e9f0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `category_types`, `categories`, `category_custom_fields`."""
    op.create_table(
        "category_types",
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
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
            name=op.f("fk_category_types_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_category_types_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_category_types")),
        sa.UniqueConstraint("name", name=op.f("uq_category_types_name")),
    )
    op.create_index(
        op.f("ix_category_types_deleted_at"),
        "category_types",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_category_types_slug"), "category_types", ["slug"], unique=True
    )
    op.create_index(
        op.f("ix_category_types_status"), "category_types", ["status"], unique=False
    )
    op.create_table(
        "categories",
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("image", sa.String(length=500), nullable=True),
        sa.Column("category_type_id", sa.UUID(), nullable=False),
        sa.Column("parent_category_id", sa.UUID(), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column(
            "is_featured", sa.Boolean(), server_default=sa.text("false"), nullable=False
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
            ["category_type_id"],
            ["category_types.id"],
            name=op.f("fk_categories_category_type_id_category_types"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_categories_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_category_id"],
            ["categories.id"],
            name=op.f("fk_categories_parent_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_categories_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
    )
    op.create_index(
        op.f("ix_categories_category_type_id"),
        "categories",
        ["category_type_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_categories_deleted_at"), "categories", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_categories_is_featured"), "categories", ["is_featured"], unique=False
    )
    op.create_index(
        "ix_categories_parent_category_id",
        "categories",
        ["parent_category_id"],
        unique=False,
    )
    op.create_index(op.f("ix_categories_slug"), "categories", ["slug"], unique=True)
    op.create_index(
        op.f("ix_categories_status"), "categories", ["status"], unique=False
    )
    op.create_table(
        "category_custom_fields",
        sa.Column("category_id", sa.UUID(), nullable=False),
        sa.Column("field_name", sa.String(length=150), nullable=False),
        sa.Column("field_key", sa.String(length=150), nullable=False),
        sa.Column(
            "field_type", sa.String(length=20), server_default="text", nullable=False
        ),
        sa.Column(
            "field_requiredness", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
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
            ["category_id"],
            ["categories.id"],
            name=op.f("fk_category_custom_fields_category_id_categories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_category_custom_fields")),
        sa.UniqueConstraint(
            "category_id",
            "field_key",
            deferrable=True,
            initially="DEFERRED",
            name="uq_category_custom_fields_category_key",
        ),
    )
    op.create_index(
        op.f("ix_category_custom_fields_category_id"),
        "category_custom_fields",
        ["category_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the three tables, children first."""
    op.drop_index(
        op.f("ix_category_custom_fields_category_id"),
        table_name="category_custom_fields",
    )
    op.drop_table("category_custom_fields")
    op.drop_index(op.f("ix_categories_status"), table_name="categories")
    op.drop_index(op.f("ix_categories_slug"), table_name="categories")
    op.drop_index("ix_categories_parent_category_id", table_name="categories")
    op.drop_index(op.f("ix_categories_is_featured"), table_name="categories")
    op.drop_index(op.f("ix_categories_deleted_at"), table_name="categories")
    op.drop_index(op.f("ix_categories_category_type_id"), table_name="categories")
    op.drop_table("categories")
    op.drop_index(op.f("ix_category_types_status"), table_name="category_types")
    op.drop_index(op.f("ix_category_types_slug"), table_name="category_types")
    op.drop_index(op.f("ix_category_types_deleted_at"), table_name="category_types")
    op.drop_table("category_types")
