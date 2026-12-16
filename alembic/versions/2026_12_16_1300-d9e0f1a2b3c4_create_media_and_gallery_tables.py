"""create media and gallery tables

`media_files` is the media library: one row per stored file - image,
document or video - with its storage key, URL, type and size, and its title,
alternative text and caption in the default language (other languages live
in `translations`, under `labels.media_file.*`). `galleries` and
`gallery_items` arrange library files into ordered galleries.

Revision ID: d9e0f1a2b3c4
Revises: c8e9f0a1b2d3
Create Date: 2026-12-16 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9e0f1a2b3c4"
down_revision: str | None = "c8e9f0a1b2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `media_files`, `galleries` and `gallery_items`."""
    op.create_table(
        "media_files",
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("alt_text", sa.String(length=500), nullable=True),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=500), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("extension", sa.String(length=10), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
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
            name=op.f("fk_media_files_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_media_files_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_files")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_media_files_storage_key")),
    )
    op.create_index(
        op.f("ix_media_files_created_by"), "media_files", ["created_by"], unique=False
    )
    op.create_index(
        op.f("ix_media_files_deleted_at"), "media_files", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_media_files_media_type"), "media_files", ["media_type"], unique=False
    )
    op.create_table(
        "galleries",
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("slug", sa.String(length=180), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=20), server_default="active", nullable=False
        ),
        sa.Column("cover_media_id", sa.UUID(), nullable=True),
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
            ["cover_media_id"],
            ["media_files.id"],
            name=op.f("fk_galleries_cover_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_galleries_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_galleries_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_galleries")),
    )
    op.create_index(
        op.f("ix_galleries_cover_media_id"),
        "galleries",
        ["cover_media_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_galleries_deleted_at"), "galleries", ["deleted_at"], unique=False
    )
    op.create_index(op.f("ix_galleries_slug"), "galleries", ["slug"], unique=True)
    op.create_index(op.f("ix_galleries_status"), "galleries", ["status"], unique=False)
    op.create_table(
        "gallery_items",
        sa.Column("gallery_id", sa.UUID(), nullable=False),
        sa.Column("media_id", sa.UUID(), nullable=False),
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
            ["gallery_id"],
            ["galleries.id"],
            name=op.f("fk_gallery_items_gallery_id_galleries"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["media_id"],
            ["media_files.id"],
            name=op.f("fk_gallery_items_media_id_media_files"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gallery_items")),
        sa.UniqueConstraint(
            "gallery_id",
            "media_id",
            deferrable=True,
            initially="DEFERRED",
            name="uq_gallery_items_gallery_media",
        ),
    )
    op.create_index(
        op.f("ix_gallery_items_media_id"), "gallery_items", ["media_id"], unique=False
    )


def downgrade() -> None:
    """Drop the three tables, items first."""
    op.drop_index(op.f("ix_gallery_items_media_id"), table_name="gallery_items")
    op.drop_table("gallery_items")
    op.drop_index(op.f("ix_galleries_status"), table_name="galleries")
    op.drop_index(op.f("ix_galleries_slug"), table_name="galleries")
    op.drop_index(op.f("ix_galleries_deleted_at"), table_name="galleries")
    op.drop_index(op.f("ix_galleries_cover_media_id"), table_name="galleries")
    op.drop_table("galleries")
    op.drop_index(op.f("ix_media_files_media_type"), table_name="media_files")
    op.drop_index(op.f("ix_media_files_deleted_at"), table_name="media_files")
    op.drop_index(op.f("ix_media_files_created_by"), table_name="media_files")
    op.drop_table("media_files")
