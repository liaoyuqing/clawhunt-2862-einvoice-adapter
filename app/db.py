"""数据库引擎与会话：连接串只来自环境变量。"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _sqlite_fk_pragma(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def build_engine(database_url: str) -> Engine:
    """按 URL 建引擎；内存 SQLite 需要 StaticPool 才能在会话间共享。"""
    kwargs: dict[str, object] = {"pool_pre_ping": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if ":memory:" in database_url or database_url in {"sqlite://"}:
            kwargs["poolclass"] = StaticPool
    engine = create_engine(database_url, **kwargs)
    if database_url.startswith("sqlite"):
        event.listen(engine, "connect", _sqlite_fk_pragma)
    return engine


def configure(database_url: str) -> Engine:
    """配置进程级引擎（测试与启动时显式调用）。"""
    global _engine, _session_factory
    _engine = build_engine(database_url)
    _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("数据库未配置：请先调用 configure() 或设置 INVOICE_DATABASE_URL")
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        raise RuntimeError("数据库未配置：请先调用 configure() 或设置 INVOICE_DATABASE_URL")
    return _session_factory


def create_schema(engine: Engine | None = None) -> None:
    """建表（本地/测试用；生产用 Alembic）。"""
    target = engine or get_engine()
    Base.metadata.create_all(target)


def drop_schema(engine: Engine | None = None) -> None:
    target = engine or get_engine()
    Base.metadata.drop_all(target)


@contextmanager
def session_scope() -> Iterator[Session]:
    """事务边界：正常提交，异常回滚。"""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI 依赖。"""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()
