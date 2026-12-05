# 会员空间平台 · 节目音频上传与时长/码率探测（S6-POD-003）

播客栏目音频资产的登记与元数据探测：客户端拿预签名地址直传对象存储，服务端在
`complete` 时校验、去重，并用 `ffprobe` 读出时长、码率、采样率。

- 仓库：https://github.com/laisy25/clawhunt-2557-podcast-audio（CI 全绿：
  https://github.com/laisy25/clawhunt-2557-podcast-audio/actions/runs/47518138948）
- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / S3 兼容对象存储（MinIO）
- 不引入任何境外存储或转码 SDK；`ffprobe` 只作为本地可执行文件调用
- 客户名称、真实企业信息、真实音频一律不出现，测试数据全部为程序生成的正弦波与虚构文件名

## 目录结构

```
app/
  config.py      环境变量装配（缺变量直接拒绝启动）
  db.py          Engine / Session / Base
  models.py      audio_assets 模型与约束
  errors.py      错误码目录（README 表格与它同源）
  schemas.py     请求/响应模型
  storage.py     S3 预签名、HEAD、流式下载算 sha256
  ffprobe.py     ffprobe 调用与解析
  tasks.py       探测任务 + 卡单补跑（reaper）
  api.py         两个接口 + 状态查询 + 错误码接口
  main.py        应用装配
  cli.py         upgrade-db / reap-stale / probe-asset
migrations/      Alembic 迁移
tests/           默认套件（SQLite + S3 协议桩 + 真实 ffprobe）
  test_pg_integration.py    真实 PostgreSQL 16（按 DSN 触发）
  test_minio_integration.py 真实 MinIO（按 S3_ENDPOINT_URL 触发）
evidence/        本次交付的实跑证据
docker-compose.yml / Dockerfile
.github/workflows/tests.yml  CI（真实 PG + S3 兼容端点 + 冒烟）
```

## 快速开始（docker compose + MinIO）

```bash
cp .env.example .env
# 把 .env 里所有 REPLACE_ME 换成你自己的本地开发值（不要提交 .env）
docker compose up -d db minio minio-init
docker compose run --rm api alembic -x db_url="postgresql+psycopg://audio:<密码>@db:5432/audio" upgrade head
docker compose up -d api
curl -s localhost:8000/healthz
```

> MinIO 官方镜像在 2026 已不再公开分发（`docker.io/minio/minio` 不存在、`dl.min.io` 返回 410）。
> CI 依次尝试 `quay.io` / `ghcr.io` / `docker.io` 的 4 个 MinIO 镜像源均不可得，
> 随即回退 LocalStack S3 并跑完同一组集成用例（日志见 `evidence/ci-run.txt`）。
> 客户内网镜像仓库若有 MinIO，用 `MINIO_IMAGE=...` 指过去即可；也可换任意 S3 兼容服务。

API 起来之后，整套冒烟流程（服务地址按需改）：

```bash
ORG=11111111-1111-4111-8111-111111111111
SITE=22222222-2222-4222-8222-222222222222
H=(-H "X-Org-Id: $ORG" -H "X-Site-Id: $SITE" -H "X-Actor: producer-a" -H "Content-Type: application/json")

# 1) 申请预签名上传地址（15 分钟有效）
curl -s "${H[@]}" -d '{"original_filename":"ep-001.mp3","mime_type":"audio/mpeg","size_bytes":4194304}' \
  localhost:8000/api/admin/podcast/audio-assets/upload-url

# 2) 用返回的 upload_url 直传（curl --upload-file，注意带上返回的 headers）
#    curl -X PUT -H "Content-Type: audio/mpeg" --upload-file ep-001.mp3 "<upload_url>"

# 3) 通知完成，后台任务读元数据
curl -s "${H[@]}" -d '{}' localhost:8000/api/admin/podcast/audio-assets/<asset_id>/complete

# 4) 轮询状态：uploading → processing → ready / failed
curl -s "${H[@]}" localhost:8000/api/admin/podcast/audio-assets/<asset_id>
```

