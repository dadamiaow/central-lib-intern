"""Alembic 迁移环境：读取数据库地址并注册 ORM 元数据。

数据库地址优先取环境变量 CLB_DATABASE_URL，其次读取 clb-config.yaml。
"""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

import clb.db.models  # noqa: F401  # 导入模型，确保 17 张表都注册到 Base.metadata
from clb.config import load_settings
from clb.db.base import Base

config = context.config

if config.config_file_name is not None:
    # 迁移命令不应关闭同进程里已有的应用 logger（测试和嵌入式调用会复用进程）
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def database_url() -> str:
    """返回本次迁移使用的 SQLite 地址。"""
    override = os.environ.get("CLB_DATABASE_URL")
    if override:
        return override
    settings = load_settings()
    return f"sqlite:///{settings.database.path.as_posix()}"


def _ensure_sqlite_parent(url: str) -> None:
    """SQLite 文件所在目录不存在时先创建，避免迁移报 unable to open database file。"""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database and parsed.database != ":memory:":
        Path(parsed.database).expanduser().parent.mkdir(parents=True, exist_ok=True)


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连接数据库。"""
    url = database_url()
    _ensure_sqlite_parent(url)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连接数据库并执行迁移。"""
    section = config.get_section(config.config_ini_section, {})
    url = database_url()
    _ensure_sqlite_parent(url)
    section["sqlalchemy.url"] = url
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
