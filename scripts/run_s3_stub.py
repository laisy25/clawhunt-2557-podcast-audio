"""本地起一个 S3 协议桩，供 HTTP 冒烟用（Ctrl+C 结束）。

    python scripts/run_s3_stub.py --port 9021 --bucket podcast-audio
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.s3_stub import S3Stub  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9021)
    parser.add_argument("--bucket", default="podcast-audio")
    args = parser.parse_args()
    stub = S3Stub(bucket=args.bucket, port=args.port)
    print(f"s3 stub listening on {stub.endpoint} bucket={stub.bucket}", flush=True)
    try:
        while True:
            import time

            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stub.close()


if __name__ == "__main__":
    main()