`complete` 返回 `202` 表示已入队探测；探测成功后 `status=ready`，字段
`duration_sec / bitrate_kbps / sample_rate / sha256` 落库；探测失败置 `failed`
并把原因写进 `failure_reason`（如 `ffprobe_timeout: 超过 30 秒未返回`）。

## 环境变量与数据来源

| 变量 | 是否必需 | 说明 | 来源 |
| --- | --- | --- | --- |
| `DATABASE_URL` | 是 | PostgreSQL 16 连接串 | 部署环境注入 |
| `S3_ENDPOINT_URL` | 是 | 客户自有 S3 兼容网关地址（本地为 MinIO） | 部署环境注入 |
| `S3_BUCKET` | 是 | 音频桶名，不含 `/` | 部署环境注入 |
| `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | 是 | 对象存储访问凭据 | 部署环境注入（K8s Secret / .env，不入库） |
| `S3_REGION` | 否 | 默认 `us-east-1`（SigV4 作用域用） | 默认值 |
| `S3_ADDRESSING_STYLE` | 否 | `path`（默认，MinIO 常用）或 `virtual` | 默认值 |
| `S3_VERIFY_TLS` | 否 | 默认 `true`，私有 CA 场景可关闭 | 默认值 |
| `S3_PRESIGN_TTL_SECONDS` | 否 | 预签名有效期，默认 `900`（15 分钟） | 默认值 |
| `MAX_UPLOAD_BYTES` | 否 | 单文件上限，默认 `314572800`（300MB） | 默认值 |
| `FFPROBE_BIN` | 否 | 默认 `ffprobe` | 默认值 |
| `FFPROBE_TIMEOUT_SECONDS` | 否 | 默认 `30` | 默认值 |
| `PROBE_WORK_DIR` | 否 | 临时文件目录，默认系统临时目录 | 默认值 |

`Settings.from_env()` 缺少任一必需变量都会抛 `ConfigurationError` 并列出缺失项；
代码里没有任何 endpoint、桶名、密钥的默认值（`tests/test_secrets.py` 用正则体检）。

## 接口

统一前缀 `/api/admin/podcast/audio-assets`，需要三个请求头：
`X-Org-Id`、`X-Site-Id`、`X-Actor`（网关鉴权后注入，本单不实现鉴权本身）。

### POST /upload-url

请求：`{"original_filename": "...", "mime_type": "audio/mpeg", "size_bytes": 4194304, "checksum_sha256": "可选"}`

返回：`asset_id`、`storage_key`、`upload_url`（PUT 预签名，15 分钟）、`headers`、`expires_in`、`expires_at`、`max_size_bytes`。

校验：MIME 必须是 `audio/mpeg`、`audio/mp4`、`audio/x-m4a` 之一；`size_bytes` 必须
`0 < size_bytes <= 300MB`；文件名不能含路径分隔符/`..`/控制字符。同时插入一条
`audio_assets`（`status=uploading`，`sha256` 为空）。

### POST /{asset_id}/complete

请求：`{}` 或 `{"checksum_sha256": "..."}`。

行为：

1. 幂等：`ready` 直接返回 200；`processing` 返回 202；`failed` 返回 409。
2. 对对象做 HEAD：不存在 → 409 并置 `failed`；实际大小超限 → 422 并置 `failed`；
   `Content-Type` 与登记值不一致或不在白名单 → 422 并置 `failed`。
3. 流式下载对象（1MiB 分块、内存 O(1)），同步算 `sha256` 与真实大小，同时校验
   客户端声明的 `checksum_sha256`（可选）。
4. 去重：同组织内已存在 `status=ready` 且 `sha256` 相同的资产 → 物理删除本次的
   `uploading` 行（它从未成为可用资产），返回 200 + 已有资产 ID + `deduplicated=true`。
5. 否则把行推进到 `processing`，把本地临时文件交给后台任务用 `ffprobe` 读元数据，
   返回 202；后台完成写 `duration_sec / bitrate_kbps / sample_rate`，置 `ready`。

### GET /{asset_id}

返回单条资产（含 `status`、`deduplicated=false`），用于轮询探测结果。软删除
（`deleted_at` 非空）或跨组织访问返回 404。

### GET /error-codes

按 `app/errors.py` 输出错误码目录，供前端/联调直接消费。

## 错误码清单

| 错误码 | HTTP | 含义 | 触发条件 |
| --- | --- | --- | --- |
| `invalid_request_body` | 422 | 请求体字段缺失或类型不正确 | 缺少 `original_filename` / `mime_type` / `size_bytes`，JSON 非法或含未知字段 |
| `missing_tenant_context` | 401 | 缺少组织/站点/操作人上下文 | 请求头缺少 `X-Org-Id`、`X-Site-Id` 或 `X-Actor` |
| `invalid_tenant_context` | 401 | 组织/站点不是合法 UUID | `X-Org-Id` / `X-Site-Id` 解析失败 |
| `invalid_filename` | 422 | 文件名不合法 | 空、超过 255 字符、含 `/` `\` `..` 或控制字符 |
| `unsupported_mime_type` | 422 | 不支持的音频类型 | MIME 不在 `audio/mpeg`、`audio/mp4`、`audio/x-m4a` 之内 |
| `invalid_size_bytes` | 422 | 文件大小必须大于 0 | `size_bytes <= 0`，或对象实际大小为 0 |
| `file_too_large` | 422 | 超过 300MB 上限 | 声明大小或对象实际大小大于 `MAX_UPLOAD_BYTES` |
| `asset_not_found` | 404 | 资产不存在 | ID 不存在、已软删除或属于其它组织 |
| `asset_not_uploading` | 409 | 当前状态不允许完成上传 | 对 `failed` 的资产重复调用 complete |
| `storage_object_missing` | 409 | 对象存储里找不到对象 | complete 时 HEAD 返回 404（没真正上传成功） |
| `mime_mismatch` | 422 | 对象实际类型与登记不一致 | 对象 `Content-Type` 不在白名单，或与登记值不同 |
| `sha256_mismatch` | 422 | 摘要与声明不一致 | 传入 `checksum_sha256` 且与对象实际摘要不同 |
| `storage_unavailable` | 502 | 对象存储暂时不可用 | 连接超时、鉴权失败或 5xx |

错误响应统一为 `{"error": {"code", "message", "detail"}}`；
`tests/test_error_catalog.py` 会把本表与 `app/errors.py` 双向比对，防止文档漂移。

## 状态机与去重

```
upload-url → uploading ──complete(HEAD/大小/MIME 通过)──→ processing ──ffprobe ok──→ ready
                   │                                        │
                   ├── HEAD 404 / 超限 / MIME 不符 ──────────┴──→ failed（写 failure_reason）
                   └── 去重命中（同组织已有 ready 同 sha256）──→ 删除本行，返回已有资产 ID
