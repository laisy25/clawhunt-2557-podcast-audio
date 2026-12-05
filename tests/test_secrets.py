"""验收 4：代码中无硬编码密钥 / endpoint / 桶名。

既做源码正则体检，也检查配置对象在缺少环境变量时是否真的拒绝启动。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import REQUIRED_ENV, ConfigurationError, Settings

ROOT = Path(__file__).resolve().parents[1]

CREDENTIAL_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ASIA[0-9A-Z]{16}"),
    re.compile(r"(?i)aws_secret_access_key\s*=\s*['\"][^'\"]{8,}"),
    re.compile(r"(?i)secret[_-]?key\s*[:=]\s*['\"][^'\"]{8,}"),
    re.compile(r"(?i)access[_-]?key[_-]?id\s*[:=]\s*['\"][^'\"]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)

URL_PATTERN = re.compile(r"https?://[^\s'\"<>)]+")


def _iter_source_files():
    for folder in ("app", "migrations"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            yield path


def test_no_credential_literals_in_source():
    hits = []
    for path in _iter_source_files():
        text = path.read_text(encoding="utf-8")
        for pattern in CREDENTIAL_PATTERNS:
            for match in pattern.finditer(text):
                hits.append(f"{path.relative_to(ROOT)}: {match.group(0)[:24]}…")
    assert hits == [], "源码中出现疑似硬编码凭据: " + "; ".join(hits)


def test_no_http_endpoint_in_application_source():
    hits = []
    for path in _iter_source_files():
        for match in URL_PATTERN.finditer(path.read_text(encoding="utf-8")):
            hits.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
    assert hits == [], "源码中出现硬编码 endpoint: " + "; ".join(hits)


def test_required_env_has_no_defaults():
    for key in REQUIRED_ENV:
        assert key in {"DATABASE_URL", "S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"}
    assert "S3_ENDPOINT_URL" in REQUIRED_ENV


def test_from_env_fails_when_anything_missing():
    with pytest.raises(ConfigurationError) as excinfo:
        Settings.from_env({})
    message = str(excinfo.value)
    for key in REQUIRED_ENV:
        assert key in message


@pytest.mark.parametrize("missing", REQUIRED_ENV)
def test_from_env_fails_when_one_missing(missing):
    env = {
        "DATABASE_URL": "postgresql+psycopg://app:pw@127.0.0.1:5432/app",
        "S3_ENDPOINT_URL": "http://127.0.0.1:9000",
        "S3_BUCKET": "bucket-from-env",
        "S3_ACCESS_KEY_ID": "key-from-env",
        "S3_SECRET_ACCESS_KEY": "secret-from-env",
    }
    env.pop(missing)
    with pytest.raises(ConfigurationError):
        Settings.from_env(env)


def test_from_env_reads_everything_from_env():
    env = {
        "DATABASE_URL": "postgresql+psycopg://app:pw@127.0.0.1:5432/app",
        "S3_ENDPOINT_URL": "http://127.0.0.1:9000",
        "S3_BUCKET": "bucket-from-env",
        "S3_ACCESS_KEY_ID": "key-from-env",
        "S3_SECRET_ACCESS_KEY": "secret-from-env",
        "MAX_UPLOAD_BYTES": "1048576",
        "FFPROBE_BIN": "ffprobe",
    }
    settings = Settings.from_env(env)
    assert settings.s3_endpoint_url == "http://127.0.0.1:9000"
    assert settings.s3_bucket == "bucket-from-env"
    assert settings.s3_access_key_id == "key-from-env"
    assert settings.s3_secret_access_key == "secret-from-env"
    assert settings.max_upload_bytes == 1048576


def test_env_example_contains_only_placeholders():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for pattern in CREDENTIAL_PATTERNS:
        assert not pattern.search(env_example), f".env.example 含真实凭据: {pattern.pattern}"
    assert "REPLACE_ME" in env_example or "CHANGE_ME" in env_example


def test_docker_compose_takes_secrets_from_environment():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for pattern in CREDENTIAL_PATTERNS:
        assert not pattern.search(compose), f"docker-compose.yml 含真实凭据: {pattern.pattern}"
    assert "${S3_ACCESS_KEY_ID" in compose or "${MINIO_ROOT_USER" in compose
    assert "${S3_SECRET_ACCESS_KEY" in compose or "${MINIO_ROOT_PASSWORD" in compose
