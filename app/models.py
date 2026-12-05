"""audio_assets 模型。

字段按工单要求：storage_key / original_filename / mime_type / size_bytes /
duration_sec / bitrate_kbps / sample_rate / sha256 / status / failure_reason，
再叠加平台统一字段 id(UUID) / org_id / site_id / created_at / created_by /
updated_at / deleted_at（软删除）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

STATUS_UPLOADING = "uploading"
STATUS_PROCESSING = "processing"
STATUS_READY = "ready"
STATUS_FAILED = "failed"
ALLOWED_STATUSES: tuple[str, ...] = (
    STATUS_UPLOADING,
    STATUS_PROCESSING,
    STATUS_READY,
    STATUS_FAILED,
)

# 去重索引的谓词：只有「未删除、有 sha256 且已 ready」的行才唯一。
# 这样同一份坏文件重复上传可以各自留下 failed 记录（便于排查），
# 而真正入库成功的资产在组织内保证一份。
_DEDUP_PREDICATE = text("sha256 IS NOT NULL AND deleted_at IS NULL AND status = 'ready'")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AudioAsset(Base):
    __tablename__ = "audio_assets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)

    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Numeric(9, 3), nullable=True)
    bitrate_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=STATUS_UPLOADING)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('uploading', 'processing', 'ready', 'failed')",
            name="ck_audio_assets_status",
        ),
        CheckConstraint("size_bytes > 0", name="ck_audio_assets_size_positive"),
        CheckConstraint(
            "mime_type IN ('audio/mpeg', 'audio/mp4', 'audio/x-m4a')",
            name="ck_audio_assets_mime_allowed",
        ),
        Index(
            "uq_audio_assets_org_sha256",
            "org_id",
            "sha256",
            unique=True,
            postgresql_where=_DEDUP_PREDICATE,
            sqlite_where=_DEDUP_PREDICATE,
        ),
        Index("ix_audio_assets_status_updated_at", "status", "updated_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"<AudioAsset {self.id} {self.status} {self.original_filename!r}>"
