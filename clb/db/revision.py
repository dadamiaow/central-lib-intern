"""启动时检查数据库迁移版本是否最新（工程规范 §6.2）。"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine


def alembic_config_path() -> Path:
    """返回仓库根目录的 alembic.ini 路径。"""
    return Path(__file__).resolve().parents[2] / "alembic.ini"


def get_head_revision() -> str:
    """读取迁移脚本目录里唯一的 head 修订号。"""
    cfg = Config(str(alembic_config_path()))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"预期只有一个 Alembic head，实际为: {heads}")
    return heads[0]


def ensure_db_at_head(engine: Engine) -> None:
    """数据库版本不是最新时拒绝启动，并提示执行 alembic upgrade head。"""
    head = get_head_revision()
    with engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current != head:
        raise RuntimeError(
            f"数据库迁移版本为 {current!r}，最新版本应为 {head!r}；"
            "请先执行 `alembic upgrade head` 再启动服务"
        )