```

去重依赖部分唯一索引 `uq_audio_assets_org_sha256`（谓词
`sha256 IS NOT NULL AND deleted_at IS NULL AND status = 'ready'`）：
同一组织同一份文件只会有一条 `ready` 记录；并发下若两个请求同时写入，先到者成功，
后者命中 `IntegrityError` 后回查已有资产并删除自己，返回同一个 ID。
坏文件重复上传（`failed`）不受该索引约束，保留多条便于排查。
后台任务的并发窗口（两条 complete 同时通过去重查询，先后置 ready）由
`tests/test_probe_conflict.py` 覆盖：先到者 ready，后者命中唯一索引后降级为
`failed` 并写 `duplicate_of:<id>`，同组织同文件仍只有一条可用记录。

## 测试

```bash
python -m pip install -r requirements.txt
python -m pytest
```

默认套件不依赖 Docker：数据库用 SQLite 内存库，对象存储用 `tests/s3_stub.py`
（真的校验 `X-Amz-*` 预签名参数与过期时间），ffprobe 用本机真实二进制，
测试音频由 ffmpeg 现场合成（3 分钟正弦波，无人声无版权内容）。

真实 PostgreSQL 16 与真实 MinIO 各有一组用例，按环境变量触发：

```bash
# 真实 PostgreSQL 16（会 DROP/CREATE 目标库里的 audio_assets 与 alembic_version）
CLAWHUNT_PG_DSN="postgresql+psycopg://audio:pw@127.0.0.1:5432/audio_test" python -m pytest tests/test_pg_integration.py

