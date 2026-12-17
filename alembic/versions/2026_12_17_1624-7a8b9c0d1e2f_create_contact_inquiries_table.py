"""create contact inquiries table

The inquiries module, ported from bwin's: `contact_inquiries` holds what
visitors send through the website's contact forms. Seeded with its
permissions and settings by the next revision.

- `type` names the form (its page's URL segment, `contact-us` by default);
  `interested_in` is an array of the form's options, with a GIN index for
  "everyone who picked X".
- `status`, `notes`, `is_read`, `read_at` and `read_by` are the inbox's
  handling; `read_by` and `updated_by` let go of a deleted account
  (`SET NULL`).
- `ip_address` and `user_agent` trace abuse; the rate limit reads
  `(ip_address, created_at)`.
- Soft deleted, so a removal stays auditable.

Revision ID: 7a8b9c0d1e2f
Revises: 6f7a8b9c0d1e
Create Date: 2026-12-17 16:24:56.168149

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7a8b9c0d1e2f"
down_revision: str | None = "6f7a8b9c0d1e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this revision."""
    op.create_table(
        "contact_inquiries",
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=50), nullable=False),
        sa.Column(
            "type", sa.String(length=100), server_default="contact-us", nullable=False
        ),
        sa.Column(
            "interested_in", postgresql.ARRAY(sa.String(length=100)), nullable=False
        ),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=50), server_default="new", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("ip_address", sa.String(length=100), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("is_read", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_by", sa.UUID(), nullable=True),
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
            ["read_by"],
            ["users.id"],
            name=op.f("fk_contact_inquiries_read_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_contact_inquiries_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contact_inquiries")),
    )
    op.create_index(
        "ix_contact_inquiries_created_at",
        "contact_inquiries",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contact_inquiries_deleted_at"),
        "contact_inquiries",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contact_inquiries_email"), "contact_inquiries", ["email"], unique=False
    )
    op.create_index(
        "ix_contact_inquiries_interested_in",
        "contact_inquiries",
        ["interested_in"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_contact_inquiries_ip_address_created_at",
        "contact_inquiries",
        ["ip_address", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contact_inquiries_is_read"),
        "contact_inquiries",
        ["is_read"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contact_inquiries_phone"), "contact_inquiries", ["phone"], unique=False
    )
    op.create_index(
        op.f("ix_contact_inquiries_status"),
        "contact_inquiries",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_contact_inquiries_status_created_at",
        "contact_inquiries",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_contact_inquiries_type"), "contact_inquiries", ["type"], unique=False
    )


def downgrade() -> None:
    """Revert this revision."""
    op.drop_index(op.f("ix_contact_inquiries_type"), table_name="contact_inquiries")
    op.drop_index(
        "ix_contact_inquiries_status_created_at", table_name="contact_inquiries"
    )
    op.drop_index(op.f("ix_contact_inquiries_status"), table_name="contact_inquiries")
    op.drop_index(op.f("ix_contact_inquiries_phone"), table_name="contact_inquiries")
    op.drop_index(op.f("ix_contact_inquiries_is_read"), table_name="contact_inquiries")
    op.drop_index(
        "ix_contact_inquiries_ip_address_created_at", table_name="contact_inquiries"
    )
    op.drop_index(
        "ix_contact_inquiries_interested_in",
        table_name="contact_inquiries",
        postgresql_using="gin",
    )
    op.drop_index(op.f("ix_contact_inquiries_email"), table_name="contact_inquiries")
    op.drop_index(
        op.f("ix_contact_inquiries_deleted_at"), table_name="contact_inquiries"
    )
    op.drop_index("ix_contact_inquiries_created_at", table_name="contact_inquiries")
    op.drop_table("contact_inquiries")
