from pathlib import Path

p = Path("README.md")
t = p.read_text(encoding="utf-8")
pairs = [
    ("| `evidence/tests.txt` | `python -m pytest` 全量输出 | 88 passed, 5 skipped |",
     "| `evidence/tests.txt` | `python -m pytest` 全量输出 | 90 passed, 5 skipped |"),
    ("> 本机没有 Docker，本地跑时 `tests/test_minio_integration.py` 以 `S3_ENDPOINT_URL` 为开关",
     "> 本机没有 Docker，本地跑时 `tests/test_minio_integration.py` 以 `S3_ENDPOINT_URL` 为开关"),
    ("坏文件重复上传（`failed`）不受该索引约束，保留多条便于排查。",
     "坏文件重复上传（`failed`）不受该索引约束，保留多条便于排查。\n"
     "后台任务的并发窗口（两条 complete 同时通过去重查询，先后置 ready）由\n"
     "`tests/test_probe_conflict.py` 覆盖：先到者 ready，后者命中唯一索引后降级为\n"
     "`failed` 并写 `duplicate_of:<id>`，同组织同文件仍只有一条可用记录。"),
]
for old, new in pairs:
    if old not in t:
        print("MISS:", old[:50])
    t = t.replace(old, new)
p.write_text(t, encoding="utf-8", newline="\n")
print("ok")
