"""create translations table

Every user-facing string the API sends - messages, errors, labels - is read
from this table, one row per key and language. The locale files under
`app/locales` only fill it: missing keys are inserted at startup and by
`python -m scripts.seed`, and an edit made here through the API wins.

Revision ID: b1d2e3f4a5c6
Revises:
Create Date: 2026-12-16 09:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1d2e3f4a5c6"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create `translations`."""
    op.create_table(
        "translations",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("namespace", sa.String(length=64), nullable=False),
        sa.Column("language", sa.String(length=5), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_translations")),
        sa.UniqueConstraint("key", "language", name="uq_translations_key_language"),
    )
    op.create_index(
        "ix_translations_language_namespace",
        "translations",
        ["language", "namespace"],
        unique=False,
    )


def downgrade() -> None:
    """Drop `translations`."""
    op.drop_index("ix_translations_language_namespace", table_name="translations")
    op.drop_table("translations")
