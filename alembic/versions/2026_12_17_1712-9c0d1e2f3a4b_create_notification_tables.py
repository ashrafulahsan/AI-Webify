"""create notification tables

The notifications module, ported from bwin's: `notifications` holds the
announcements, `notification_recipients` one row per account that received
one. Seeded with its permissions by the next revision.

- `delivery_type` says how the audience was chosen (`global`, `role`,
  `user`) and `target_ids` which roles or accounts; the recipient rows are
  resolved once, when it is sent.
- The text columns hold the default language; translations are labels
  under `labels.notification.<id hex>.*`.
- `image_media_id` is a library file (`SET NULL`), where bwin kept a URL.
- `total_recipients`, `total_reads` and `total_detail_views` are running
  totals, so the list needs no count per row.
- A recipient row is unique per notification and account, goes with
  either (`CASCADE`), and tracks reads, details page views and archiving.
- Notifications are soft deleted, so withdrawing one keeps its recipients'
  rows for a restore.

Revision ID: 9c0d1e2f3a4b
Revises: 8b9c0d1e2f3a
Create Date: 2026-12-17 17:12:45.185452

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "9c0d1e2f3a4b"
down_revision: str | None = "8b9c0d1e2f3a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "notifications",
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("short_message", sa.Text(), nullable=False),
        sa.Column("details_content", sa.Text(), nullable=False),
        sa.Column(
            "notification_type",
            sa.String(length=50),
            server_default="admin",
            nullable=False,
        ),
        sa.Column(
            "delivery_type",
            sa.String(length=50),
            server_default="global",
            nullable=False,
        ),
        sa.Column("target_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "priority", sa.String(length=50), server_default="normal", nullable=False
        ),
        sa.Column("icon", sa.String(length=100), nullable=True),
        sa.Column("image_media_id", sa.UUID(), nullable=True),
        sa.Column(
            "has_details_page", sa.Boolean(), server_default="true", nullable=False
        ),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("publish_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_recipients", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_reads", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "total_detail_views", sa.Integer(), server_default="0", nullable=False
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
            name=op.f("fk_notifications_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["image_media_id"],
            ["media_files.id"],
            name=op.f("fk_notifications_image_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_notifications_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index(
        "ix_notifications_created_at", "notifications", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_notifications_created_by"),
        "notifications",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_deleted_at"),
        "notifications",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_delivery_type"),
        "notifications",
        ["delivery_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_expires_at"),
        "notifications",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_image_media_id"),
        "notifications",
        ["image_media_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_is_active"), "notifications", ["is_active"], unique=False
    )
    op.create_index(
        "ix_notifications_is_active_publish_at",
        "notifications",
        ["is_active", "publish_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_notification_type"),
        "notifications",
        ["notification_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_priority"), "notifications", ["priority"], unique=False
    )
    op.create_index(
        op.f("ix_notifications_publish_at"),
        "notifications",
        ["publish_at"],
        unique=False,
    )
    op.create_table(
        "notification_recipients",
        sa.Column("notification_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column(
            "delivered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("is_read", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "details_viewed", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column(
            "details_view_count", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column("details_viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_archived", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
            ["notification_id"],
            ["notifications.id"],
            name=op.f("fk_notification_recipients_notification_id_notifications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notification_recipients_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_recipients")),
        sa.UniqueConstraint(
            "notification_id", "user_id", name="uq_notification_recipients_pair"
        ),
    )
    op.create_index(
        "ix_notification_recipients_created_at",
        "notification_recipients",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_recipients_details_viewed"),
        "notification_recipients",
        ["details_viewed"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_recipients_is_read"),
        "notification_recipients",
        ["is_read"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_recipients_notification_id"),
        "notification_recipients",
        ["notification_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_recipients_user_id"),
        "notification_recipients",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_notification_recipients_user_id_is_read",
        "notification_recipients",
        ["user_id", "is_read"],
        unique=False,
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_index(
        "ix_notification_recipients_user_id_is_read",
        table_name="notification_recipients",
    )
    op.drop_index(
        op.f("ix_notification_recipients_user_id"), table_name="notification_recipients"
    )
    op.drop_index(
        op.f("ix_notification_recipients_notification_id"),
        table_name="notification_recipients",
    )
    op.drop_index(
        op.f("ix_notification_recipients_is_read"), table_name="notification_recipients"
    )
    op.drop_index(
        op.f("ix_notification_recipients_details_viewed"),
        table_name="notification_recipients",
    )
    op.drop_index(
        "ix_notification_recipients_created_at", table_name="notification_recipients"
    )
    op.drop_table("notification_recipients")
    op.drop_index(op.f("ix_notifications_publish_at"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_priority"), table_name="notifications")
    op.drop_index(
        op.f("ix_notifications_notification_type"), table_name="notifications"
    )
    op.drop_index("ix_notifications_is_active_publish_at", table_name="notifications")
    op.drop_index(op.f("ix_notifications_is_active"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_image_media_id"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_expires_at"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_delivery_type"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_deleted_at"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_created_by"), table_name="notifications")
    op.drop_index("ix_notifications_created_at", table_name="notifications")
    op.drop_table("notifications")
