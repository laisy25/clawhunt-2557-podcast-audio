"""真实 S3 兼容存储集成测试（MinIO / LocalStack 通用入口）。

同一份用例既跑客户侧的 MinIO，也跑 CI 里的 LocalStack S3：区别只在环境变量。

    export S3_ENDPOINT_URL=http://127.0.0.1:9000   # MinIO
    export S3_BUCKET=podcast-audio
    export S3_ACCESS_KEY_ID=...   export S3_SECRET_ACCESS_KEY=...
    python -m pytest tests/test_minio_integration.py

未设置 S3_ENDPOINT_URL 时整组跳过（本地无 Docker 也能交付完整套件）。

说明：MinIO 官方镜像在 2026 已不再公开分发（docker.io/minio/minio 不存在、
dl.min.io 返回 410），CI 因此用 LocalStack 的 S3 实现跑同一组用例；
客户内网若有 MinIO 镜像仓库，把 S3_ENDPOINT_URL 指过去即可，代码与用例不变。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import create_all, make_engine, make_session_factory
from app.main import create_app
from app.storage import S3Storage
from tests.conftest import TENANT_HEADERS
from tests.helpers import direct_ffprobe_duration, upload_and_complete

ENDPOINT = os.environ.get("S3_ENDPOINT_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not ENDPOINT, reason="未设置 S3_ENDPOINT_URL，跳过真实 S3 兼容存储集成测试"
)

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


@pytest.fixture(scope="module")
def s3_settings(tmp_path_factory) -> Settings:
    work_dir = tmp_path_factory.mktemp("s3-probe")
    db_path = tmp_path_factory.mktemp("s3-db") / "s3.db"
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
def s3_client(s3_settings: Settings):
    engine = make_engine(s3_settings.database_url)
    create_all(engine)
    session_factory = make_session_factory(engine)
    app = create_app(s3_settings, session_factory=session_factory, storage=S3Storage(s3_settings))
    with TestClient(app) as client:
        yield client
    engine.dispose()


@pytest.fixture(scope="module")
def s3_audio(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("s3-audio") / "s3-endpoint-check.mp3"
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


def test_presigned_put_and_complete_against_s3_endpoint(s3_client, s3_audio):
    info, complete = upload_and_complete(s3_client, s3_audio)
    assert complete.status_code == 202, complete.text
    body = s3_client.get(
        f"/api/admin/podcast/audio-assets/{info['asset_id']}", headers=TENANT_HEADERS
    ).json()
    assert body["status"] == "ready", body
    assert abs(float(body["duration_sec"]) - direct_ffprobe_duration(s3_audio)) <= 1.0
    assert body["sample_rate"] == 44100


def test_s3_endpoint_dedup_single_row(s3_client, s3_audio):
    # 第一次可能本身就去重命中（同模块前一条用例已传过同一文件），
    # 因此以 complete 返回的资产 ID 为准，不依赖 upload-url 生成的新 ID。
    first = upload_and_complete(s3_client, s3_audio)[1]
    assert first.status_code in {200, 202}, first.text
    survivor_id = first.json()["id"]

    second = upload_and_complete(s3_client, s3_audio)[1]
    assert second.status_code == 200
    assert second.json()["id"] == survivor_id
    assert second.json()["deduplicated"] is True
