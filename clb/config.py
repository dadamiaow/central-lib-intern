"""加载并校验 clb-config.yaml。

相对路径按配置文件所在目录解析，因此无论从哪个目录启动服务，行为都一致。
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class DatabaseSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path


class StorageSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incoming_root: Path
    raw_root: Path
    extracted_root: Path
    vector_root: Path
    distilled_root: Path


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: DatabaseSettings
    storage: StorageSettings
    domains: list[str] = Field(default_factory=list)


def config_path() -> Path:
    """返回配置文件路径（可用环境变量 CLB_CONFIG 覆盖默认值）。"""
    raw = os.environ.get("CLB_CONFIG", "clb-config.yaml")
    return Path(raw).expanduser().resolve()


def _resolve(base: Path, path: Path) -> Path:
    return path if path.is_absolute() else (base / path).resolve()


def load_settings(path: Path | None = None) -> Settings:
    cfg_path = path or config_path()
    if not cfg_path.exists():
        raise FileNotFoundError(f"config file not found: {cfg_path}")

    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    try:
        settings = Settings.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"invalid config {cfg_path}: {exc}") from exc

    base = cfg_path.parent
    settings.database.path = _resolve(base, settings.database.path)
    settings.storage.incoming_root = _resolve(base, settings.storage.incoming_root)
    settings.storage.raw_root = _resolve(base, settings.storage.raw_root)
    settings.storage.extracted_root = _resolve(base, settings.storage.extracted_root)
    settings.storage.vector_root = _resolve(base, settings.storage.vector_root)
    settings.storage.distilled_root = _resolve(base, settings.storage.distilled_root)
    return settings


def ensure_storage_dirs(settings: Settings) -> None:
    """创建配置中的目录；任一目录不可写时立即报错。"""
    directories = [
        settings.database.path.parent,
        settings.storage.incoming_root,
        settings.storage.raw_root,
        settings.storage.extracted_root,
        settings.storage.vector_root,
        settings.storage.distilled_root,
    ]
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
        if not os.access(directory, os.W_OK):
            raise PermissionError(f"directory is not writable: {directory}")
