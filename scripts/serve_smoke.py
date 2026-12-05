"""把应用跑在真实 HTTP 端口上（冒烟/本地联调用），配置仍全部来自环境变量。

    SMOKE_DATABASE_URL=... S3_ENDPOINT_URL=... python scripts/serve_smoke.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


def main() -> None:
    settings = Settings(
        database_url=os.environ["SMOKE_DATABASE_URL"],
        s3_endpoint_url=os.environ["S3_ENDPOINT_URL"],
        s3_bucket=os.environ.get("S3_BUCKET", "podcast-audio"),
        s3_access_key_id=os.environ.get("S3_ACCESS_KEY_ID", "smoke-key"),
        s3_secret_access_key=os.environ.get("S3_SECRET_ACCESS_KEY", "smoke-secret"),
        s3_region=os.environ.get("S3_REGION", "us-east-1"),
        ffprobe_bin=os.environ.get("FFPROBE_BIN", "ffprobe"),
    )
    app = create_app(settings)
    uvicorn.run(
        app,
        host=os.environ.get("SMOKE_HOST", "127.0.0.1"),
        port=int(os.environ.get("SMOKE_PORT", "8099")),
        log_level="warning",
    )


if __name__ == "__main__":
    main()
