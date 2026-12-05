"""pytest 公共夹具：SQLite 内存库 + S3 协议桩 + 真实 ffmpeg 生成的测试音频。

说明：全套用例默认不依赖 Docker；tests/test_pg_integration.py 与
tests/test_minio_integration.py 分别在提供 CLAWHUNT_PG_DSN / S3_ENDPOINT_URL 时才跑。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.db import create_all, make_engine, make_session_factory  # noqa: E402
from app.main import create_app  # noqa: E402
from app.storage import S3Storage  # noqa: E402
from tests.s3_stub import S3Stub  # noqa: E402

ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
OTHER_ORG_ID = uuid.UUID("33333333-3333-4333-8333-333333333333")

TENANT_HEADERS = {
    "X-Org-Id": str(ORG_ID),
    "X-Site-Id": str(SITE_ID),
    "X-Actor": "producer-a",
}
OTHER_TENANT_HEADERS = {
    "X-Org-Id": str(OTHER_ORG_ID),
    "X-Site-Id": str(SITE_ID),
    "X-Actor": "producer-b",
}

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

API = "/api/admin/podcast/audio-assets"


@pytest.fixture(scope="session")
def s3_stub() -> S3Stub:
    stub = S3Stub(bucket="podcast-test")
    try:
        yield stub
    finally:
        stub.close()


@pytest.fixture()
def settings(s3_stub: S3Stub, tmp_path: Path) -> Settings:
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        s3_endpoint_url=s3_stub.endpoint,
        s3_bucket=s3_stub.bucket,
        s3_access_key_id="stub-access-key",
        s3_secret_access_key="stub-secret-key",
        s3_region="us-east-1",
        ffprobe_bin=FFPROBE,
        ffprobe_timeout_seconds=20.0,
        probe_work_dir=str(tmp_path),
    )


@pytest.fixture()
def engine(settings: Settings) -> Engine:
    eng = make_engine(settings.database_url)
    create_all(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture()
def session_factory(engine: Engine) -> sessionmaker:
    return make_session_factory(engine)


@pytest.fixture()
def client(settings: Settings, session_factory: sessionmaker) -> TestClient:
    app = create_app(
        settings, session_factory=session_factory, storage=S3Storage(settings)
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def audio_3min(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """3 分钟虚构测试音频（正弦波，无人声、无版权内容）。"""
    path = tmp_path_factory.mktemp("audio") / "fictional-episode-3min.mp3"
    _encode(path, seconds=180)
    return path


@pytest.fixture(scope="session")
def audio_short(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("audio-short") / "fictional-clip-5s.mp3"
    _encode(path, seconds=5)
    return path


def _encode(path: Path, *, seconds: int, bitrate: str = "128k") -> Path:
    cmd = [
        FFMPEG,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=44100:duration={seconds}",
        "-c:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        str(path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return path
