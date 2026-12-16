"""link category images to the media library

A category's picture becomes a file of the media library:
`categories.image_media_id` replaces the `categories.image` URL. A picture
uploaded before the library existed (`/media/...`) becomes a library file of
its own, titled after its category; its size is not known here, so it reads
0 bytes. A link to an image elsewhere has no file to bring in, so the
upgrade stops and names how many there are: clear them, run it again, and
add the pictures to the library afterwards.

The downgrade puts each picture's URL back on its category. The library
files stay until the table goes, one revision down.

Revision ID: e0f1a2b3c4d5
Revises: d9e0f1a2b3c4
Create Date: 2026-12-16 13:05:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e0f1a2b3c4d5"
down_revision: str | None = "d9e0f1a2b3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Where the local storage backend serves uploads; copied, not imported.
MEDIA_PREFIX = "/media/"


def upgrade() -> None:
    """Add `image_media_id`, move uploaded pictures into the library, drop `image`."""
    connection = op.get_bind()

    elsewhere = connection.execute(
        sa.text(
            "SELECT count(*) FROM categories "
            "WHERE image IS NOT NULL AND image NOT LIKE :prefix"
        ),
        {"prefix": f"{MEDIA_PREFIX}%"},
    ).scalar_one()
    if elsewhere:
        raise RuntimeError(
            f"{elsewhere} categories show an image linked from outside this "
            "server, which the media library cannot hold. Clear those "
            "categories' `image`, run the upgrade again, then upload the "
            "pictures to the library."
        )

    op.add_column("categories", sa.Column("image_media_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_categories_image_media_id"),
        "categories",
        ["image_media_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("fk_categories_image_media_id_media_files"),
        "categories",
        "media_files",
        ["image_media_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # One library file per uploaded picture, even when categories share it.
    connection.execute(
        sa.text("""
            INSERT INTO media_files (
                title, file_name, storage_key, url, media_type, mime_type,
                extension, size_bytes, created_by, updated_by
            )
            SELECT DISTINCT ON (image)
                left(name, 255),
                regexp_replace(image, '^.*/', ''),
                substr(image, length(:prefix) + 1),
                image,
                'image',
                CASE lower(substring(image FROM '\\.[A-Za-z0-9]+$'))
                    WHEN '.png' THEN 'image/png'
                    WHEN '.gif' THEN 'image/gif'
                    WHEN '.webp' THEN 'image/webp'
                    ELSE 'image/jpeg'
                END,
                coalesce(lower(substring(image FROM '\\.[A-Za-z0-9]+$')), ''),
                0,
                created_by,
                updated_by
            FROM categories
            WHERE image LIKE :pattern
            ORDER BY image, created_at
            """),
        {"prefix": MEDIA_PREFIX, "pattern": f"{MEDIA_PREFIX}%"},
    )
    connection.execute(sa.text("""
            UPDATE categories c SET image_media_id = m.id
            FROM media_files m
            WHERE m.url = c.image
            """))

    op.drop_column("categories", "image")


def downgrade() -> None:
    """Put each picture's URL back on its category; drop `image_media_id`."""
    op.add_column(
        "categories",
        sa.Column("image", sa.VARCHAR(length=500), autoincrement=False, nullable=True),
    )
    op.get_bind().execute(sa.text("""
            UPDATE categories c SET image = m.url
            FROM media_files m
            WHERE m.id = c.image_media_id
            """))
    op.drop_constraint(
        op.f("fk_categories_image_media_id_media_files"),
        "categories",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_categories_image_media_id"), table_name="categories")
    op.drop_column("categories", "image_media_id")
