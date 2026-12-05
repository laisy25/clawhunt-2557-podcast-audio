"""ffprobe 探测封装。

只读外部命令输出，不依赖任何转码 SDK；二进制路径与超时都来自配置。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass


class ProbeError(RuntimeError):
    """探测失败（二进制缺失、超时、非音频、输出不可解析）。"""


@dataclass(frozen=True)
class ProbeResult:
    duration_sec: float
    bitrate_kbps: int | None
    sample_rate: int | None
    format_name: str | None


def _to_int(value, *, scale: int = 1) -> int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return int(round(number / scale))


def probe_file(path: str, *, binary: str = "ffprobe", timeout: float = 30.0) -> ProbeResult:
    resolved = shutil.which(binary) or binary
    cmd = [
        resolved,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    try:
        proc = subprocess.run(  # noqa: S603 - 参数为固定列表，不拼 shell
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ProbeError("ffprobe_not_found: 找不到 ffprobe 可执行文件") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"ffprobe_timeout: 超过 {timeout:g} 秒未返回") from exc

    stderr = (proc.stderr or b"").decode("utf-8", "replace").strip()
    if proc.returncode != 0:
        tail = stderr[-300:] or f"exit code {proc.returncode}"
        raise ProbeError(f"ffprobe_failed: {tail}")

    try:
        payload = json.loads((proc.stdout or b"").decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as exc:
        raise ProbeError("ffprobe_unparsable: 输出不是合法 JSON") from exc

    fmt = payload.get("format") or {}
    streams = payload.get("streams") or []
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not audio_streams:
        raise ProbeError("no_audio_stream: 文件中没有音频流")

    duration_raw = fmt.get("duration") or audio_streams[0].get("duration")
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError) as exc:
        raise ProbeError("duration_missing: 无法读取音频时长") from exc
    if duration <= 0:
        raise ProbeError("duration_invalid: 音频时长必须大于 0")

    bitrate = _to_int(fmt.get("bit_rate"), scale=1000)
    if bitrate is None:
        bitrate = _to_int(audio_streams[0].get("bit_rate"), scale=1000)
    sample_rate = _to_int(audio_streams[0].get("sample_rate"))

    return ProbeResult(
        duration_sec=round(duration, 3),
        bitrate_kbps=bitrate,
        sample_rate=sample_rate,
        format_name=fmt.get("format_name"),
    )
