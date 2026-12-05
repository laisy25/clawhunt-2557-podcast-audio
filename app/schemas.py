"""Pydantic 请求/响应模型。"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UploadUrlRequest(BaseModel):
    """申请预签名上传地址。"""

    model_config = ConfigDict(extra="forbid")

    original_filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=1, max_length=64)
    size_bytes: int = Field(gt=0)
    # 可选：客户端本地算好的摘要。给了就会在 complete 时校验，防止上传内容被替换。
    checksum_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class UploadUrlResponse(BaseModel):
    asset_id: uuid.UUID
    storage_key: str
    upload_url: str
    method: str
    headers: dict[str, str]
    expires_in: int
    expires_at: datetime
    max_size_bytes: int


class CompleteUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checksum_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class AssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    storage_key: str
    original_filename: str
    mime_type: str
    size_bytes: int
    duration_sec: float | None
    bitrate_kbps: int | None
    sample_rate: int | None
    sha256: str | None
    status: str
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    created_by: str
    # 命中去重时为 true，并把 id 换成已存在资产的 id
    deduplicated: bool = False


class CompleteUploadResponse(AssetResponse):
    """complete 的返回：可能是 ready（去重命中），也可能是 processing（已入队探测）。"""


class ErrorCodeEntry(BaseModel):
    code: str
    status_code: int
    message: str
    trigger: str


class ErrorCodeList(BaseModel):
    items: list[ErrorCodeEntry]
