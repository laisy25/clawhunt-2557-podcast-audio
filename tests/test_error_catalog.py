"""README 错误码清单与实现双向一致（验收 2 的「错误码列表写在 README」）。"""

from __future__ import annotations

import re
from pathlib import Path

from app.errors import ERROR_CODES, ERROR_SPECS

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

_CODE_ROW = re.compile(r"^\|\s*`([a-z][a-z0-9_]+)`\s*\|\s*(\d{3})\s*\|")


def _readme_error_rows() -> dict[str, int]:
    text = README.read_text(encoding="utf-8")
    start = text.index("## 错误码清单")
    end = text.index("\n## ", start + 5)
    section = text[start:end]
    rows: dict[str, int] = {}
    for line in section.splitlines():
        match = _CODE_ROW.match(line.strip())
        if match:
            rows[match.group(1)] = int(match.group(2))
    return rows


def test_readme_lists_every_error_code():
    rows = _readme_error_rows()
    assert set(rows) == set(ERROR_CODES), (
        f"README 与实现不一致，仅 README: {set(rows) - set(ERROR_CODES)}，"
        f"仅实现: {set(ERROR_CODES) - set(rows)}"
    )


def test_readme_status_codes_match_implementation():
    rows = _readme_error_rows()
    for spec in ERROR_SPECS:
        assert rows[spec.code] == spec.status_code, spec.code


def test_every_error_has_trigger_and_message():
    for spec in ERROR_SPECS:
        assert spec.message.strip()
        assert spec.trigger.strip()
        assert 400 <= spec.status_code < 600


def test_error_codes_endpoint_matches_catalog(client):
    resp = client.get("/api/admin/podcast/audio-assets/error-codes")
    assert resp.status_code == 200
    payload = resp.json()["items"]
    assert {item["code"] for item in payload} == set(ERROR_CODES)
    for item in payload:
        assert item["status_code"] == ERROR_CODES[item["code"]].status_code


def test_error_response_shape(client):
    resp = client.post(
        "/api/admin/podcast/audio-assets/upload-url",
        json={"original_filename": "a.mp3", "mime_type": "audio/wav", "size_bytes": 100},
        headers={"X-Org-Id": "11111111-1111-4111-8111-111111111111", "X-Site-Id": "22222222-2222-4222-8222-222222222222", "X-Actor": "a"},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "detail"}
    assert body["error"]["code"] == "unsupported_mime_type"