# 真实 MinIO（docker compose up -d minio minio-init 之后）
S3_ENDPOINT_URL=http://127.0.0.1:9000 S3_BUCKET=podcast-audio \
S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... \
python -m pytest tests/test_minio_integration.py
```

本次交付的实跑结果见 `evidence/tests.txt`（默认套件）与
`evidence/pg-integration.txt`（真实 PostgreSQL 16）。

| 证据文件 | 内容 | 实跑结果 |
| --- | --- | --- |
| `evidence/tests.txt` | `python -m pytest` 全量输出 | 90 passed, 5 skipped |
| `evidence/pg-integration.txt` | 真实 PostgreSQL 16.9 上迁移 + 全流程 + 部分唯一索引 | 3 passed |
| `evidence/http-smoke.txt` | uvicorn 真实端口 + 真实 ffprobe + 预签名 PUT + 去重，末尾附 psql 实况 | 通过，3 次上传后库里仍 1 行 |
| `evidence/ffprobe-sample.txt` | 3 分钟样本的 ffprobe 原始输出与摘要 | 180.000 秒 / 128kbps / 44100Hz |
| `evidence/grep-secrets.txt` | 验收 4 的源码体检 + 空环境启动失败 | 0 命中 |
| `evidence/minio-availability.txt` | 为什么本机没跑 MinIO（无 Docker、官方二进制 410） | 已记录 |
| `evidence/ci-run.txt` | GitHub Actions：真实 PostgreSQL 16 + S3 兼容存储 + uvicorn 冒烟；含 4 个 MinIO 镜像源的尝试与回退记录 | 全绿，集成 5 passed |

> 本机没有 Docker，本地跑时 `tests/test_minio_integration.py` 以 `S3_ENDPOINT_URL` 为开关
> 跳过（5 个 skip 里有 2 个来自它）；CI 上用 LocalStack 的 S3 实现真跑了同一组用例，
> 客户侧把 `S3_ENDPOINT_URL` 指向 MinIO 即可，代码与用例不变。默认套件用
> `tests/s3_stub.py`（会校验 `X-Amz-*` 与过期时间）替代本机对象存储。

## 密钥与 endpoint 检查（验收 4）

```bash
# 1) 源码正则体检（也固化成了测试）
grep -rnE "AKIA[0-9A-Z]{16}|https?://" app migrations || echo "no hits"
grep -rnE "(secret|access)[_-]?key[[:space:]]*[:=]" app migrations docker-compose.yml || echo "no hits"

# 2) 配置必须来自环境变量：空环境直接启动会失败
python -c "from app.config import Settings; Settings.from_env({})"
```

结果见 `evidence/grep-secrets.txt`：`app/` 与 `migrations/` 中既没有 endpoint 常量，
也没有凭据字面量；`Settings.from_env({})` 报出全部 5 个缺失变量。

## 设计取舍与对接点

- **sha256 放在 complete 同步算**：去重要求「写入前就知道 sha256」，否则同一次
  上传可能先落库再发现重复。所以 complete 用 1MiB 分块流式摘要（内存 O(1)），
  真正耗时的 `ffprobe` 探测仍走后台任务。300MB 上限保证单次摘要的有界耗时。
- **后台任务在 API 进程内**：`BackgroundTasks` 适合单实例与本单规模；多副本部署时
  应替换为队列（如 arq / Celery），`app/tasks.py` 里 `probe_from_storage()` 已是
  与队列无关的纯函数式入口，替换时只改入队那一行。
- **卡单补跑**：进程重启会丢掉内存任务，`python -m app.cli reap-stale --stale-minutes 30`
  把卡在 `processing` 超阈值的资产重新从存储取回探测（`tests/test_reaper.py` 覆盖）。
- **对接点**：鉴权/租户上下文由网关注入（本单只读 `X-Org-Id`/`X-Site-Id`/`X-Actor`）；
  上传成功后的「播客单集绑定」由栏目工单调用 `GET /{asset_id}` 取元数据，本单不写绑定表。
- **对象键**：`podcast/audio/<org_id>/<asset_id>/<安全文件名>`，天然隔离组织且避免覆盖。
