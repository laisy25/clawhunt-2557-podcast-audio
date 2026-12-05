"""audio_assets 建表

Revision ID: 0001_audio_assets
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_audio_assets"
down_revision = None
branch_labels = None
depends_on = None

DEDUP_PREDICATE = sa.text("sha256 IS NOT NULL AND deleted_at IS NULL AND status = 'ready'")


def upgrade() -> None:
    op.create_table(
        "audio_assets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("duration_sec", sa.Numeric(precision=9, scale=3), nullable=True),
        sa.Column("bitrate_kbps", sa.Integer(), nullable=True),
        sa.Column("sample_rate", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('uploading', 'processing', 'ready', 'failed')",
            name="ck_audio_assets_status",
        ),
        sa.CheckConstraint("size_bytes > 0", name="ck_audio_assets_size_positive"),
        sa.CheckConstraint(
            "mime_type IN ('audio/mpeg', 'audio/mp4', 'audio/x-m4a')",
            name="ck_audio_assets_mime_allowed",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audio_assets_org_id", "audio_assets", ["org_id"])
    op.create_index("ix_audio_assets_site_id", "audio_assets", ["site_id"])
    op.create_index("uq_audio_assets_storage_key", "audio_assets", ["storage_key"], unique=True)
    op.create_index(
        "uq_audio_assets_org_sha256",
        "audio_assets",
        ["org_id", "sha256"],
        unique=True,
        postgresql_where=DEDUP_PREDICATE,
        sqlite_where=DEDUP_PREDICATE,
    )
    op.create_index(
        "ix_audio_assets_status_updated_at",
        "audio_assets",
        ["status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_audio_assets_status_updated_at", table_name="audio_assets")
    op.drop_index("uq_audio_assets_org_sha256", table_name="audio_assets")
    op.drop_index("uq_audio_assets_storage_key", table_name="audio_assets")
    op.drop_index("ix_audio_assets_site_id", table_name="audio_assets")
    op.drop_index("ix_audio_assets_org_id", table_name="audio_assets")
    op.drop_table("audio_assets")
