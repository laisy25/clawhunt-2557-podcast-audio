"""真实 PostgreSQL 16 集成测试。

设置 CLAWHUNT_PG_DSN（例如 postgresql+psycopg://audio:audio@127.0.0.1:55432/audio_test）
后才运行；未设置时整组跳过，默认测试套件仍可离线跑。
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.main import create_app
from app.models import AudioAsset
from app.storage import S3Storage
from tests.conftest import ORG_ID, SITE_ID, TENANT_HEADERS
from tests.helpers import direct_ffprobe_duration, upload_and_complete

ROOT = Path(__file__).resolve().parents[1]
PG_DSN = os.environ.get("CLAWHUNT_PG_DSN", "").strip()

pytestmark = pytest.mark.skipif(
    not PG_DSN, reason="未设置 CLAWHUNT_PG_DSN，跳过真实 PostgreSQL 集成测试"
)


@pytest.fixture()
def pg_url():
    engine = create_engine(PG_DSN, future=True)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS audio_assets"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    engine.dispose()
    return PG_DSN


@pytest.fixture()
def migrated(pg_url):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    engine = create_engine(pg_url, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


def test_migration_creates_table_and_indexes_on_postgres(migrated):
    inspector = inspect(migrated)
    assert "audio_assets" in inspector.get_table_names()
    with migrated.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "0001_audio_assets"
    indexes = {idx["name"] for idx in inspector.get_indexes("audio_assets")}
    assert "uq_audio_assets_org_sha256" in indexes


def test_unique_index_is_partial_on_ready(migrated):
    factory = sessionmaker(bind=migrated, expire_on_commit=False, future=True)
    org = uuid.uuid4()
    sha = "d" * 64

    def row(key: str) -> AudioAsset:
        return AudioAsset(
            org_id=org,
            site_id=uuid.uuid4(),
            storage_key=key,
            original_filename="x.mp3",
            mime_type="audio/mpeg",
            size_bytes=10,
            sha256=sha,
            status="ready",
            created_by="tester",
        )

    session = factory()
    try:
        session.add(row("pg/1.mp3"))
        session.commit()
        session.add(row("pg/2.mp3"))
        with pytest.raises(IntegrityError):
            session.commit()
    finally:
        session.rollback()
        session.close()


def test_full_upload_flow_on_postgres(migrated, settings, s3_stub, audio_3min):
    session_factory = sessionmaker(bind=migrated, expire_on_commit=False, future=True)
    app = create_app(settings, session_factory=session_factory, storage=S3Storage(settings))
    with TestClient(app) as client:
        first_info, first = upload_and_complete(client, audio_3min)
        assert first.status_code == 202, first.text
        body = client.get(
            f"/api/admin/podcast/audio-assets/{first_info['asset_id']}", headers=TENANT_HEADERS
        ).json()
        assert body["status"] == "ready"
        assert abs(float(body["duration_sec"]) - direct_ffprobe_duration(audio_3min)) <= 1.0

        second_info, second = upload_and_complete(client, audio_3min)
        assert second.status_code == 200
        assert second.json()["id"] == first_info["asset_id"]
        assert second.json()["deduplicated"] is True

    session = session_factory()
    try:
        assert session.query(AudioAsset).count() == 1
        asset = session.query(AudioAsset).one()
        assert asset.org_id == ORG_ID
        assert asset.site_id == SITE_ID
        assert asset.sha256 == body["sha256"]
        assert float(asset.duration_sec) > 179
    finally:
        session.close()
