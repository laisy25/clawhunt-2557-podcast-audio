"""真实 HTTP 冒烟：起在 uvicorn 上的服务 + 真实 ffprobe + S3 协议桩。

    python scripts/http_smoke.py --base http://127.0.0.1:8099

步骤：申请预签名 → PUT 上传 20 秒音频 → complete → 轮询 ready →
同一文件再传一次验证去重 → 打印关键字段。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ORG = "11111111-1111-4111-8111-111111111111"
SITE = "22222222-2222-4222-8222-222222222222"
HEADERS = {"X-Org-Id": ORG, "X-Site-Id": SITE, "X-Actor": "smoke-runner"}
API = "/api/admin/podcast/audio-assets"


def make_audio(path: Path, seconds: int = 20) -> None:
    subprocess.run(
        [
            "ffmpeg",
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
            "128k",
            str(path),
        ],
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8099")
    args = parser.parse_args()
    client = httpx.Client(base_url=args.base, headers=HEADERS, trust_env=False, timeout=60.0)

    print(f"# 目标服务 {args.base}")
    print("# healthz:", client.get("/healthz").json())

    with tempfile.TemporaryDirectory(prefix="http-smoke-") as tmp:
        sample = Path(tmp) / "fictional-smoke-20s.mp3"
        make_audio(sample)
        data = sample.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        print(f"# 样本: {len(data)} 字节 sha256={digest}")

        def flow(label: str) -> dict:
            resp = client.post(
                f"{API}/upload-url",
                json={
                    "original_filename": sample.name,
                    "mime_type": "audio/mpeg",
                    "size_bytes": len(data),
                },
            )
            resp.raise_for_status()
            info = resp.json()
            print(f"# {label} upload_url asset_id={info['asset_id']} expires_in={info['expires_in']}")
            print(f"# {label} presigned: {info['upload_url'][:110]}...")

            put = httpx.put(
                info["upload_url"],
                content=data,
                headers=info["headers"],
                trust_env=False,
                timeout=60.0,
            )
            print(f"# {label} PUT -> {put.status_code}")
            put.raise_for_status()

            complete = client.post(f"{API}/{info['asset_id']}/complete", json={})
            print(f"# {label} complete -> {complete.status_code} {complete.json().get('status')}")
            body = complete.json()
            if complete.status_code == 202:
                for _ in range(50):
                    polled = client.get(f"{API}/{info['asset_id']}").json()
                    if polled["status"] in {"ready", "failed"}:
                        body = polled
                        break
                    time.sleep(0.2)
            print(
                f"# {label} 结果 status={body['status']} duration_sec={body['duration_sec']} "
                f"bitrate_kbps={body['bitrate_kbps']} sample_rate={body['sample_rate']} "
                f"deduplicated={body['deduplicated']}"
            )
            return body

        first = flow("first")
        second = flow("second")

    ok = (
        first["status"] == "ready"
        and abs(float(first["duration_sec"]) - 20.0) <= 1.0
        and first["sample_rate"] == 44100
        and first["sha256"] == digest
        and second["deduplicated"] is True
        and second["id"] == first["id"]
    )
    print("\n# 汇总:", json.dumps({"ok": ok, "asset_id": first["id"]}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
