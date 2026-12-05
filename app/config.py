"""运行时配置。

所有连接信息（数据库、对象存储 endpoint / 桶名 / 密钥）只从环境变量读取；
本文件不提供任何 endpoint、密钥或桶名的默认值，缺少必需变量时直接抛
ConfigurationError，让进程在启动阶段失败，而不是带着默认值跑起来。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# 允许的音频 MIME（本单验收第 2 条）
ALLOWED_MIME_TYPES: tuple[str, ...] = ("audio/mpeg", "audio/mp4", "audio/x-m4a")

# 300MB 上限，可用环境变量收紧/放宽（默认值与工单一致）
DEFAULT_MAX_UPLOAD_BYTES = 300 * 1024 * 1024

# 预签名地址有效期 15 分钟，工单硬性要求
DEFAULT_UPLOAD_URL_TTL_SECONDS = 900

# 这些变量没有默认值，缺一个就不启动
REQUIRED_ENV: tuple[str, ...] = (
    "DATABASE_URL",
    "S3_ENDPOINT_URL",
    "S3_BUCKET",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
)


class ConfigurationError(RuntimeError):
    """必需环境变量缺失或取值非法。"""


def _read_int(env: dict[str, str], key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:  # pragma: no cover - 启动期防御
        raise ConfigurationError(f"{key} 必须是整数，当前为 {raw!r}") from exc
    if value <= 0:
        raise ConfigurationError(f"{key} 必须大于 0，当前为 {value}")
    return value


def _read_float(env: dict[str, str], key: str, default: float) -> float:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:  # pragma: no cover - 启动期防御
        raise ConfigurationError(f"{key} 必须是数字，当前为 {raw!r}") from exc
    if value <= 0:
        raise ConfigurationError(f"{key} 必须大于 0，当前为 {value}")
    return value


def _read_bool(env: dict[str, str], key: str, default: bool) -> bool:
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{key} 必须是布尔值，当前为 {raw!r}")


@dataclass(frozen=True)
class Settings:
    """不可变配置对象，进程内只构造一次，测试可直接构造覆盖。"""

    database_url: str
    s3_endpoint_url: str
    s3_bucket: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_region: str = "us-east-1"
    s3_addressing_style: str = "path"
    s3_verify_tls: bool = True
    s3_presign_ttl_seconds: int = DEFAULT_UPLOAD_URL_TTL_SECONDS
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    ffprobe_bin: str = "ffprobe"
    ffprobe_timeout_seconds: float = 30.0
    probe_work_dir: str | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if environ is None else dict(environ)
        missing = [key for key in REQUIRED_ENV if not (env.get(key) or "").strip()]
        if missing:
            raise ConfigurationError("缺少必需环境变量: " + ", ".join(missing))

        bucket = env["S3_BUCKET"].strip()
        if "/" in bucket:
            raise ConfigurationError("S3_BUCKET 不能包含 '/'")

        addressing = (env.get("S3_ADDRESSING_STYLE") or "path").strip().lower()
        if addressing not in {"path", "virtual"}:
            raise ConfigurationError("S3_ADDRESSING_STYLE 只能是 path 或 virtual")

        return cls(
            database_url=env["DATABASE_URL"].strip(),
            s3_endpoint_url=env["S3_ENDPOINT_URL"].strip(),
            s3_bucket=bucket,
            s3_access_key_id=env["S3_ACCESS_KEY_ID"].strip(),
            s3_secret_access_key=env["S3_SECRET_ACCESS_KEY"].strip(),
            s3_region=(env.get("S3_REGION") or "us-east-1").strip(),
            s3_addressing_style=addressing,
            s3_verify_tls=_read_bool(env, "S3_VERIFY_TLS", True),
            s3_presign_ttl_seconds=_read_int(env, "S3_PRESIGN_TTL_SECONDS", DEFAULT_UPLOAD_URL_TTL_SECONDS),
            max_upload_bytes=_read_int(env, "MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES),
            ffprobe_bin=(env.get("FFPROBE_BIN") or "ffprobe").strip(),
            ffprobe_timeout_seconds=_read_float(env, "FFPROBE_TIMEOUT_SECONDS", 30.0),
            probe_work_dir=(env.get("PROBE_WORK_DIR") or "").strip() or None,
        )
