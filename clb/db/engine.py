"""SQLite 引擎与连接级 PRAGMA 设置。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

from clb.config import Settings


def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    """每个 SQLite 连接建立后执行 PRAGMA。

    - foreign_keys=ON：让外键约束真正生效（SQLite 默认关闭）；
    - journal_mode=WAL：读写互不阻塞，适合单机多线程；
    - busy_timeout=5000：写锁冲突时最多等 5 秒而不是立刻报错。
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_db_engine(settings: Settings) -> Engine:
    """按配置创建 SQLite 引擎，并注册 PRAGMA 监听器。"""
    settings.database.path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{settings.database.path.as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine
