"""数据库迁移、约束与引擎 PRAGMA 的测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from clb.config import DatabaseSettings, Settings, StorageSettings
from clb.db.engine import create_db_engine
from clb.db.revision import ensure_db_at_head

EXPECTED_TABLES = {
    "intake",
    "papers",
    "files",
    "extractions",
    "cards",
    "anchors",
    "card_chunks",
    "card_vectors",
    "checks",
    "reviews",
    "projects",
    "project_papers",
    "index_builds",
    "chat_log",
    "subscriptions",
    "failures",
    "backups",
}


def _migrate(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """在临时 SQLite 文件上执行全部迁移。"""
    monkeypatch.setenv("CLB_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    command.upgrade(cfg, "head")


def _settings(db_path: Path, tmp_path: Path) -> Settings:
    return Settings(
        database=DatabaseSettings(path=db_path),
        storage=StorageSettings(
            incoming_root=tmp_path / "incoming",
            raw_root=tmp_path / "raw",
            extracted_root=tmp_path / "extracted",
            vector_root=tmp_path / "vector",
            distilled_root=tmp_path / "distilled",
        ),
    )


def test_migration_creates_all_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "clb.db"
    _migrate(db_path, monkeypatch)

    engine = create_db_engine(_settings(db_path, tmp_path))
    with engine.connect() as conn:
        tables = {
            row[0]
            for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'"))
        }
        partial_index = conn.execute(
            text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'index' AND name = 'uq_index_builds_current'"
            )
        ).scalar_one()
    engine.dispose()

    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables
    assert "WHERE is_current = 1" in partial_index


def test_sqlite_pragmas_are_applied(tmp_path: Path) -> None:
    db_path = tmp_path / "clb.db"
    engine = create_db_engine(_settings(db_path, tmp_path))
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        assert conn.execute(text("PRAGMA journal_mode")).scalar_one().lower() == "wal"
        assert conn.execute(text("PRAGMA busy_timeout")).scalar_one() == 5000
    engine.dispose()


def test_only_one_current_index_build_per_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "clb.db"
    _migrate(db_path, monkeypatch)
    engine = create_db_engine(_settings(db_path, tmp_path))
    insert = text(
        """
        INSERT INTO index_builds (
            id, target, is_current, scope, collection, embed_model, embed_version,
            embedding_dim, config_hash, started_at
        ) VALUES (
            :id, 'cards', 1, 'full', 'cards_1', 'm', 'v', 1024, 'h', '2026-12-18T00:00:00Z'
        )
        """
    )

    with engine.begin() as conn:
        conn.execute(insert, {"id": "01J00000000000000000000001"})

    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(insert, {"id": "01J00000000000000000000002"})
    engine.dispose()


def test_unmigrated_database_is_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "clb.db"
    engine = create_db_engine(_settings(db_path, tmp_path))
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        ensure_db_at_head(engine)
    engine.dispose()


def test_migrated_database_is_at_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "data" / "clb.db"
    _migrate(db_path, monkeypatch)
    engine = create_db_engine(_settings(db_path, tmp_path))
    ensure_db_at_head(engine)
    engine.dispose()
