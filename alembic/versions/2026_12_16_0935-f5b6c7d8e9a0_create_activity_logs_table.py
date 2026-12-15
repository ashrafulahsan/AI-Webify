"""create activity logs table

Append-only audit trail. `description` keeps the entry in the default
language; `description_key` and `description_params` let it be shown again in
whichever language the reader asks for.

Revision ID: f5b6c7d8e9a0
Revises: e4a5b6c7d8f9
Create Date: 2026-12-16 09:35:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f5b6c7d8e9a0"
down_revision: str | None = "e4a5b6c7d8f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `activity_logs`."""
    op.create_table(
        "activity_logs",
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("user_name", sa.String(length=255), nullable=True),
        sa.Column("role_name", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("module", sa.String(length=50), nullable=False),
        sa.Column("entity_type", sa.String(length=100), nullable=True),
        sa.Column("entity_id", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("description_key", sa.String(length=255), nullable=True),
        sa.Column(
            "description_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("old_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("request_method", sa.String(length=10), nullable=True),
        sa.Column("request_url", sa.String(length=512), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="success", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_activity_logs_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_logs")),
    )
    op.create_index(
        op.f("ix_activity_logs_action"), "activity_logs", ["action"], unique=False
    )
    op.create_index(
        op.f("ix_activity_logs_created_at"),
        "activity_logs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_activity_logs_entity",
        "activity_logs",
        ["entity_type", "entity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_activity_logs_module"), "activity_logs", ["module"], unique=False
    )
    op.create_index(
        "ix_activity_logs_module_created_at",
        "activity_logs",
        ["module", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_activity_logs_status"), "activity_logs", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_activity_logs_user_id"), "activity_logs", ["user_id"], unique=False
    )
    op.create_index(
        "ix_activity_logs_user_id_created_at",
        "activity_logs",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop `activity_logs`."""
    op.drop_index("ix_activity_logs_user_id_created_at", table_name="activity_logs")
    op.drop_index(op.f("ix_activity_logs_user_id"), table_name="activity_logs")
    op.drop_index(op.f("ix_activity_logs_status"), table_name="activity_logs")
    op.drop_index("ix_activity_logs_module_created_at", table_name="activity_logs")
    op.drop_index(op.f("ix_activity_logs_module"), table_name="activity_logs")
    op.drop_index("ix_activity_logs_entity", table_name="activity_logs")
    op.drop_index(op.f("ix_activity_logs_created_at"), table_name="activity_logs")
    op.drop_index(op.f("ix_activity_logs_action"), table_name="activity_logs")
    op.drop_table("activity_logs")
