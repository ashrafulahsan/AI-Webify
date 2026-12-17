"""create settings table

The settings module, ported from bwin's: `settings` holds the values an
administrator changes without a deployment - the website's name, logo,
contact details, header and footer. Seeded by the next revision.

- Every value is text in `value`, read back by `value_type`; an `image`
  setting holds a media library file in `media_file_id` instead
  (`SET NULL`: a file in use cannot be trashed, so only an unused one's
  purge reaches it).
- `label`, `description` and a translatable value hold the default
  language; other languages live in `translations`, under
  `labels.setting.<key>.*`.
- `sort_order` orders a group's settings; `is_secret` masks a value,
  `is_system` keeps a shipped setting from being deleted, `is_public` lets
  the website read it.

Revision ID: 5e6f7a8b9c0d
Revises: 4d5e6f7a8b9c
Create Date: 2026-12-17 15:11:52.138178

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5e6f7a8b9c0d"
down_revision: str | None = "4d5e6f7a8b9c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("value_type", sa.String(length=20), nullable=False),
        sa.Column("media_file_id", sa.UUID(), nullable=True),
        sa.Column("group", sa.String(length=50), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("label", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_secret", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_public", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "is_translatable", sa.Boolean(), server_default="false", nullable=False
        ),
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
            ["media_file_id"],
            ["media_files.id"],
            name=op.f("fk_settings_media_file_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settings")),
    )
    op.create_index(op.f("ix_settings_group"), "settings", ["group"], unique=False)
    op.create_index(
        "ix_settings_group_sort_order",
        "settings",
        ["group", "sort_order"],
        unique=False,
    )
    op.create_index(op.f("ix_settings_key"), "settings", ["key"], unique=True)
    op.create_index(
        op.f("ix_settings_media_file_id"), "settings", ["media_file_id"], unique=False
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_index(op.f("ix_settings_media_file_id"), table_name="settings")
    op.drop_index(op.f("ix_settings_key"), table_name="settings")
    op.drop_index("ix_settings_group_sort_order", table_name="settings")
    op.drop_index(op.f("ix_settings_group"), table_name="settings")
    op.drop_table("settings")
