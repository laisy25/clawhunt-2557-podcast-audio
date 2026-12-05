"""S3 兼容对象存储访问层（客户自有 MinIO / S3 网关）。

endpoint、桶名、密钥全部来自 Settings（即环境变量），本文件不写任何地址常量。
"""

from __future__ import annotations

import hashlib
import os
from typing import BinaryIO

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings


class StorageError(RuntimeError):
    """对象存储访问失败（网络、鉴权、5xx）。"""


class ObjectMissing(StorageError):
    """对象不存在。"""


class ObjectTooLarge(StorageError):
    """对象实际大小超过上限。"""


_CHUNK = 1024 * 1024


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = None

    # -- 内部 ---------------------------------------------------------------
    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client(
                "s3",
                endpoint_url=self._settings.s3_endpoint_url,
                aws_access_key_id=self._settings.s3_access_key_id,
                aws_secret_access_key=self._settings.s3_secret_access_key,
                region_name=self._settings.s3_region,
                verify=self._settings.s3_verify_tls,
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": self._settings.s3_addressing_style},
                    retries={"max_attempts": 3, "mode": "standard"},
                    connect_timeout=5,
                    read_timeout=120,
                ),
            )
        return self._client

    def _wrap(self, exc: Exception, key: str) -> StorageError:
        if isinstance(exc, ClientError):
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return ObjectMissing(f"对象不存在: {key}")
        return StorageError(f"对象存储访问失败: {type(exc).__name__}: {exc}")

    def _is_missing(self, exc: ClientError) -> bool:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return code in {"404", "NoSuchKey", "NotFound"} or status == 404

    # -- 对外能力 -----------------------------------------------------------
    def presign_put(self, key: str, content_type: str, expires_in: int) -> str:
        try:
            return self.client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._settings.s3_bucket,
                    "Key": key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in,
                HttpMethod="PUT",
            )
        except (ClientError, BotoCoreError) as exc:  # pragma: no cover - 依赖网络
            raise self._wrap(exc, key) from exc

    def head(self, key: str) -> tuple[int, str | None]:
        """返回 (size_bytes, content_type)；对象不存在抛 ObjectMissing。"""
        try:
            resp = self.client.head_object(Bucket=self._settings.s3_bucket, Key=key)
        except ClientError as exc:
            if self._is_missing(exc):
                raise ObjectMissing(f"对象不存在: {key}") from exc
            raise self._wrap(exc, key) from exc
        except BotoCoreError as exc:
            raise self._wrap(exc, key) from exc
        return int(resp.get("ContentLength", 0)), resp.get("ContentType")

    def download_to_file(self, key: str, dest_path: str, max_bytes: int) -> tuple[str, int]:
        """把对象流式写到本地临时文件，同时算 sha256。返回 (sha256, size)。"""
        digest = hashlib.sha256()
        size = 0
        try:
            resp = self.client.get_object(Bucket=self._settings.s3_bucket, Key=key)
        except ClientError as exc:
            if self._is_missing(exc):
                raise ObjectMissing(f"对象不存在: {key}") from exc
            raise self._wrap(exc, key) from exc
        except BotoCoreError as exc:
            raise self._wrap(exc, key) from exc

        body: BinaryIO = resp["Body"]
        try:
            with open(dest_path, "wb") as fh:
                while True:
                    chunk = body.read(_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise ObjectTooLarge(f"对象超过 {max_bytes} 字节上限")
                    digest.update(chunk)
                    fh.write(chunk)
        finally:
            body.close()
        return digest.hexdigest(), size

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self._settings.s3_bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise self._wrap(exc, key) from exc


def build_object_key(org_id, asset_id, filename: str) -> str:
    """对象键：podcast/audio/<org>/<asset>/<安全文件名>，天然避免同名覆盖。"""
    safe = os.path.basename(filename.replace("\\", "/")).strip() or "audio.bin"
    return f"podcast/audio/{org_id}/{asset_id}/{safe}"
