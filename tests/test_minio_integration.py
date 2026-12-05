"""真实 MinIO（S3 兼容）集成测试。

前置：按 README 的 docker-compose 起 MinIO，然后：
    export S3_ENDPOINT_URL=http://127.0.0.1:9000
    export S3_BUCKET=podcast-audio
    export S3_ACCESS_KEY_ID=...   export S3_SECRET_ACCESS_KEY=...
    pytest tests/test_minio_integration.py
未设置 S3_ENDPOINT_URL 时整组跳过（本地没有 Docker 也能交付完整套件）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import create_all, make_engine, make_session_factory
from app.main import create_app
from app.storage import S3Storage
from tests.conftest import TENANT_HEADERS
from tests.helpers import direct_ffprobe_duration, upload_and_complete

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = os.environ.get("S3_ENDPOINT_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not ENDPOINT, reason="未设置 S3_ENDPOINT_URL，跳过真实 MinIO 集成测试"
)

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


@pytest.fixture(scope="module")
def minio_settings(tmp_path_factory) -> Settings:
    work_dir = tmp_path_factory.mktemp("minio-probe")
    db_path = tmp_path_factory.mktemp("minio-db") / "minio.db"
    return Settings(
        database_url=f"sqlite+pysqlite:///{db_path.as_posix()}",
        s3_endpoint_url=ENDPOINT,
        s3_bucket=os.environ["S3_BUCKET"],
        s3_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
        s3_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        s3_region=os.environ.get("S3_REGION", "us-east-1"),
        probe_work_dir=str(work_dir),
    )


@pytest.fixture(scope="module")
def minio_client(minio_settings: Settings):
    engine = make_engine(minio_settings.database_url)
    create_all(engine)
    session_factory = make_session_factory(engine)
    app = create_app(
        minio_settings, session_factory=session_factory, storage=S3Storage(minio_settings)
    )
    with TestClient(app) as client:
        yield client
    engine.dispose()


@pytest.fixture(scope="module")
def minio_audio(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("minio-audio") / "minio-check.mp3"
    subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=20",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_presigned_put_and_complete_against_minio(minio_client, minio_audio):
    info, complete = upload_and_complete(minio_client, minio_audio)
    assert complete.status_code == 202, complete.text
    body = minio_client.get(
        f"/api/admin/podcast/audio-assets/{info['asset_id']}", headers=TENANT_HEADERS
    ).json()
    assert body["status"] == "ready", body
    assert abs(float(body["duration_sec"]) - direct_ffprobe_duration(minio_audio)) <= 1.0
    assert body["sample_rate"] == 44100


def test_minio_dedup_single_row(minio_client, minio_audio):
    first_info, _ = upload_and_complete(minio_client, minio_audio)
    _, second = upload_and_complete(minio_client, minio_audio)
    assert second.status_code == 200
    assert second.json()["id"] == first_info["asset_id"]
    assert second.json()["deduplicated"] is True
