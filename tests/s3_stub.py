"""本地 S3 协议桩。

只实现本单需要的 PUT/GET/HEAD/DELETE，但**真的校验预签名参数**：
必填的 X-Amz-* 查询参数缺失、算法不对、已过期都会返回 403。
用它可以在没有 Docker/MinIO 的机器上跑同一套上传流程；
真实 MinIO 场景见 tests/test_minio_integration.py（设置 S3_ENDPOINT_URL 后运行）。
"""

from __future__ import annotations

import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_REQUIRED_PRESIGN_PARAMS = (
    "X-Amz-Algorithm",
    "X-Amz-Credential",
    "X-Amz-Date",
    "X-Amz-Expires",
    "X-Amz-SignedHeaders",
    "X-Amz-Signature",
)


class _StubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):  # noqa: D102
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


class S3Stub:
    def __init__(self, bucket: str = "podcast-test", port: int = 0) -> None:
        self.bucket = bucket
        self.objects: dict[str, tuple[bytes, str]] = {}
        self._lock = threading.Lock()
        self._httpd = _StubServer(("127.0.0.1", port), _make_handler())
        self._httpd.stub = self
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def endpoint(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def put_object(self, key: str, data: bytes, content_type: str = "audio/mpeg") -> None:
        with self._lock:
            self.objects[key] = (data, content_type)

    def get_object(self, key: str) -> bytes:
        with self._lock:
            return self.objects[key][0]

    def delete_object(self, key: str) -> None:
        with self._lock:
            self.objects.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self.objects.clear()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _presign_error(query: dict[str, list[str]]) -> str | None:
    missing = [name for name in _REQUIRED_PRESIGN_PARAMS if name not in query]
    if missing:
        return f"缺少预签名参数: {', '.join(missing)}"
    if query["X-Amz-Algorithm"][0] != "AWS4-HMAC-SHA256":
        return "签名算法不是 AWS4-HMAC-SHA256"
    try:
        issued = datetime.strptime(query["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return "X-Amz-Date 格式不合法"
    try:
        expires = int(query["X-Amz-Expires"][0])
    except ValueError:
        return "X-Amz-Expires 不是整数"
    if time.time() > issued.timestamp() + expires:
        return "预签名地址已过期"
    return None


def _make_handler():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):  # noqa: D102 - 静默
            return

        # -- 工具 -------------------------------------------------------
        def _target(self):
            parsed = urllib.parse.urlparse(self.path)
            parts = parsed.path.lstrip("/").split("/", 1)
            bucket = urllib.parse.unquote(parts[0])
            key = urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
            query = urllib.parse.parse_qs(parsed.query)
            return bucket, key, query

        def _write(self, data: bytes) -> None:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _error(self, status: int, code: str) -> None:
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f"<Error><Code>{code}</Code><Message>{code}</Message></Error>"
            ).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write(body)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length else b""

        # -- 方法 -------------------------------------------------------
        def do_PUT(self):  # noqa: N802
            bucket, key, query = self._target()
            body = self._read_body()
            if bucket != self.server.stub.bucket:
                self._error(404, "NoSuchBucket")
                return
            error = _presign_error(query)
            if error:
                self._error(403, "AccessDenied: " + error)
                return
            self.server.stub.put_object(
                key, body, self.headers.get("Content-Type", "application/octet-stream")
            )
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.send_header("ETag", '"stub"')
            self.end_headers()

        def do_GET(self):  # noqa: N802
            bucket, key, _query = self._target()
            if bucket != self.server.stub.bucket:
                self._error(404, "NoSuchBucket")
                return
            try:
                data, content_type = self.server.stub.objects[key]
            except KeyError:
                self._error(404, "NoSuchKey")
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self._write(data)

        def do_HEAD(self):  # noqa: N802
            bucket, key, _query = self._target()
            if bucket != self.server.stub.bucket:
                self._error(404, "NoSuchBucket")
                return
            try:
                data, content_type = self.server.stub.objects[key]
            except KeyError:
                self._error(404, "NoSuchKey")
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()

        def do_DELETE(self):  # noqa: N802
            bucket, key, _query = self._target()
            self.server.stub.delete_object(key)
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()

    return Handler
