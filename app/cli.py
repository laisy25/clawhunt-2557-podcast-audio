"""命令行入口：建表 / 补跑卡住的任务。

用法：
    python -m app.cli upgrade-db
    python -m app.cli reap-stale --stale-minutes 30
    python -m app.cli probe-asset <asset_id>
"""

from __future__ import annotations

import argparse
import sys
import uuid

from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.storage import S3Storage
from app.tasks import probe_from_storage, reap_stale


def _bootstrap():
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    storage = S3Storage(settings)
    return settings, engine, session_factory, storage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("upgrade-db", help="按 ORM 元数据建表（生产请用 alembic upgrade head）")

    reap = sub.add_parser("reap-stale", help="补跑卡在 processing 的资产")
    reap.add_argument("--stale-minutes", type=int, default=30)

    probe = sub.add_parser("probe-asset", help="对单个资产重新下载并探测")
    probe.add_argument("asset_id")

    args = parser.parse_args(argv)
    settings, engine, session_factory, storage = _bootstrap()

    if args.command == "upgrade-db":
        from app import models  # noqa: F401

        Base.metadata.create_all(engine)
        print("ok: 已按 ORM 元数据建表")
        return 0

    if args.command == "reap-stale":
        count = reap_stale(
            session_factory, storage, settings, stale_minutes=args.stale_minutes
        )
        print(f"ok: 补跑 {count} 条资产")
        return 0

    if args.command == "probe-asset":
        try:
            asset_id = uuid.UUID(args.asset_id)
        except ValueError:
            print(f"非法 asset_id: {args.asset_id}", file=sys.stderr)
            return 2
        asset = probe_from_storage(session_factory, storage, settings, asset_id)
        if asset is None:
            print("资产不存在", file=sys.stderr)
            return 1
        print(f"ok: {asset.id} status={asset.status} duration_sec={asset.duration_sec}")
        return 0

    parser.error("未知命令")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
