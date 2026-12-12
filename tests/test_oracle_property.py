"""任意输入 + 标准答案可复算（验收 1 的加强版）。

对照组完全独立：`tests/helpers.py::direct_ffprobe_duration` 直接起 ffprobe 子进程，
既不 import `app/ffprobe.py`，也不读服务端落库的中间结果，只拿原始音频文件求时长。
被测侧：随机时长/频率的音频走完 upload-url -> 预签名 PUT -> complete -> ready，
再把 `audio_assets.duration_sec` 与对照组逐例比对，误差必须 <= 1 秒。
"""

from __future__ import annotations

import subprocess
import shutil

from hypothesis import HealthCheck, given, settings as hyp_settings
from hypothesis import strategies as st

from tests.conftest import API, TENANT_HEADERS
from tests.helpers import (
    direct_ffprobe_duration,
    put_presigned,
    request_upload_url,
)

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _asset(client, asset_id: str) -> dict:
    resp = client.get(f"{API}/{asset_id}", headers=TENANT_HEADERS)
    assert resp.status_code == 200, resp.text
    return resp.json()


@hyp_settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    seconds=st.integers(min_value=5, max_value=180),
    freq=st.sampled_from([220, 330, 440, 660, 880]),
)
def test_random_duration_matches_independent_ffprobe(client, tmp_path, seconds, freq):
    path = tmp_path / f"fictional-{seconds}s-{freq}hz.mp3"
    subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:sample_rate=44100:duration={seconds}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
    )

    resp = request_upload_url(client, path)
    assert resp.status_code == 200, resp.text
    info = resp.json()
    put = put_presigned(info["upload_url"], path.read_bytes())
    assert put.status_code == 200, put.text

    complete = client.post(
        f"{API}/{info['asset_id']}/complete", json={}, headers=TENANT_HEADERS
    )
    assert complete.status_code in {200, 202}, complete.text

    body = _asset(client, info["asset_id"])
    assert body["status"] == "ready", body

    oracle = direct_ffprobe_duration(path)  # 独立子进程，不经过 app/ffprobe.py
    delta = abs(float(body["duration_sec"]) - oracle)
    assert delta <= 1.0, f"seconds={seconds} 入库={body['duration_sec']} ffprobe={oracle}"
