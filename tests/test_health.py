from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from clb.config import DatabaseSettings, Settings, StorageSettings
from clb.main import create_app


def _migrate(db_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLB_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    root = Path(__file__).resolve().parents[1]
    command.upgrade(Config(str(root / "alembic.ini")), "head")


def test_healthz(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "data" / "clb.db"
    _migrate(db_path, monkeypatch)
    settings = Settings(
        database=DatabaseSettings(path=db_path),
        storage=StorageSettings(
            incoming_root=tmp_path / "data" / "incoming",
            raw_root=tmp_path / "data" / "raw",
            extracted_root=tmp_path / "data" / "extracted",
            vector_root=tmp_path / "data" / "vector",
            distilled_root=tmp_path / "data" / "distilled",
        ),
        domains=["antibody-design"],
    )
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
