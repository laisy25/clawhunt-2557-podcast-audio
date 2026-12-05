"""ffprobe 封装单测：正常解析、非音频、超时、二进制缺失、输出不可解析。"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

import app.ffprobe as ffprobe_module
from app.ffprobe import ProbeError, probe_file

from tests.conftest import FFPROBE


def test_probe_reads_real_three_minute_mp3(audio_3min):
    result = probe_file(str(audio_3min), binary=FFPROBE, timeout=20.0)
    assert abs(result.duration_sec - 180.0) <= 1.0
    assert result.bitrate_kbps is not None and 110 <= result.bitrate_kbps <= 150
    assert result.sample_rate == 44100
    assert "mp3" in (result.format_name or "")


def test_probe_rejects_file_without_audio_stream(tmp_path):
    text_file = tmp_path / "lyrics.txt"
    text_file.write_text("这不是音频", encoding="utf-8")
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(text_file), binary=FFPROBE, timeout=20.0)
    assert "no_audio_stream" in str(excinfo.value) or "Invalid data" in str(excinfo.value)


def test_probe_reports_missing_binary(audio_3min):
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(audio_3min), binary="ffprobe-not-installed-xyz")
    assert "ffprobe_not_found" in str(excinfo.value)


def test_probe_timeout(monkeypatch, audio_3min):
    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=0.1)

    monkeypatch.setattr(ffprobe_module.subprocess, "run", fake_run)
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(audio_3min), binary=FFPROBE, timeout=0.1)
    assert "ffprobe_timeout" in str(excinfo.value)


def test_probe_surfaces_ffprobe_stderr(monkeypatch, audio_3min):
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"Invalid data found")

    monkeypatch.setattr(ffprobe_module.subprocess, "run", fake_run)
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(audio_3min))
    assert "ffprobe_failed" in str(excinfo.value)
    assert "Invalid data found" in str(excinfo.value)


def test_probe_rejects_unparsable_output(monkeypatch, audio_3min):
    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout=b"not-json", stderr=b"")

    monkeypatch.setattr(ffprobe_module.subprocess, "run", fake_run)
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(audio_3min))
    assert "ffprobe_unparsable" in str(excinfo.value)


def test_probe_rejects_zero_duration(monkeypatch, audio_3min):
    payload = b'{"format": {"duration": "0"}, "streams": [{"codec_type": "audio"}]}'

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=0, stdout=payload, stderr=b"")

    monkeypatch.setattr(ffprobe_module.subprocess, "run", fake_run)
    with pytest.raises(ProbeError) as excinfo:
        probe_file(str(audio_3min))
    assert "duration_invalid" in str(excinfo.value)
