"""complete 接口 + ffprobe 后台探测：时长精度、状态机、失败落库。"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import AudioAsset
from app.storage import S3Storage
from tests.conftest import API, TENANT_HEADERS
from tests.helpers import (
    direct_ffprobe_audio_meta,
    direct_ffprobe_duration,
    put_presigned,
    request_upload_url,
    upload_and_complete,
)


def _asset(client, asset_id: str) -> dict:
    resp = client.get(f"{API}/{asset_id}", headers=TENANT_HEADERS)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_three_minute_duration_matches_direct_ffprobe(client, audio_3min):
    """验收 1：3 分钟音频，入库 duration_sec 与 ffprobe 直接输出误差 ≤ 1 秒。"""
    info, complete = upload_and_complete(client, audio_3min)
    assert complete.status_code == 202, complete.text

    body = _asset(client, info["asset_id"])
    assert body["status"] == "ready"
    direct = direct_ffprobe_duration(audio_3min)
    assert abs(float(body["duration_sec"]) - direct) <= 1.0
    # 同时确认确实是 3 分钟级别，避免空文件碰巧通过
    assert 179.0 <= float(body["duration_sec"]) <= 181.0


def test_probe_fills_bitrate_and_sample_rate(client, audio_3min):
    info, _ = upload_and_complete(client, audio_3min)
    body = _asset(client, info["asset_id"])
    meta = direct_ffprobe_audio_meta(audio_3min)
    stream = next(s for s in meta["streams"] if s["codec_type"] == "audio")
    assert body["sample_rate"] == int(stream["sample_rate"]) == 44100
    assert body["bitrate_kbps"] is not None
    expected_kbps = int(meta["format"]["bit_rate"]) / 1000
    assert abs(body["bitrate_kbps"] - expected_kbps) <= 2


def test_sha256_matches_file_digest(client, audio_3min):
    info, _ = upload_and_complete(client, audio_3min)
    body = _asset(client, info["asset_id"])
    expected = hashlib.sha256(audio_3min.read_bytes()).hexdigest()
    assert body["sha256"] == expected
    assert body["size_bytes"] == audio_3min.stat().st_size


def test_complete_is_idempotent(client, audio_short):
    info, first = upload_and_complete(client, audio_short)
    assert first.status_code == 202
    ready = _asset(client, info["asset_id"])
    second = client.post(
        f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS
    )
    assert second.status_code == 200
    again = _asset(client, info["asset_id"])
    assert again["status"] == "ready"
    assert again["duration_sec"] == ready["duration_sec"]
    assert again["updated_at"] == ready["updated_at"]


def test_complete_unknown_asset_returns_404(client):
    resp = client.post(
        f"{API}/{uuid.uuid4()}/complete", json={}, headers=TENANT_HEADERS
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "asset_not_found"


def test_complete_without_uploaded_object_marks_failed(client, audio_short, session_factory):
    info = request_upload_url(client, audio_short).json()
    resp = client.post(
        f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "storage_object_missing"

    session = session_factory()
    try:
        asset = session.get(AudioAsset, uuid.UUID(info["asset_id"]))
        assert asset.status == "failed"
        assert asset.failure_reason.startswith("storage_object_missing")
    finally:
        session.close()


def test_complete_rejects_content_type_mismatch(client, audio_short, session_factory):
    info = request_upload_url(client, audio_short).json()
    put_presigned(
        info["upload_url"], audio_short.read_bytes(), mime_type="application/octet-stream"
    )
    resp = client.post(
        f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "mime_mismatch"

    session = session_factory()
    try:
        asset = session.get(AudioAsset, uuid.UUID(info["asset_id"]))
        assert asset.status == "failed"
        assert "mime_mismatch" in asset.failure_reason
    finally:
        session.close()


def test_complete_after_failure_is_rejected(client, audio_short):
    info = request_upload_url(client, audio_short).json()
    client.post(f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS)
    again = client.post(
        f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "asset_not_uploading"


def test_declared_checksum_mismatch_returns_422(client, audio_short):
    info, complete = upload_and_complete(
        client, audio_short, payload={"checksum_sha256": "0" * 64}
    )
    assert complete.status_code == 422
    assert complete.json()["error"]["code"] == "sha256_mismatch"


def test_declared_checksum_match_passes(client, audio_short):
    digest = hashlib.sha256(audio_short.read_bytes()).hexdigest()
    info, complete = upload_and_complete(
        client, audio_short, payload={"checksum_sha256": digest}
    )
    assert complete.status_code == 202
    assert _asset(client, info["asset_id"])["sha256"] == digest


def test_actual_object_over_limit_marks_failed(settings, session_factory, audio_short):
    """声明值合规但对象实际超限：complete 在流式下载时拦住并置 failed。"""
    tight = replace(settings, max_upload_bytes=2048)
    app = create_app(tight, session_factory=session_factory, storage=S3Storage(tight))
    with TestClient(app) as c:
        info = request_upload_url(c, audio_short, size_bytes=1024).json()
        assert info["asset_id"]
        put_presigned(info["upload_url"], audio_short.read_bytes())
        resp = c.post(f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS)
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "file_too_large"

        session = session_factory()
        try:
            asset = session.get(AudioAsset, uuid.UUID(info["asset_id"]))
            assert asset.status == "failed"
            assert asset.failure_reason.startswith("file_too_large")
        finally:
            session.close()


def test_probe_failure_is_recorded_as_failed(settings, session_factory, tmp_path):
    """ffprobe 二进制缺失时，后台任务必须把资产置 failed 并写 failure_reason。"""
    broken = replace(
        settings,
        ffprobe_bin="ffprobe-not-installed-on-this-host",
        probe_work_dir=str(tmp_path),
    )
    app = create_app(broken, session_factory=session_factory, storage=S3Storage(broken))
    with TestClient(app) as c:
        source = tmp_path / "fake-audio.mp3"
        source.write_bytes(b"\xff\xfb\x90\x00" * 4096)  # 允许的 MIME，但不是真音频
        info = request_upload_url(c, source).json()
        put_presigned(info["upload_url"], source.read_bytes())
        complete = c.post(f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS)
        assert complete.status_code == 202
        body = _asset(c, info["asset_id"])
        assert body["status"] == "failed"
        assert "ffprobe" in body["failure_reason"]


def test_get_asset_is_org_scoped(client, audio_short, session_factory):
    info, _ = upload_and_complete(client, audio_short)
    other = client.get(
        f"{API}/{info['asset_id']}",
        headers={"X-Org-Id": "99999999-9999-4999-8999-999999999999", "X-Site-Id": "22222222-2222-4222-8222-222222222222", "X-Actor": "x"},
    )
    assert other.status_code == 404


def test_soft_deleted_asset_is_not_visible(client, audio_short, session_factory):
    info, _ = upload_and_complete(client, audio_short)
    from datetime import datetime, timezone

    session = session_factory()
    try:
        asset = session.get(AudioAsset, uuid.UUID(info["asset_id"]))
        asset.deleted_at = datetime.now(timezone.utc)
        session.commit()
    finally:
        session.close()
    resp = client.get(f"{API}/{info['asset_id']}", headers=TENANT_HEADERS)
    assert resp.status_code == 404


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}
