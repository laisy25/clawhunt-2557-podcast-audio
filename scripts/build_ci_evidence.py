import re
import subprocess
from pathlib import Path

RUN_ID = "47518138948"
SKIP_MARKERS = ("36;1m", "[0m", "  -e ", "  -p ", "  localstack", "  if docker", "  if curl", "POSTGRES_PASSWORD")

proc = subprocess.run(
    ["gh", "run", "view", RUN_ID, "--log"],
    capture_output=True,
    text=False,
    cwd=Path(__file__).resolve().parents[1],
)
raw_bytes = proc.stdout
if raw_bytes[:2] in (b"\xff\xfe", b"\xfe\xff"):
    raw = raw_bytes.decode("utf-16")
else:
    raw = raw_bytes.decode("utf-8", errors="replace")

ansi = re.compile(r"\x1b\[[0-9;]*m")
controls = re.compile(r"[\x00-\x08\x0b-\x1f]")
prefix = re.compile(r"^\S+\t(.*?)\t\ufeff?(?:\x00)?\d{4}-\d\d-\d\dT[0-9:.]+Z ?(.*)$")

keep_steps = {
    "启动 PostgreSQL 16 与对象存储（优先 MinIO，不可得则回退 LocalStack S3）",
    "建桶",
    "默认套件（不含 PG / S3 门控组）",
    "真实 PostgreSQL 16 + 真实 S3 兼容存储集成",
    "冒烟（uvicorn 真实端口 + 预签名 PUT + 去重）",
}
keywords = (
    "ready",
    "postgres",
    "localstack",
    "bucket",
    "passed",
    "PASSED",
    "FAILED",
    "healthz",
    "汇总",
    "ERROR",
    "尝试 MinIO",
    "回退",
    "对象存储实现",
    "S3 实现",
)


def clean(value: str) -> str:
    value = ansi.sub("", value)
    value = controls.sub("", value)
    return value.replace("\ufffd", "").strip()


out = [
    "# GitHub Actions 实跑记录（真实 PostgreSQL 16 + 真实 S3 兼容存储 + uvicorn 冒烟）",
    "",
    "仓库: https://github.com/laisy25/clawhunt-2557-podcast-audio",
    f"运行: https://github.com/laisy25/clawhunt-2557-podcast-audio/actions/runs/{RUN_ID}",
    "提交: ee1500e (main)   工作流: .github/workflows/tests.yml   结论: success",
    "",
    "说明：MinIO 官方镜像在 2026 已不再公开分发（docker.io/minio/minio 不存在、dl.min.io 返回 410），",
    "CI 用 LocalStack 的 S3 实现跑同一组 S3 兼容集成用例；客户内网有 MinIO 时只换 S3_ENDPOINT_URL。",
    "",
]

steps_seen = []
seen_lines = set()
for line in raw.splitlines():
    match = prefix.match(line)
    if not match:
        continue
    step = clean(match.group(1))
    body = clean(match.group(2))
    if not body or step not in keep_steps:
        continue
    if any(marker in body for marker in SKIP_MARKERS):
        continue
    if not (any(k in body for k in keywords) or body.startswith(("python -m pytest", "python scripts"))):
        continue
    if body in seen_lines:
        continue
    seen_lines.add(body)
    if step not in steps_seen:
        steps_seen.append(step)
        out.append(f"\n## {step}")
    out.append(body)

out.append("\n## 步骤清单")
out.extend(f"- {step}" for step in steps_seen)

text = "\n".join(out) + "\n"
Path("evidence/ci-run.txt").write_text(text, encoding="utf-8", newline="\n")
print("steps", len(steps_seen), "chars", len(text))
print("esc", "\x1b" in text, "ansi_literal", "36;1m" in text)
