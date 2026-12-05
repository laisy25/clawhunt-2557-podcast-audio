"""并发窗口：后台任务把资产置 ready 时与已有 ready 行冲突，必须回查而不是抛错。"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.models import AudioAsset
from app.tasks import probe_local_file
from tests.conftest import ORG_ID, SITE_ID


def _make_asset(session_factory, *, storage_key: str, status: str, sha256: str | None):
    session = session_factory()
    try:
        asset = AudioAsset(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            storage_key=storage_key,
            original_filename="conflict.mp3",
            mime_type="audio/mpeg",
            size_bytes=1024,
            sha256=sha256,
            status=status,
            created_by="tester",
        )
        session.add(asset)
        session.commit()
        return asset.id
    finally:
        session.close()


def test_background_ready_conflict_falls_back_to_duplicate_of(
    session_factory, settings, audio_short, tmp_path
):
    sha = "e" * 64
    winner_id = _make_asset(
        session_factory, storage_key="podcast/audio/conflict/winner.mp3", status="ready", sha256=sha
    )
    loser_id = _make_asset(
        session_factory,
        storage_key="podcast/audio/conflict/loser.mp3",
        status="processing",
        sha256=sha,
    )

    # 直接把同一份音频当成本地临时文件交给后台任务：它会尝试把 loser 置 ready，
    # 命中部分唯一索引后必须降级为 failed 并写明 duplicate_of。
    local = tmp_path / "conflict.mp3"
    local.write_bytes(audio_short.read_bytes())

    result = probe_local_file(session_factory, settings, loser_id, str(local))
    assert result is not None

    session = session_factory()
    try:
        loser = session.get(AudioAsset, loser_id)
        winner = session.get(AudioAsset, winner_id)
        assert loser.status == "failed"
        assert loser.failure_reason == f"duplicate_of:{winner_id}"
        assert winner.status == "ready"
        ready_rows = (
            session.query(AudioAsset)
            .filter(AudioAsset.org_id == ORG_ID, AudioAsset.status == "ready")
            .count()
        )
        assert ready_rows == 1
    finally:
        session.close()


def test_probe_success_keeps_ready_when_no_duplicate(session_factory, settings, audio_short, tmp_path):
    asset_id = _make_asset(
        session_factory, storage_key="podcast/audio/conflict/solo.mp3", status="processing", sha256=None
    )
    local = tmp_path / "solo.mp3"
    local.write_bytes(audio_short.read_bytes())

    probe_local_file(session_factory, settings, asset_id, str(local))

    session = session_factory()
    try:
        asset = session.get(AudioAsset, asset_id)
        assert asset.status == "ready"
        assert asset.duration_sec is not None and float(asset.duration_sec) > 4.0
        assert isinstance(asset.duration_sec, Decimal)
    finally:
        session.close()
