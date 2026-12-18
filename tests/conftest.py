"""pytest 公共夹具：临时 SQLite（跑 Alembic）、配置与固定样本。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from support import SAMPLE_PDF_BYTES, FakeLLM, build_sample_zip_bytes, make_card_output

from clb.adapters.extractors.base import ExtractResult
from clb.adapters.extractors.mineru import parse_mineru_zip
from clb.config import DatabaseSettings, Settings, StorageSettings
from clb.db.engine import create_db_engine
from clb.db.sessions import make_session_factory


@pytest.fixture
def migrated_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "data" / "clb.db"
    monkeypatch.setenv("CLB_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    root = Path(__file__).resolve().parents[1]
    command.upgrade(Config(str(root / "alembic.ini")), "head")
    return db_path


@pytest.fixture
def settings(migrated_db_path: Path, tmp_path: Path) -> Settings:
    return Settings(
        database=DatabaseSettings(path=migrated_db_path),
        storage=StorageSettings(
            incoming_root=tmp_path / "data" / "incoming",
            raw_root=tmp_path / "data" / "raw",
            extracted_root=tmp_path / "data" / "extracted",
            vector_root=tmp_path / "data" / "vector",
            distilled_root=tmp_path / "data" / "distilled",
        ),
        domains=["antibody-design", "transferrin-receptor"],
    )


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    db_engine = create_db_engine(settings)
    try:
        yield db_engine
    finally:
        db_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return make_session_factory(engine)


@pytest.fixture
def sample_pdf_bytes() -> bytes:
    return SAMPLE_PDF_BYTES


@pytest.fixture
def sample_zip_bytes() -> bytes:
    return build_sample_zip_bytes()


@pytest.fixture
def sample_result(sample_zip_bytes: bytes) -> ExtractResult:
    return parse_mineru_zip(sample_zip_bytes)


@pytest.fixture
def sample_card_output() -> dict[str, object]:
    return make_card_output()


@pytest.fixture
def fake_llm(sample_card_output: dict[str, object]) -> FakeLLM:
    return FakeLLM(sample_card_output)
