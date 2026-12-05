"""本单的两个接口 + 一个状态查询接口。"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Header, Request, Response
from sqlalchemy.exc import IntegrityError

from app.config import ALLOWED_MIME_TYPES, Settings
from app.errors import ERROR_SPECS, ApiError
from app.models import (
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_READY,
    STATUS_UPLOADING,
    AudioAsset,
)
from app.schemas import (
    AssetResponse,
    CompleteUploadRequest,
    CompleteUploadResponse,
    ErrorCodeEntry,
    ErrorCodeList,
    UploadUrlRequest,
    UploadUrlResponse,
)
from app.storage import (
    ObjectMissing,
    ObjectTooLarge,
    StorageError,
    build_object_key,
)
from app.tasks import probe_local_file

router = APIRouter(prefix="/api/admin/podcast/audio-assets", tags=["podcast-audio"])


class TenantContext:
    __slots__ = ("org_id", "site_id", "actor")

    def __init__(self, org_id: uuid.UUID, site_id: uuid.UUID, actor: str) -> None:
        self.org_id = org_id
        self.site_id = site_id
        self.actor = actor


def _tenant(
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> TenantContext:
    if not x_org_id or not x_site_id or not x_actor:
        raise ApiError("missing_tenant_context", detail="需要 X-Org-Id / X-Site-Id / X-Actor 三个请求头")
    try:
        org_id = uuid.UUID(x_org_id)
        site_id = uuid.UUID(x_site_id)
    except ValueError as exc:
        raise ApiError("invalid_tenant_context", detail=str(exc)) from exc
    return TenantContext(org_id=org_id, site_id=site_id, actor=x_actor.strip()[:128] or "unknown")


def _validate_filename(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 255:
        raise ApiError("invalid_filename", detail="文件名不能为空且不超过 255 字符")
    if any(ch in cleaned for ch in ("/", "\\")) or ".." in cleaned:
        raise ApiError("invalid_filename", detail="文件名不能包含路径分隔符或 ..")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ApiError("invalid_filename", detail="文件名不能包含控制字符")
    return cleaned


def _validate_mime(mime: str) -> str:
    normalized = mime.strip().lower()
    if normalized not in ALLOWED_MIME_TYPES:
        raise ApiError(
            "unsupported_mime_type",
            detail=f"允许的类型: {', '.join(ALLOWED_MIME_TYPES)}；收到: {mime!r}",
        )
    return normalized


def _asset_response(asset: AudioAsset, *, deduplicated: bool = False) -> AssetResponse:
    data = AssetResponse.model_validate(asset)
    data.duration_sec = float(asset.duration_sec) if asset.duration_sec is not None else None
    data.deduplicated = deduplicated
    return data


def _mark_failed_and_raise(session, asset: AudioAsset, code: str, detail: str) -> None:
    asset.status = STATUS_FAILED
    asset.failure_reason = f"{code}: {detail}"[:500]
    asset.updated_at = datetime.now(timezone.utc)
    session.commit()
    raise ApiError(code, detail=detail)


def _delete_quietly(storage, key: str) -> None:
    """清理去重时多余的对象；存储侧失败不影响主流程（有 reaper/运维兜底）。"""
    try:
        storage.delete(key)
    except StorageError:
        pass


def _cleanup_then_probe(session_factory, settings: Settings, asset_id, path: str) -> None:
    try:
        probe_local_file(session_factory, settings, asset_id, path)
    finally:
        try:
            os.unlink(path)
        except OSError:  # pragma: no cover - 清理失败不影响业务结果
            pass


@router.get("/error-codes", response_model=ErrorCodeList)
def list_error_codes() -> ErrorCodeList:
    """错误码清单（与 README 表格同源）。"""
    return ErrorCodeList(
        items=[
            ErrorCodeEntry(
                code=spec.code,
                status_code=spec.status_code,
                message=spec.message,
                trigger=spec.trigger,
            )
            for spec in ERROR_SPECS
        ]
    )


@router.post("/upload-url", response_model=UploadUrlResponse)
def create_upload_url(
    payload: UploadUrlRequest,
    request: Request,
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> UploadUrlResponse:
    ctx = _tenant(x_org_id, x_site_id, x_actor)
    settings: Settings = request.app.state.settings
    session_factory = request.app.state.session_factory
    storage = request.app.state.storage

    filename = _validate_filename(payload.original_filename)
    mime = _validate_mime(payload.mime_type)
    if payload.size_bytes <= 0:
        raise ApiError("invalid_size_bytes", detail="size_bytes 必须大于 0")
    if payload.size_bytes > settings.max_upload_bytes:
        raise ApiError(
            "file_too_large",
            detail=f"上限 {settings.max_upload_bytes} 字节，声明 {payload.size_bytes} 字节",
        )

    asset_id = uuid.uuid4()
    storage_key = build_object_key(ctx.org_id, asset_id, filename)
    ttl = settings.s3_presign_ttl_seconds
    try:
        upload_url = storage.presign_put(storage_key, mime, ttl)
    except StorageError as exc:
        raise ApiError("storage_unavailable", detail=str(exc)) from exc

    asset = AudioAsset(
        id=asset_id,
        org_id=ctx.org_id,
        site_id=ctx.site_id,
        storage_key=storage_key,
        original_filename=filename,
        mime_type=mime,
        size_bytes=payload.size_bytes,
        status=STATUS_UPLOADING,
        created_by=ctx.actor,
    )
    session = session_factory()
    try:
        session.add(asset)
        session.commit()
        session.refresh(asset)
        return UploadUrlResponse(
            asset_id=asset.id,
            storage_key=storage_key,
            upload_url=upload_url,
            method="PUT",
            headers={"Content-Type": mime},
            expires_in=ttl,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl),
            max_size_bytes=settings.max_upload_bytes,
        )
    finally:
        session.close()


@router.post("/{asset_id}/complete", response_model=CompleteUploadResponse)
def complete_upload(
    asset_id: uuid.UUID,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    payload: CompleteUploadRequest | None = None,
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> CompleteUploadResponse:
    ctx = _tenant(x_org_id, x_site_id, x_actor)
    settings: Settings = request.app.state.settings
    session_factory = request.app.state.session_factory
    storage = request.app.state.storage

    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        if asset is None or asset.deleted_at is not None or asset.org_id != ctx.org_id:
            raise ApiError("asset_not_found", detail=str(asset_id))
        if asset.status == STATUS_READY:
            # 幂等：重复 complete 不重复探测
            return _asset_response(asset)
        if asset.status == STATUS_PROCESSING:
            response.status_code = 202
            return _asset_response(asset)
        if asset.status == STATUS_FAILED:
            raise ApiError("asset_not_uploading", detail=f"当前状态 {asset.status}")

        try:
            head_size, head_type = storage.head(asset.storage_key)
        except ObjectMissing as exc:
            _mark_failed_and_raise(session, asset, "storage_object_missing", str(exc))
        except StorageError as exc:
            raise ApiError("storage_unavailable", detail=str(exc)) from exc

        if head_size <= 0:
            _mark_failed_and_raise(session, asset, "invalid_size_bytes", "对象大小为 0")
        if head_size > settings.max_upload_bytes:
            _mark_failed_and_raise(
                session,
                asset,
                "file_too_large",
                f"实际 {head_size} 字节，上限 {settings.max_upload_bytes} 字节",
            )
        if head_type:
            actual_type = head_type.split(";")[0].strip().lower()
            if actual_type not in ALLOWED_MIME_TYPES or actual_type != asset.mime_type:
                _mark_failed_and_raise(
                    session,
                    asset,
                    "mime_mismatch",
                    f"对象 Content-Type={actual_type}，登记 {asset.mime_type}",
                )

        fd, local_path = tempfile.mkstemp(
            prefix="audio-upload-", suffix=".bin", dir=settings.probe_work_dir
        )
        os.close(fd)
        try:
            sha256, actual_size = storage.download_to_file(
                asset.storage_key, local_path, settings.max_upload_bytes
            )
        except ObjectTooLarge as exc:
            os.unlink(local_path)
            _mark_failed_and_raise(session, asset, "file_too_large", str(exc))
        except ObjectMissing as exc:
            os.unlink(local_path)
            _mark_failed_and_raise(session, asset, "storage_object_missing", str(exc))
        except StorageError as exc:
            os.unlink(local_path)
            raise ApiError("storage_unavailable", detail=str(exc)) from exc

        if payload and payload.checksum_sha256 and payload.checksum_sha256 != sha256:
            os.unlink(local_path)
            _mark_failed_and_raise(
                session,
                asset,
                "sha256_mismatch",
                f"声明 {payload.checksum_sha256}，实际 {sha256}",
            )

        existing = (
            session.query(AudioAsset)
            .filter(
                AudioAsset.org_id == ctx.org_id,
                AudioAsset.sha256 == sha256,
                AudioAsset.id != asset.id,
                AudioAsset.status == STATUS_READY,
                AudioAsset.deleted_at.is_(None),
            )
            .first()
        )
        if existing is not None:
            # 本次上传不会成为资产：清掉对象与临时行，只留已有记录
            _delete_quietly(storage, asset.storage_key)
            session.delete(asset)
            session.commit()
            os.unlink(local_path)
            return _asset_response(existing, deduplicated=True)

        asset.sha256 = sha256
        asset.size_bytes = actual_size
        asset.status = STATUS_PROCESSING
        asset.failure_reason = None
        asset.updated_at = datetime.now(timezone.utc)
        try:
            session.commit()
        except IntegrityError:
            # 唯一索引兜底：另一个并发请求刚把同一 sha256 的资产写成了 ready
            session.rollback()
            existing = (
                session.query(AudioAsset)
                .filter(
                    AudioAsset.org_id == ctx.org_id,
                    AudioAsset.sha256 == sha256,
                    AudioAsset.id != asset.id,
                    AudioAsset.status == STATUS_READY,
                    AudioAsset.deleted_at.is_(None),
                )
                .first()
            )
            session.expunge_all()
            if existing is not None:
                stale = session.get(AudioAsset, asset_id)
                if stale is not None:
                    _delete_quietly(storage, stale.storage_key)
                    session.delete(stale)
                    session.commit()
                os.unlink(local_path)
                return _asset_response(existing, deduplicated=True)
            raise

        background.add_task(_cleanup_then_probe, session_factory, settings, asset.id, local_path)
        response.status_code = 202
        return _asset_response(asset)
    finally:
        session.close()


@router.get("/{asset_id}", response_model=AssetResponse)
def get_asset(
    asset_id: uuid.UUID,
    request: Request,
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> AssetResponse:
    ctx = _tenant(x_org_id, x_site_id, x_actor)
    session_factory = request.app.state.session_factory
    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        if asset is None or asset.deleted_at is not None or asset.org_id != ctx.org_id:
            raise ApiError("asset_not_found", detail=str(asset_id))
        return _asset_response(asset)
    finally:
        session.close()
