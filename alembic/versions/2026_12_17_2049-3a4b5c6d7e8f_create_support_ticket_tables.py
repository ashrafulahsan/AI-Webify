"""create support ticket tables

The support desk, ported from bwin's support module without its course:
seven tables, seeded with permissions, settings and a category type by the
next revision.

- `support_tickets`: one per request for help. `ticket_no` is unique and
  never reused (`TKT-2026-000001`). `requester_id` is whom the ticket is
  for (bwin's `student_id`) and goes with the account (`CASCADE`);
  `assigned_to` and the other people let go of a removed account
  (`SET NULL`). `category_id` is a Support Ticket category, kept while
  filed against (`RESTRICT`). The counters and the rating are copies, for
  queues; `merged_into_id` points a duplicate at the ticket that took it.
- `support_ticket_messages`: the thread, replies, internal notes and
  system lines; a system line keeps its translation key and parameters
  (`message_key`, `message_params`), which bwin did not.
- `support_ticket_attachments`: files, stored under the private upload
  directory rather than in the media library, served only through the API.
- `support_ticket_activities`, `support_ticket_assignments`,
  `support_ticket_status_history`: append-only history. A timeline line
  keeps its key and parameters (`description_key`, `description_params`)
  next to its English text.
- `support_ticket_feedback`: one rating, 1 to 5, per ticket.

The thread and the history tables stamp `created_at` with
`clock_timestamp()`, not the transaction's `now()`, so the several rows one
request writes keep their order.

Revision ID: 3a4b5c6d7e8f
Revises: 2f3a4b5c6d7e
Create Date: 2026-12-17 20:49:42.119677

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "3a4b5c6d7e8f"
down_revision: str | None = "2f3a4b5c6d7e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "support_tickets",
        sa.Column("ticket_no", sa.String(length=30), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category_id", sa.UUID(), nullable=True),
        sa.Column("requester_id", sa.UUID(), nullable=False),
        sa.Column("assigned_to", sa.UUID(), nullable=True),
        sa.Column(
            "priority", sa.String(length=20), server_default="medium", nullable=False
        ),
        sa.Column(
            "status", sa.String(length=30), server_default="open", nullable=False
        ),
        sa.Column("source", sa.String(length=20), server_default="web", nullable=False),
        sa.Column("first_response_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reply_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_replies", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attachment_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_escalated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_by", sa.UUID(), nullable=True),
        sa.Column("escalation_reason", sa.String(length=500), nullable=True),
        sa.Column("satisfaction_rating", sa.Integer(), nullable=True),
        sa.Column("satisfaction_comment", sa.Text(), nullable=True),
        sa.Column("merged_into_id", sa.UUID(), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "satisfaction_rating IS NULL OR satisfaction_rating BETWEEN 1 AND 5",
            name=op.f("ck_support_tickets_satisfaction_rating_range"),
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to"],
            ["users.id"],
            name=op.f("fk_support_tickets_assigned_to_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["categories.id"],
            name=op.f("fk_support_tickets_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_support_tickets_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["escalated_by"],
            ["users.id"],
            name=op.f("fk_support_tickets_escalated_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["merged_into_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_tickets_merged_into_id_support_tickets"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"],
            ["users.id"],
            name=op.f("fk_support_tickets_requester_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_support_tickets_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_tickets")),
    )
    op.create_index(
        "ix_support_tickets_assigned_to_status",
        "support_tickets",
        ["assigned_to", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_tickets_category_id"),
        "support_tickets",
        ["category_id"],
        unique=False,
    )
    op.create_index(
        "ix_support_tickets_created_at", "support_tickets", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_support_tickets_deleted_at"),
        "support_tickets",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_tickets_is_escalated"),
        "support_tickets",
        ["is_escalated"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_tickets_last_reply_at"),
        "support_tickets",
        ["last_reply_at"],
        unique=False,
    )
    op.create_index(
        "ix_support_tickets_requester_id_status",
        "support_tickets",
        ["requester_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_support_tickets_status_priority",
        "support_tickets",
        ["status", "priority"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_tickets_ticket_no"),
        "support_tickets",
        ["ticket_no"],
        unique=True,
    )
    op.create_table(
        "support_ticket_activities",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("activity_type", sa.String(length=50), nullable=False),
        sa.Column("activity_description", sa.String(length=500), nullable=False),
        sa.Column("description_key", sa.String(length=150), nullable=True),
        sa.Column(
            "description_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_activities_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_support_ticket_activities_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_activities")),
    )
    op.create_index(
        "ix_support_ticket_activities_ticket_id_created_at",
        "support_ticket_activities",
        ["ticket_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_ticket_activities_user_id"),
        "support_ticket_activities",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "support_ticket_assignments",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("assigned_from", sa.UUID(), nullable=True),
        sa.Column("assigned_to", sa.UUID(), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["assigned_from"],
            ["users.id"],
            name=op.f("fk_support_ticket_assignments_assigned_from_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to"],
            ["users.id"],
            name=op.f("fk_support_ticket_assignments_assigned_to_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_support_ticket_assignments_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_assignments_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_assignments")),
    )
    op.create_index(
        op.f("ix_support_ticket_assignments_assigned_to"),
        "support_ticket_assignments",
        ["assigned_to"],
        unique=False,
    )
    op.create_index(
        "ix_support_ticket_assignments_ticket_id_created_at",
        "support_ticket_assignments",
        ["ticket_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "support_ticket_feedback",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("submitted_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.CheckConstraint(
            "rating BETWEEN 1 AND 5",
            name=op.f("ck_support_ticket_feedback_rating_range"),
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"],
            ["users.id"],
            name=op.f("fk_support_ticket_feedback_submitted_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_feedback_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_feedback")),
        sa.UniqueConstraint(
            "ticket_id", name=op.f("uq_support_ticket_feedback_ticket_id")
        ),
    )
    op.create_table(
        "support_ticket_messages",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("message_key", sa.String(length=150), nullable=True),
        sa.Column(
            "message_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "is_internal_note", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column(
            "is_system_message", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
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
            name=op.f("fk_support_ticket_messages_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_messages_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_support_ticket_messages_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_support_ticket_messages_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_messages")),
    )
    op.create_index(
        op.f("ix_support_ticket_messages_deleted_at"),
        "support_ticket_messages",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_support_ticket_messages_ticket_id_created_at",
        "support_ticket_messages",
        ["ticket_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_ticket_messages_user_id"),
        "support_ticket_messages",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "support_ticket_status_history",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("old_status", sa.String(length=30), nullable=True),
        sa.Column("new_status", sa.String(length=30), nullable=False),
        sa.Column("changed_by", sa.UUID(), nullable=True),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"],
            ["users.id"],
            name=op.f("fk_support_ticket_status_history_changed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_status_history_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_status_history")),
    )
    op.create_index(
        "ix_support_ticket_status_history_ticket_id_created_at",
        "support_ticket_status_history",
        ["ticket_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "support_ticket_attachments",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("message_id", sa.UUID(), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("mime_type", sa.String(length=150), nullable=True),
        sa.Column("uploaded_by", sa.UUID(), nullable=True),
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
            ["message_id"],
            ["support_ticket_messages.id"],
            name=op.f(
                "fk_support_ticket_attachments_message_id_support_ticket_messages"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["support_tickets.id"],
            name=op.f("fk_support_ticket_attachments_ticket_id_support_tickets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_support_ticket_attachments_uploaded_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_ticket_attachments")),
    )
    op.create_index(
        op.f("ix_support_ticket_attachments_deleted_at"),
        "support_ticket_attachments",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_ticket_attachments_message_id"),
        "support_ticket_attachments",
        ["message_id"],
        unique=False,
    )
    op.create_index(
        "ix_support_ticket_attachments_ticket_id_created_at",
        "support_ticket_attachments",
        ["ticket_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_index(
        "ix_support_ticket_attachments_ticket_id_created_at",
        table_name="support_ticket_attachments",
    )
    op.drop_index(
        op.f("ix_support_ticket_attachments_message_id"),
        table_name="support_ticket_attachments",
    )
    op.drop_index(
        op.f("ix_support_ticket_attachments_deleted_at"),
        table_name="support_ticket_attachments",
    )
    op.drop_table("support_ticket_attachments")
    op.drop_index(
        "ix_support_ticket_status_history_ticket_id_created_at",
        table_name="support_ticket_status_history",
    )
    op.drop_table("support_ticket_status_history")
    op.drop_index(
        op.f("ix_support_ticket_messages_user_id"), table_name="support_ticket_messages"
    )
    op.drop_index(
        "ix_support_ticket_messages_ticket_id_created_at",
        table_name="support_ticket_messages",
    )
    op.drop_index(
        op.f("ix_support_ticket_messages_deleted_at"),
        table_name="support_ticket_messages",
    )
    op.drop_table("support_ticket_messages")
    op.drop_table("support_ticket_feedback")
    op.drop_index(
        "ix_support_ticket_assignments_ticket_id_created_at",
        table_name="support_ticket_assignments",
    )
    op.drop_index(
        op.f("ix_support_ticket_assignments_assigned_to"),
        table_name="support_ticket_assignments",
    )
    op.drop_table("support_ticket_assignments")
    op.drop_index(
        op.f("ix_support_ticket_activities_user_id"),
        table_name="support_ticket_activities",
    )
    op.drop_index(
        "ix_support_ticket_activities_ticket_id_created_at",
        table_name="support_ticket_activities",
    )
    op.drop_table("support_ticket_activities")
    op.drop_index(op.f("ix_support_tickets_ticket_no"), table_name="support_tickets")
    op.drop_index("ix_support_tickets_status_priority", table_name="support_tickets")
    op.drop_index(
        "ix_support_tickets_requester_id_status", table_name="support_tickets"
    )
    op.drop_index(
        op.f("ix_support_tickets_last_reply_at"), table_name="support_tickets"
    )
    op.drop_index(op.f("ix_support_tickets_is_escalated"), table_name="support_tickets")
    op.drop_index(op.f("ix_support_tickets_deleted_at"), table_name="support_tickets")
    op.drop_index("ix_support_tickets_created_at", table_name="support_tickets")
    op.drop_index(op.f("ix_support_tickets_category_id"), table_name="support_tickets")
    op.drop_index("ix_support_tickets_assigned_to_status", table_name="support_tickets")
    op.drop_table("support_tickets")
