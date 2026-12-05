"""补跑机制：卡在 processing 的资产能被 reaper 重新探测。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.models import AudioAsset
from app.storage import S3Storage
from app.tasks import probe_from_storage, reap_stale
from tests.conftest import ORG_ID, SITE_ID


def _insert_processing_asset(
    session_factory, s3_stub, key: str, data: bytes, *, aged_minutes: int, upload: bool = True
):
    session = session_factory()
    try:
        asset = AudioAsset(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            storage_key=key,
            original_filename="stuck.mp3",
            mime_type="audio/mpeg",
            size_bytes=max(len(data), 1024),
            sha256="c" * 64,
            status="processing",
            created_by="tester",
            created_at=datetime.now(timezone.utc) - timedelta(minutes=aged_minutes),
            updated_at=datetime.now(timezone.utc) - timedelta(minutes=aged_minutes),
        )
        session.add(asset)
        session.commit()
        asset_id = asset.id
    finally:
        session.close()
    if upload:
        s3_stub.put_object(key, data)
    return asset_id

def test_reap_stale_reprocesses_old_processing_rows(
    session_factory, settings, s3_stub, audio_short
):
    key = "podcast/audio/stuck/old.mp3"
    asset_id = _insert_processing_asset(
        session_factory, s3_stub, key, audio_short.read_bytes(), aged_minutes=45
    )

    processed = reap_stale(session_factory, S3Storage(settings), settings, stale_minutes=30)
    assert processed == 1

    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        assert asset.status == "ready"
        assert float(asset.duration_sec) > 4.0
        assert asset.sample_rate == 44100
    finally:
        session.close()


def test_reap_stale_skips_fresh_rows(session_factory, settings, s3_stub, audio_short):
    key = "podcast/audio/stuck/fresh.mp3"
    _insert_processing_asset(
        session_factory, s3_stub, key, audio_short.read_bytes(), aged_minutes=1
    )
    processed = reap_stale(session_factory, S3Storage(settings), settings, stale_minutes=30)
    assert processed == 0


def test_probe_from_storage_marks_missing_object_failed(session_factory, settings, s3_stub):
    key = "podcast/audio/stuck/missing.mp3"
    asset_id = _insert_processing_asset(
        session_factory, s3_stub, key, b"", aged_minutes=45, upload=False
    )
    asset = probe_from_storage(session_factory, S3Storage(settings), settings, asset_id)
    assert asset.status == "failed"
    assert asset.failure_reason.startswith("storage_object_missing")


def test_probe_from_storage_is_noop_for_ready(session_factory, settings, s3_stub, audio_short):
    key = "podcast/audio/stuck/ready.mp3"
    asset_id = _insert_processing_asset(
        session_factory, s3_stub, key, audio_short.read_bytes(), aged_minutes=5
    )
    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        asset.status = "ready"
        session.commit()
    finally:
        session.close()

    result = probe_from_storage(session_factory, S3Storage(settings), settings, asset_id)
    assert result.status == "ready"
