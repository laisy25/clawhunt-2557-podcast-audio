from pathlib import Path

p = Path("README.md")
t = p.read_text(encoding="utf-8")

pairs = [
    (
        "| `evidence/minio-availability.txt` | 为什么本机没跑 MinIO（无 Docker、官方二进制 410）与替代验证 | 2 条用例按开关跳过 |\n",
        "| `evidence/minio-availability.txt` | 为什么本机没跑 MinIO（无 Docker、官方二进制 410） | 已记录 |\n"
        "| `evidence/ci-run.txt` | GitHub Actions：真实 PostgreSQL 16 + LocalStack S3 + uvicorn 冒烟 | 全绿，集成 5 passed |\n",
    ),
    (
        "> 本机没有 Docker，所以 `tests/test_minio_integration.py` 以 `S3_ENDPOINT_URL` 为开关\n"
        "> 跳过（5 个 skip 里有 2 个来自它），`docker-compose.yml` 与 MinIO 用例已备好；\n"
        "> 默认套件用 `tests/s3_stub.py`（会校验 `X-Amz-*` 与过期时间）替代本机对象存储。",
        "> 本机没有 Docker，本地跑时 `tests/test_minio_integration.py` 以 `S3_ENDPOINT_URL` 为开关\n"
        "> 跳过（5 个 skip 里有 2 个来自它）；CI 上用 LocalStack 的 S3 实现真跑了同一组用例，\n"
        "> 客户侧把 `S3_ENDPOINT_URL` 指向 MinIO 即可，代码与用例不变。默认套件用\n"
        "> `tests/s3_stub.py`（会校验 `X-Amz-*` 与过期时间）替代本机对象存储。",
    ),
    (
        "docker-compose.yml / Dockerfile\n```",
        "docker-compose.yml / Dockerfile\n.github/workflows/tests.yml  CI（真实 PG + S3 兼容端点 + 冒烟）\n```",
    ),
    (
        "curl -s localhost:8000/healthz\n```",
        "curl -s localhost:8000/healthz\n```\n\n> MinIO 官方镜像在 2026 已不再公开分发（`docker.io/minio/minio` 不存在、\n"
        "> `dl.min.io` 返回 410）。客户内网镜像仓库若有 MinIO，用 `MINIO_IMAGE=...` 指过去即可；\n"
        "> 也可换任意 S3 兼容服务，只要 `S3_ENDPOINT_URL` 指对。CI 即用 LocalStack S3 验证。",
    ),
]

for old, new in pairs:
    if old not in t:
        print("MISS:", old[:50])
    t = t.replace(old, new)

# 顶部加仓库与 CI 链接
header_old = "- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / S3 兼容对象存储（MinIO）"
header_new = (
    "- 仓库：https://github.com/laisy25/clawhunt-2557-podcast-audio（CI 全绿：\n"
    "  https://github.com/laisy25/clawhunt-2557-podcast-audio/actions/runs/47517115440）\n"
    "- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / S3 兼容对象存储（MinIO）"
)
if header_old not in t:
    print("MISS header")
t = t.replace(header_old, header_new)

p.write_text(t, encoding="utf-8", newline="\n")
print("ok", len(t))
