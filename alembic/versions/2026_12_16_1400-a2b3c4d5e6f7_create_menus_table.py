"""create menus table

`menus` holds the items of the website's navigations. Which navigation an
item belongs to is `menu_category_id`, a category of the Menu Category type
(seeded by the next revision); `parent_id` nests items under one another.
Its title and description are in the default language; other languages live
in `translations`, under `labels.menu.*`. Its picture is a library file.

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-16 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a2b3c4d5e6f7"
down_revision: str | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `menus` with its tree and ordering indexes."""
    op.create_table(
        "menus",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("icon", sa.String(length=100), nullable=True),
        sa.Column("image_media_id", sa.UUID(), nullable=True),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("menu_category_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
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
            name=op.f("fk_menus_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["image_media_id"],
            ["media_files.id"],
            name=op.f("fk_menus_image_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["menu_category_id"],
            ["categories.id"],
            name=op.f("fk_menus_menu_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["menus.id"],
            name=op.f("fk_menus_parent_id_menus"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_menus_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_menus")),
    )
    op.create_index(op.f("ix_menus_deleted_at"), "menus", ["deleted_at"], unique=False)
    op.create_index(
        op.f("ix_menus_image_media_id"), "menus", ["image_media_id"], unique=False
    )
    op.create_index(
        "ix_menus_menu_category_id_sort_order",
        "menus",
        ["menu_category_id", "sort_order"],
        unique=False,
    )
    op.create_index(
        "ix_menus_parent_id_sort_order",
        "menus",
        ["parent_id", "sort_order"],
        unique=False,
    )


def downgrade() -> None:
    """Drop `menus`."""
    op.drop_index("ix_menus_parent_id_sort_order", table_name="menus")
    op.drop_index("ix_menus_menu_category_id_sort_order", table_name="menus")
    op.drop_index(op.f("ix_menus_image_media_id"), table_name="menus")
    op.drop_index(op.f("ix_menus_deleted_at"), table_name="menus")
    op.drop_table("menus")
