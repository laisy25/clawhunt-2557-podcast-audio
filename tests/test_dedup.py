"""验收 3：同一文件上传两次，audio_assets 只有一条记录，且直接返回已有资产 ID。"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import AudioAsset
from app.storage import S3Storage
from tests.conftest import API, OTHER_TENANT_HEADERS, TENANT_HEADERS
from tests.helpers import put_presigned, request_upload_url, upload_and_complete


def _count(session_factory, **filters) -> int:
    session = session_factory()
    try:
        query = session.query(AudioAsset)
        for key, value in filters.items():
            query = query.filter(getattr(AudioAsset, key) == value)
        return query.count()
    finally:
        session.close()


def test_same_file_twice_keeps_single_row(client, audio_3min, session_factory, s3_stub):
    first_info, first = upload_and_complete(client, audio_3min)
    assert first.status_code == 202

    second_info, second = upload_and_complete(client, audio_3min)
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["deduplicated"] is True
    assert body["id"] == first_info["asset_id"]
    assert body["status"] == "ready"

    assert _count(session_factory) == 1
    # 第二份对象已经从存储里清掉，不留孤儿文件
    assert second_info["storage_key"] not in s3_stub.objects


def test_dedup_returns_ready_metadata_of_existing_asset(client, audio_3min):
    first_info, _ = upload_and_complete(client, audio_3min)
    original = client.get(f"{API}/{first_info['asset_id']}", headers=TENANT_HEADERS).json()

    _, second = upload_and_complete(client, audio_3min)
    body = second.json()
    assert body["duration_sec"] == original["duration_sec"]
    assert body["sha256"] == original["sha256"]
    assert body["size_bytes"] == original["size_bytes"]


def test_same_bytes_in_different_org_creates_two_rows(
    client, audio_short, session_factory
):
    upload_and_complete(client, audio_short, headers=TENANT_HEADERS)
    _, other = upload_and_complete(client, audio_short, headers=OTHER_TENANT_HEADERS)
    assert other.status_code == 202
    assert other.json()["deduplicated"] is False
    assert _count(session_factory) == 2


def test_failed_asset_does_not_block_real_upload(client, audio_short, session_factory, tmp_path):
    """先传一份坏文件（走完 sha256 但探测失败），再传正常文件应各自留住记录。"""
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"\x00" * 8192)
    info, complete = upload_and_complete(client, broken)
    assert complete.status_code == 202
    assert client.get(f"{API}/{info['asset_id']}", headers=TENANT_HEADERS).json()["status"] == "failed"

    _, good = upload_and_complete(client, audio_short)
    assert good.status_code == 202
    statuses = {
        row.status
        for row in _all_rows(session_factory)
    }
    assert statuses == {"failed", "ready"}
    assert _count(session_factory) == 2


def _all_rows(session_factory):
    session = session_factory()
    try:
        return session.query(AudioAsset).all()
    finally:
        session.close()


def test_third_upload_still_single_ready_row(client, audio_short, session_factory):
    for _ in range(3):
        upload_and_complete(client, audio_short)
    ready = _count(session_factory, status="ready")
    assert ready == 1
    assert _count(session_factory) == 1


def test_dedup_respects_pre_existing_row(client, audio_short, session_factory):
    """已有 ready 行时，complete 的查询分支直接命中，不新建记录。"""
    first_info, _ = upload_and_complete(client, audio_short)
    original_id = first_info["asset_id"]

    info = request_upload_url(client, audio_short).json()
    put_presigned(info["upload_url"], audio_short.read_bytes())
    resp = client.post(f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["id"] == original_id
    assert _count(session_factory) == 1


def test_storage_cleanup_after_dedup(client, audio_short, s3_stub):
    upload_and_complete(client, audio_short)
    second_info, _ = upload_and_complete(client, audio_short)
    assert second_info["storage_key"] not in s3_stub.objects
