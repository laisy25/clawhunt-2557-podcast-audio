"""错误码目录 + 统一错误响应。

README 里的「错误码清单」表格与本文件的 ERROR_SPECS 一一对应，
tests/test_error_catalog.py 会双向比对，防止文档与实现漂移。
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    status_code: int
    message: str
    trigger: str


ERROR_SPECS: tuple[ErrorSpec, ...] = (
    ErrorSpec(
        "invalid_request_body",
        422,
        "请求体字段缺失或类型不正确",
        "缺少 original_filename / mime_type / size_bytes，或 JSON 非法、含未知字段",
    ),
    ErrorSpec(
        "missing_tenant_context",
        401,
        "缺少组织/站点/操作人上下文",
        "请求头缺少 X-Org-Id、X-Site-Id 或 X-Actor",
    ),
    ErrorSpec(
        "invalid_tenant_context",
        401,
        "组织/站点上下文不是合法 UUID",
        "X-Org-Id 或 X-Site-Id 不是标准 UUID 字符串",
    ),
    ErrorSpec(
        "invalid_filename",
        422,
        "文件名不合法",
        "original_filename 为空、超过 255 字符、含路径分隔符或控制字符",
    ),
    ErrorSpec(
        "unsupported_mime_type",
        422,
        "不支持的音频类型",
        "mime_type 不在 audio/mpeg、audio/mp4、audio/x-m4a 之内",
    ),
    ErrorSpec(
        "invalid_size_bytes",
        422,
        "文件大小必须大于 0",
        "size_bytes <= 0",
    ),
    ErrorSpec(
        "file_too_large",
        422,
        "文件超过 300MB 上限",
        "声明或实际的 size_bytes 大于 MAX_UPLOAD_BYTES（默认 314572800 字节）",
    ),
    ErrorSpec(
        "asset_not_found",
        404,
        "音频资产不存在",
        "资产 ID 不存在、已软删除或不属于当前组织",
    ),
    ErrorSpec(
        "asset_not_uploading",
        409,
        "资产当前状态不允许完成上传",
        "对 status=failed 的资产重复调用 complete",
    ),
    ErrorSpec(
        "storage_object_missing",
        409,
        "对象存储中找不到该对象",
        "complete 时 HEAD 对象返回 404（客户端没有真正上传成功）",
    ),
    ErrorSpec(
        "mime_mismatch",
        422,
        "对象实际类型与登记类型不一致",
        "对象存储里的 Content-Type 不在允许列表，或与 upload-url 登记的 mime_type 不同",
    ),
    ErrorSpec(
        "sha256_mismatch",
        422,
        "文件摘要与声明不一致",
        "complete 携带 checksum_sha256 且与对象实际 sha256 不同",
    ),
    ErrorSpec(
        "storage_unavailable",
        502,
        "对象存储暂时不可用",
        "访问 S3 兼容存储超时、连接失败或返回 5xx",
    ),
)


ERROR_CODES: dict[str, ErrorSpec] = {spec.code: spec for spec in ERROR_SPECS}


class ApiError(Exception):
    """业务错误，由 api_error_handler 统一渲染。"""

    def __init__(
        self,
        code: str,
        *,
        detail: str | None = None,
        status_code: int | None = None,
    ) -> None:
        if code not in ERROR_CODES:
            raise KeyError(f"未登记的错误码: {code}")
        spec = ERROR_CODES[code]
        self.code = code
        self.status_code = status_code or spec.status_code
        self.message = spec.message
        self.detail = detail
        super().__init__(f"{code}: {detail or spec.message}")


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "detail": exc.detail,
            }
        },
    )
