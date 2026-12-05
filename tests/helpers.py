"""测试辅助函数。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx

from tests.conftest import API, FFPROBE, TENANT_HEADERS

ALLOWED_MIME = "audio/mpeg"


def request_upload_url(
    client,
    path: Path,
    *,
    headers: dict[str, str] | None = None,
    mime_type: str = ALLOWED_MIME,
    filename: str | None = None,
    size_bytes: int | None = None,
):
    payload = {
        "original_filename": filename or path.name,
        "mime_type": mime_type,
        "size_bytes": size_bytes if size_bytes is not None else path.stat().st_size,
    }
    return client.post(
        f"{API}/upload-url",
        json=payload,
        headers=TENANT_HEADERS if headers is None else headers,
    )


def put_presigned(upload_url: str, data: bytes, *, mime_type: str = ALLOWED_MIME):
    # trust_env=False：本机可能配置了 HTTP(S)_PROXY，打 127.0.0.1 时要绕过
    return httpx.put(
        upload_url,
        content=data,
        headers={"Content-Type": mime_type},
        timeout=30.0,
        trust_env=False,
    )


def upload_and_complete(
    client,
    path: Path,
    *,
    headers: dict[str, str] | None = None,
    mime_type: str = ALLOWED_MIME,
    payload: dict | None = None,
):
    """走完整流程：申请预签名 → PUT 到对象存储桩 → complete。返回 (info, complete_resp)。"""
    headers = TENANT_HEADERS if headers is None else headers
    resp = request_upload_url(client, path, headers=headers, mime_type=mime_type)
    assert resp.status_code == 200, resp.text
    info = resp.json()
    put = put_presigned(info["upload_url"], path.read_bytes(), mime_type=mime_type)
    assert put.status_code == 200, put.text
    complete = client.post(
        f"{API}/{info['asset_id']}/complete", json=payload or {}, headers=headers
    )
    return info, complete


def direct_ffprobe_duration(path: Path) -> float:
    """独立调用 ffprobe，完全绕开 app/ffprobe.py，用于和入库时长做对照。"""
    proc = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return float(json.loads(proc.stdout)["format"]["duration"])


def direct_ffprobe_audio_meta(path: Path) -> dict:
    proc = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)
