"""create post tables

The posts module, ported from bwin's blogs without the blog/article split. A
post is filed under a category of the Post Category type (seeded by the next
revision):

- `posts` holds the writing: title, slug, excerpt and content in the default
  language (other languages live in `translations`, under
  `labels.post.*`), a picture and a featured video (a library file, or a
  YouTube link), its place in its category's order, its status and
  publication date, its byline, and its search and social metadata.
- `post_custom_fields` holds each post's own typed extra values, with the
  same columns as `category_custom_fields`.
- `post_comments` holds what signed-in readers wrote, with one level of
  replies and a moderation status.
- `post_reactions` holds one reaction per account and post.

Revision ID: 3c4d5e6f7a8b
Revises: 2b3c4d5e6f7a
Create Date: 2026-12-17 11:53:42.221305

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "3c4d5e6f7a8b"
down_revision: str | None = "2b3c4d5e6f7a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `posts`, `post_comments`, `post_custom_fields` and
    `post_reactions`."""
    op.create_table(
        "posts",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=200), nullable=False),
        sa.Column("excerpt", sa.String(length=500), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("image_media_id", sa.UUID(), nullable=True),
        sa.Column("featured_video_url", sa.String(length=500), nullable=True),
        sa.Column("featured_video_media_id", sa.UUID(), nullable=True),
        sa.Column("post_category_id", sa.UUID(), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="draft", nullable=False
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_featured", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "allow_comments", sa.Boolean(), server_default="true", nullable=False
        ),
        sa.Column("reading_minutes", sa.Integer(), server_default="1", nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=True),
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
        sa.Column("meta_title", sa.String(length=255), nullable=True),
        sa.Column("meta_description", sa.String(length=500), nullable=True),
        sa.Column("meta_keywords", sa.String(length=255), nullable=True),
        sa.Column("canonical_url", sa.String(length=500), nullable=True),
        sa.Column(
            "meta_robots",
            sa.String(length=100),
            server_default=sa.text("'index, follow'"),
            nullable=False,
        ),
        sa.Column("og_title", sa.String(length=255), nullable=True),
        sa.Column("og_description", sa.String(length=500), nullable=True),
        sa.Column("og_image_media_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name=op.f("fk_posts_author_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_posts_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["featured_video_media_id"],
            ["media_files.id"],
            name=op.f("fk_posts_featured_video_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["image_media_id"],
            ["media_files.id"],
            name=op.f("fk_posts_image_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["og_image_media_id"],
            ["media_files.id"],
            name=op.f("fk_posts_og_image_media_id_media_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["post_category_id"],
            ["categories.id"],
            name=op.f("fk_posts_post_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_posts_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_posts")),
    )
    op.create_index(op.f("ix_posts_author_id"), "posts", ["author_id"], unique=False)
    op.create_index(op.f("ix_posts_deleted_at"), "posts", ["deleted_at"], unique=False)
    op.create_index(
        op.f("ix_posts_featured_video_media_id"),
        "posts",
        ["featured_video_media_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_posts_image_media_id"), "posts", ["image_media_id"], unique=False
    )
    op.create_index(
        op.f("ix_posts_og_image_media_id"), "posts", ["og_image_media_id"], unique=False
    )
    op.create_index(
        "ix_posts_post_category_id_sort_order",
        "posts",
        ["post_category_id", "sort_order"],
        unique=False,
    )
    op.create_index(op.f("ix_posts_slug"), "posts", ["slug"], unique=True)
    op.create_index(
        "ix_posts_status_published_at",
        "posts",
        ["status", "published_at"],
        unique=False,
    )
    op.create_table(
        "post_comments",
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "status", sa.String(length=20), server_default="pending", nullable=False
        ),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("moderated_by", sa.UUID(), nullable=True),
        sa.Column("moderated_at", sa.DateTime(timezone=True), nullable=True),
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
            ["moderated_by"],
            ["users.id"],
            name=op.f("fk_post_comments_moderated_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["post_comments.id"],
            name=op.f("fk_post_comments_parent_id_post_comments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_comments_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_post_comments_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_comments")),
    )
    op.create_index(
        op.f("ix_post_comments_deleted_at"),
        "post_comments",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_post_comments_parent_id"), "post_comments", ["parent_id"], unique=False
    )
    op.create_index(
        "ix_post_comments_post_status_created",
        "post_comments",
        ["post_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_post_comments_user_id"), "post_comments", ["user_id"], unique=False
    )
    op.create_table(
        "post_custom_fields",
        sa.Column("post_id", sa.UUID(), nullable=False),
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
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_custom_fields_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_custom_fields")),
        sa.UniqueConstraint(
            "post_id",
            "field_key",
            deferrable=True,
            initially="DEFERRED",
            name="uq_post_custom_fields_post_key",
        ),
    )
    op.create_index(
        op.f("ix_post_custom_fields_post_id"),
        "post_custom_fields",
        ["post_id"],
        unique=False,
    )
    op.create_table(
        "post_reactions",
        sa.Column("post_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("reaction", sa.String(length=20), nullable=False),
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
            ["post_id"],
            ["posts.id"],
            name=op.f("fk_post_reactions_post_id_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_post_reactions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_post_reactions")),
        sa.UniqueConstraint("post_id", "user_id", name="uq_post_reactions_post_user"),
    )
    op.create_index(
        op.f("ix_post_reactions_post_id"), "post_reactions", ["post_id"], unique=False
    )
    op.create_index(
        op.f("ix_post_reactions_user_id"), "post_reactions", ["user_id"], unique=False
    )


def downgrade() -> None:
    """Drop the four tables, with every post, comment and reaction."""
    op.drop_index(op.f("ix_post_reactions_user_id"), table_name="post_reactions")
    op.drop_index(op.f("ix_post_reactions_post_id"), table_name="post_reactions")
    op.drop_table("post_reactions")
    op.drop_index(
        op.f("ix_post_custom_fields_post_id"), table_name="post_custom_fields"
    )
    op.drop_table("post_custom_fields")
    op.drop_index(op.f("ix_post_comments_user_id"), table_name="post_comments")
    op.drop_index("ix_post_comments_post_status_created", table_name="post_comments")
    op.drop_index(op.f("ix_post_comments_parent_id"), table_name="post_comments")
    op.drop_index(op.f("ix_post_comments_deleted_at"), table_name="post_comments")
    op.drop_table("post_comments")
    op.drop_index("ix_posts_status_published_at", table_name="posts")
    op.drop_index(op.f("ix_posts_slug"), table_name="posts")
    op.drop_index("ix_posts_post_category_id_sort_order", table_name="posts")
    op.drop_index(op.f("ix_posts_og_image_media_id"), table_name="posts")
    op.drop_index(op.f("ix_posts_image_media_id"), table_name="posts")
    op.drop_index(op.f("ix_posts_featured_video_media_id"), table_name="posts")
    op.drop_index(op.f("ix_posts_deleted_at"), table_name="posts")
    op.drop_index(op.f("ix_posts_author_id"), table_name="posts")
    op.drop_table("posts")
