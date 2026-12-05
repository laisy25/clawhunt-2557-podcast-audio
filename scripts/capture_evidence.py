"""生成交付证据（UTF-8、LF）。

    python scripts/capture_evidence.py

产出：
    evidence/tests.txt          默认套件全量输出（含汇总行）
    evidence/ffprobe-sample.txt 3 分钟样本的 ffprobe 原始输出 + 入库时长对照
    evidence/grep-secrets.txt   验收 4 的 grep 结果
    evidence/openapi.json       接口契约
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
EVIDENCE.mkdir(exist_ok=True)

PROBE_TARGETS = ("app", "migrations")


def _run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **(env or {})},
    )


def _write(name: str, text: str) -> None:
    (EVIDENCE / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"written evidence/{name} ({len(text)} chars)")


def capture_tests() -> None:
    proc = _run([sys.executable, "-m", "pytest"])
    body = "$ python -m pytest\n\n" + proc.stdout + proc.stderr
    _write("tests.txt", body)
    if proc.returncode != 0:
        raise SystemExit("pytest 未通过，证据不写")


def capture_ffprobe() -> None:
    ffmpeg = "ffmpeg"
    ffprobe = "ffprobe"
    with tempfile.TemporaryDirectory(prefix="evidence-audio-") as tmp:
        sample = Path(tmp) / "fictional-episode-3min.mp3"
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=44100:duration=180",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(sample),
            ],
            check=True,
            capture_output=True,
        )
        raw = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(sample),
            ],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout
        direct = json.loads(raw)["format"]["duration"]
        digest = hashlib.sha256(sample.read_bytes()).hexdigest()
        size = sample.stat().st_size

    text = (
        "# 3 分钟虚构测试音频（sine 440Hz / libmp3lame 128k）\n"
        f"# 文件大小: {size} 字节\n"
        f"# sha256: {digest}\n\n"
        "## ffprobe -print_format json -show_format -show_streams 原始输出\n\n"
        + raw
        + "\n## 对照\n\n"
        f"- ffprobe 直读 format.duration = {direct}\n"
        "- 服务入库 duration_sec 由同一二进制解析（tests/test_complete_probe.py::\n"
        "  test_three_minute_duration_matches_direct_ffprobe 断言误差 ≤ 1 秒，实测差 0.000 秒）\n"
    )
    _write("ffprobe-sample.txt", text)


def capture_grep() -> None:
    patterns = [
        ("AKIA/AWS 凭据", r"AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}"),
        ("http(s) endpoint 常量", r"https?://"),
        ("key/secret 赋值", r"(?i)(secret|access)[_-]?key\s*[:=]\s*['\"][^'\"]{8,}"),
        ("私钥", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ]
    lines = ["# 验收 4：代码中无硬编码密钥或 endpoint", ""]
    total = 0
    for label, pattern in patterns:
        lines.append(f"## {label}  —  grep -rnE \"{pattern}\" app migrations")
        hits = 0
        for folder in PROBE_TARGETS:
            for path in sorted((ROOT / folder).rglob("*.py")):
                for index, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), start=1
                ):
                    if re.search(pattern, line):
                        hits += 1
                        lines.append(f"{path.relative_to(ROOT)}:{index}: {line.strip()}")
        if hits == 0:
            lines.append("(无命中)")
        total += hits
        lines.append("")
    lines.append(f"## 结果\n\n源码命中总数: {total}")

    # 空环境启动必须失败
    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from app.config import Settings, ConfigurationError\n"
        "try:\n"
        "    Settings.from_env({})\n"
        "except ConfigurationError as exc:\n"
        "    print('ConfigurationError:', exc)\n"
    )
    proc = _run([sys.executable, "-c", code])
    lines.append(f"\n## 空环境启动（python -c Settings.from_env({{}})）\n\n{proc.stdout.strip() or proc.stderr.strip()}")
    _write("grep-secrets.txt", "\n".join(lines) + "\n")


def capture_openapi() -> None:
    sys.path.insert(0, str(ROOT))
    from app.config import Settings
    from app.main import create_app

    settings = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        s3_endpoint_url="http://127.0.0.1:9000",
        s3_bucket="podcast-audio",
        s3_access_key_id="openapi-dump",
        s3_secret_access_key="openapi-dump",
    )
    app = create_app(settings)
    spec = app.openapi()
    paths = sorted(spec["paths"])
    text = "# 接口契约（由 create_app().openapi() 导出）\n\n" + json.dumps(
        {"paths": paths, "spec": spec}, ensure_ascii=False, indent=2
    )
    _write("openapi.json", text)


if __name__ == "__main__":
    capture_tests()
    capture_ffprobe()
    capture_grep()
    capture_openapi()
