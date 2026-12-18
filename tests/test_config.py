from pathlib import Path

import pytest

from clb.config import ensure_storage_dirs, load_settings


def _write_config(path: Path) -> None:
    path.write_text(
        """
database:
  path: ./data/clb.db
storage:
  incoming_root: ./data/incoming
  raw_root: ./data/raw
  extracted_root: ./data/extracted
  vector_root: ./data/vector
  distilled_root: ./data/distilled
domains:
  - antibody-design
""".strip(),
        encoding="utf-8",
    )


def test_relative_paths_resolve_against_config_file(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(cfg)

    settings = load_settings(cfg)

    assert settings.database.path == tmp_path / "data" / "clb.db"
    assert settings.storage.raw_root == tmp_path / "data" / "raw"
    assert settings.domains == ["antibody-design"]


def test_ensure_storage_dirs_creates_directories(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(cfg)
    settings = load_settings(cfg)

    ensure_storage_dirs(settings)

    assert settings.storage.extracted_root.is_dir()
    assert settings.database.path.parent.is_dir()


def test_missing_required_section_is_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    cfg.write_text("domains: []\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid config"):
        load_settings(cfg)


def test_unknown_config_key_is_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(cfg)
    cfg.write_text(cfg.read_text(encoding="utf-8") + "\nunknown_key: 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid config"):
        load_settings(cfg)
