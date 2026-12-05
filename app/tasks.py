"""上传完成后的探测任务。

职责：
1. complete 接口已经把对象下载到本地临时文件（同时算了 sha256 用于去重），
   这里负责用 ffprobe 读出时长/码率/采样率，把资产推进到 ready 或 failed；
2. 进程重启会丢掉内存里的后台任务，因此提供 probe_from_storage()：
   直接从对象存储重新下载再探测，给 app/cli.py 的 reaper 使用。
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.ffprobe import ProbeError, probe_file
from app.models import STATUS_FAILED, STATUS_PROCESSING, STATUS_READY, AudioAsset
from app.storage import ObjectMissing, ObjectTooLarge, S3Storage, StorageError

_FAILURE_LIMIT = 500


def _truncate(reason: str, limit: int = _FAILURE_LIMIT) -> str:
    reason = " ".join(str(reason).split())
    return reason if len(reason) <= limit else reason[: limit - 1] + "…"


def _mark_failed(session, asset: AudioAsset, reason: str) -> None:
    asset.status = STATUS_FAILED
    asset.failure_reason = _truncate(reason)
    session.commit()


def probe_local_file(
    session_factory,
    settings: Settings,
    asset_id,
    local_path: str,
) -> AudioAsset | None:
    """探测本地文件并落库。返回处理后的资产（找不到/状态已变则返回 None）。"""
    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        if asset is None:
            return None
        if asset.status != STATUS_PROCESSING:
            # 已经被别的路径处理过（重复任务 / reaper 与请求并发），不重复写
            return asset
        try:
            result = probe_file(
                local_path,
                binary=settings.ffprobe_bin,
                timeout=settings.ffprobe_timeout_seconds,
            )
        except ProbeError as exc:
            _mark_failed(session, asset, str(exc))
            return asset
        asset.duration_sec = Decimal(str(result.duration_sec))
        asset.bitrate_kbps = result.bitrate_kbps
        asset.sample_rate = result.sample_rate
        asset.status = STATUS_READY
        asset.failure_reason = None
        asset.updated_at = datetime.now(timezone.utc)
        try:
            session.commit()
        except IntegrityError:
            # 并发窗口：另一条 complete 已经把同 sha256 的资产写成 ready，
            # 部分唯一索引会拒绝本次 ready。回查已有资产，把本条降级为 failed 并注明归属，
            # 保证同组织同文件只有一条可用记录（sequential 场景由 api.complete 直接去重）。
            session.rollback()
            session.expire_all()
            duplicate = (
                session.query(AudioAsset)
                .filter(
                    AudioAsset.org_id == asset.org_id,
                    AudioAsset.sha256 == asset.sha256,
                    AudioAsset.id != asset.id,
                    AudioAsset.status == STATUS_READY,
                    AudioAsset.deleted_at.is_(None),
                )
                .first()
            )
            current = session.get(AudioAsset, asset_id)
            if current is not None:
                current.status = STATUS_FAILED
                current.updated_at = datetime.now(timezone.utc)
                if duplicate is not None:
                    current.failure_reason = f"duplicate_of:{duplicate.id}"
                else:  # pragma: no cover - 唯一索引冲突却查不到对手，保留可诊断信息
                    current.failure_reason = "duplicate_sha256_conflict"
                session.commit()
            return current
        return asset
    finally:
        session.close()


def probe_from_storage(
    session_factory,
    storage: S3Storage,
    settings: Settings,
    asset_id,
) -> AudioAsset | None:
    """从对象存储重新取回对象再探测（重试用/进程重启后补跑）。"""
    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        if asset is None:
            return None
        if asset.status not in {STATUS_PROCESSING, STATUS_FAILED}:
            return asset
        key = asset.storage_key
    finally:
        session.close()

    work_dir = settings.probe_work_dir
    fd, path = tempfile.mkstemp(prefix="audio-probe-", suffix=".bin", dir=work_dir)
    os.close(fd)
    try:
        try:
            storage.download_to_file(key, path, settings.max_upload_bytes)
        except ObjectMissing as exc:
            session = session_factory()
            try:
                asset = session.get(AudioAsset, asset_id)
                if asset is not None:
                    _mark_failed(session, asset, f"storage_object_missing: {exc}")
                return asset
            finally:
                session.close()
        except ObjectTooLarge as exc:
            session = session_factory()
            try:
                asset = session.get(AudioAsset, asset_id)
                if asset is not None:
                    _mark_failed(session, asset, f"file_too_large: {exc}")
                return asset
            finally:
                session.close()
        except StorageError as exc:
            session = session_factory()
            try:
                asset = session.get(AudioAsset, asset_id)
                if asset is not None:
                    _mark_failed(session, asset, f"storage_unavailable: {exc}")
                return asset
            finally:
                session.close()
        return probe_local_file(session_factory, settings, asset_id, path)
    finally:
        try:
            os.unlink(path)
        except OSError:  # pragma: no cover - 清理失败不影响业务结果
            pass


def reap_stale(
    session_factory,
    storage: S3Storage,
    settings: Settings,
    *,
    stale_minutes: int = 30,
) -> int:
    """把卡在 processing 超过阈值的资产重新探测一遍，返回处理条数。"""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    session = session_factory()
    try:
        rows = (
            session.query(AudioAsset)
            .filter(AudioAsset.status == STATUS_PROCESSING)
            .filter(AudioAsset.deleted_at.is_(None))
            .filter(AudioAsset.updated_at < cutoff)
            .all()
        )
        ids = [row.id for row in rows]
    finally:
        session.close()

    for asset_id in ids:
        probe_from_storage(session_factory, storage, settings, asset_id)
    return len(ids)
