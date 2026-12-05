"""Alembic 迁移在 SQLite 上的结构/约束验证（PostgreSQL 见 test_pg_integration.py）。"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.models import AudioAsset

ROOT = Path(__file__).resolve().parents[1]


def _config(url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture()
def migrated_engine(tmp_path):
    db_path = tmp_path / "migration.db"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    command.upgrade(_config(url), "head")
    engine = create_engine(url, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


def test_upgrade_creates_all_columns(migrated_engine):
    inspector = inspect(migrated_engine)
    assert "audio_assets" in inspector.get_table_names()
    columns = {col["name"] for col in inspector.get_columns("audio_assets")}
    assert columns == {
        "id",
        "org_id",
        "site_id",
        "storage_key",
        "original_filename",
        "mime_type",
        "size_bytes",
        "duration_sec",
        "bitrate_kbps",
        "sample_rate",
        "sha256",
        "status",
        "failure_reason",
        "created_at",
        "created_by",
        "updated_at",
        "deleted_at",
    }


def test_upgrade_creates_dedup_index(migrated_engine):
    indexes = {idx["name"] for idx in inspect(migrated_engine).get_indexes("audio_assets")}
    assert "uq_audio_assets_org_sha256" in indexes
    assert "uq_audio_assets_storage_key" in indexes


def test_check_constraints_reject_invalid_status(migrated_engine):
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False, future=True)
    session = factory()
    try:
        session.add(
            AudioAsset(
                org_id=uuid.uuid4(),
                site_id=uuid.uuid4(),
                storage_key="k/1.mp3",
                original_filename="1.mp3",
                mime_type="audio/mpeg",
                size_bytes=10,
                status="bogus",
                created_by="tester",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
    finally:
        session.rollback()
        session.close()


def test_check_constraints_reject_disallowed_mime(migrated_engine):
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False, future=True)
    session = factory()
    try:
        session.add(
            AudioAsset(
                org_id=uuid.uuid4(),
                site_id=uuid.uuid4(),
                storage_key="k/2.mp3",
                original_filename="2.mp3",
                mime_type="audio/wav",
                size_bytes=10,
                status="uploading",
                created_by="tester",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
    finally:
        session.rollback()
        session.close()


def test_unique_ready_sha256_index(migrated_engine):
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False, future=True)
    org_id = uuid.uuid4()
    sha = "a" * 64

    def _row(key: str, status: str) -> AudioAsset:
        return AudioAsset(
            org_id=org_id,
            site_id=uuid.uuid4(),
            storage_key=key,
            original_filename="x.mp3",
            mime_type="audio/mpeg",
            size_bytes=10,
            sha256=sha,
            status=status,
            created_by="tester",
        )

    session = factory()
    try:
        session.add(_row("k/3.mp3", "ready"))
        session.commit()
        session.add(_row("k/4.mp3", "ready"))
        with pytest.raises(IntegrityError):
            session.commit()
    finally:
        session.rollback()
        session.close()


def test_failed_rows_may_share_sha256(migrated_engine):
    """同一份坏文件重复上传允许各留一条 failed 记录，不被唯一索引误伤。"""
    factory = sessionmaker(bind=migrated_engine, expire_on_commit=False, future=True)
    org_id = uuid.uuid4()
    session = factory()
    try:
        for index in range(2):
            session.add(
                AudioAsset(
                    org_id=org_id,
                    site_id=uuid.uuid4(),
                    storage_key=f"k/bad-{index}.mp3",
                    original_filename="bad.mp3",
                    mime_type="audio/mpeg",
                    size_bytes=10,
                    sha256="b" * 64,
                    status="failed",
                    created_by="tester",
                )
            )
        session.commit()
        assert session.query(AudioAsset).count() == 2
    finally:
        session.close()


def test_downgrade_removes_table(tmp_path):
    db_path = tmp_path / "downgrade.db"
    url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    cfg = _config(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    engine = create_engine(url, future=True)
    try:
        assert "audio_assets" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()
