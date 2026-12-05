"""确保对象存储桶存在（本地 MinIO / CI 冒烟用）。

    python scripts/ensure_bucket.py podcast-audio
"""

from __future__ import annotations

import os
import sys

import boto3
from botocore.client import Config


def main() -> int:
    bucket = sys.argv[1] if len(sys.argv) > 1 else os.environ["S3_BUCKET"]
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT_URL"],
        aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        region_name=os.environ.get("S3_REGION", "us-east-1"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    existing = {item["Name"] for item in client.list_buckets().get("Buckets", [])}
    if bucket in existing:
        print(f"bucket 已存在: {bucket}")
        return 0
    client.create_bucket(Bucket=bucket)
    print(f"bucket 已创建: {bucket}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
