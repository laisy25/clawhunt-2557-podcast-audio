"""upload-url 接口：MIME/大小校验、租户上下文、预签名地址契约。"""

from __future__ import annotations

import time
import uuid
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import AudioAsset
from app.storage import S3Storage
from tests.conftest import (
    API,
    ORG_ID,
    SITE_ID,
    TENANT_HEADERS,
    Settings,
)
from tests.helpers import put_presigned, request_upload_url

ALLOWED = ("audio/mpeg", "audio/mp4", "audio/x-m4a")
LIMIT = 300 * 1024 * 1024


@pytest.mark.parametrize("mime", ALLOWED)
def test_allowed_mime_types_are_accepted(client, audio_short, mime):
    resp = request_upload_url(client, audio_short, mime_type=mime)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["method"] == "PUT"
    assert body["headers"]["Content-Type"] == mime
    assert body["expires_in"] == 900
    assert "X-Amz-Expires=900" in body["upload_url"]
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in body["upload_url"]
    assert "X-Amz-Signature=" in body["upload_url"]
    assert body["max_size_bytes"] == LIMIT


def test_presigned_url_points_to_configured_endpoint_only(client, audio_short, settings):
    body = request_upload_url(client, audio_short).json()
    assert body["upload_url"].startswith(settings.s3_endpoint_url)
    assert settings.s3_bucket in body["upload_url"]


def test_storage_key_layout_includes_org_and_asset(client, audio_short):
    body = request_upload_url(client, audio_short).json()
    assert body["storage_key"] == (
        f"podcast/audio/{ORG_ID}/{body['asset_id']}/{audio_short.name}"
    )


def test_upload_url_creates_uploading_row(client, audio_short, session_factory):
    body = request_upload_url(client, audio_short).json()
    session = session_factory()
    try:
        asset = session.get(AudioAsset, uuid.UUID(body["asset_id"]))
        assert asset is not None
        assert asset.status == "uploading"
        assert asset.org_id == ORG_ID
        assert asset.site_id == SITE_ID
        assert asset.created_by == "producer-a"
        assert asset.mime_type == "audio/mpeg"
        assert asset.sha256 is None
    finally:
        session.close()


@pytest.mark.parametrize(
    "mime",
    [
        "audio/wav",
        "audio/flac",
        "application/octet-stream",
        "video/mp4",
        "audio/mpeg; charset=binary",
        "",
    ],
)
def test_disallowed_mime_type_returns_422(client, audio_short, mime):
    resp = request_upload_url(client, audio_short, mime_type=mime)
    assert resp.status_code == 422, resp.text
    error = resp.json()["error"]
    assert error["code"] in {"unsupported_mime_type", "invalid_request_body"}


def test_oversize_declared_size_returns_422(client, audio_short):
    resp = request_upload_url(client, audio_short, size_bytes=LIMIT + 1)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "file_too_large"


def test_exact_limit_is_accepted(client, audio_short):
    resp = request_upload_url(client, audio_short, size_bytes=LIMIT)
    assert resp.status_code == 200, resp.text


def test_zero_size_returns_422(client, audio_short):
    resp = request_upload_url(client, audio_short, size_bytes=0)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] in {"invalid_size_bytes", "invalid_request_body"}


def test_negative_size_returns_422(client, audio_short):
    resp = request_upload_url(client, audio_short, size_bytes=-1)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_request_body"


@pytest.mark.parametrize(
    "filename",
    ["../evil.mp3", "sub/dir/ep.mp3", "back\\slash.mp3", "..", "x" * 256],
)
def test_unsafe_filename_returns_422(client, audio_short, filename):
    resp = request_upload_url(client, audio_short, filename=filename)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] in {"invalid_filename", "invalid_request_body"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Site-Id": str(SITE_ID), "X-Actor": "a"},
        {"X-Org-Id": str(ORG_ID), "X-Actor": "a"},
        {"X-Org-Id": str(ORG_ID), "X-Site-Id": str(SITE_ID)},
    ],
)
def test_missing_tenant_headers_returns_401(client, audio_short, headers):
    resp = request_upload_url(client, audio_short, headers=headers)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "missing_tenant_context"


def test_bad_tenant_uuid_returns_401(client, audio_short):
    resp = request_upload_url(
        client, audio_short, headers={"X-Org-Id": "not-a-uuid", "X-Site-Id": str(SITE_ID), "X-Actor": "a"}
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_tenant_context"


def test_unknown_body_field_is_rejected(client, audio_short):
    resp = client.post(
        f"{API}/upload-url",
        json={
            "original_filename": audio_short.name,
            "mime_type": "audio/mpeg",
            "size_bytes": audio_short.stat().st_size,
            "bucket": "hijack",
        },
        headers=TENANT_HEADERS,
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_request_body"


def test_presigned_url_expires_after_ttl(settings, audio_short):
    """预签名地址过期后，存储侧必须拒绝写入（S3 协议桩按 X-Amz-Date+Expires 判定）。"""
    short_lived = replace(settings, s3_presign_ttl_seconds=1)
    storage = S3Storage(short_lived)
    url = storage.presign_put("podcast/audio/expiry-check.mp3", "audio/mpeg", 1)
    assert "X-Amz-Expires=1" in url
    time.sleep(1.2)
    resp = put_presigned(url, audio_short.read_bytes())
    assert resp.status_code == 403
    assert "过期" in resp.text


def test_presigned_url_without_signature_is_rejected(settings, audio_short):
    storage = S3Storage(settings)
    url = storage.presign_put("podcast/audio/no-sig.mp3", "audio/mpeg", 900)
    unsigned = url.split("?", 1)[0]
    resp = put_presigned(unsigned, audio_short.read_bytes())
    assert resp.status_code == 403


def test_credentials_are_not_echoed_in_response(client, audio_short):
    body = request_upload_url(client, audio_short).json()
    raw = str(body)
    # 预签名只应出现 credential 作用域前缀，绝不能出现密钥本身
    assert "stub-secret-key" not in raw


def test_limit_can_be_tightened_by_config(settings, session_factory, audio_short):
    tight = replace(settings, max_upload_bytes=1024)
    app = create_app(tight, session_factory=session_factory, storage=S3Storage(tight))
    with TestClient(app) as c:
        resp = request_upload_url(c, audio_short)
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "file_too_large"
