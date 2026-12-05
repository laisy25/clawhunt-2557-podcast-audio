"""数据库基类与引擎/会话工厂。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    """所有 ORM 模型的声明式基类。"""


def make_engine(url: str, **kwargs: Any) -> Engine:
    """构造 Engine；SQLite（测试用）走 StaticPool 以便内存库跨连接共享。"""
    options: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        options.pop("pool_pre_ping", None)
        options.setdefault("connect_args", {"check_same_thread": False})
        if ":memory:" in url:
            from sqlalchemy.pool import StaticPool

            options.setdefault("poolclass", StaticPool)
    options.update(kwargs)
    return create_engine(url, **options)


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True, autoflush=False)


def create_all(engine: Engine) -> None:
    """测试与本地快速启动用；生产路径走 Alembic 迁移。"""
    from app import models  # noqa: F401  确保模型已注册到 Base.metadata

    Base.metadata.create_all(engine)
