"""加载并校验 clb-config.yaml。

相对路径按配置文件所在目录解析，因此无论从哪个目录启动服务，行为都一致。
密钥本身只从环境变量（或仓库根目录 .env）读取，配置里只写环境变量名。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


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


class UploadSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_bytes: int = 200 * 1024 * 1024
    roles: list[str] = Field(default_factory=lambda: ["pdf", "supplement", "dataset", "code"])

    @field_validator("max_bytes")
    @classmethod
    def _positive_max_bytes(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("uploads.max_bytes must be positive")
        return value


class ExtractionSettings(BaseModel):
    """MinerU 精准解析 API 的调用参数（密钥仍由 api_key_env 指向的环境变量提供）。"""

    model_config = ConfigDict(extra="forbid")

    provider: str = "mineru"
    base_url: str = "https://mineru.net"
    api_key_env: str = "MINERU_API_KEY"
    model_version: str = "pipeline"
    is_ocr: bool = False
    enable_formula: bool = True
    enable_table: bool = True
    language: str = "en"
    poll_interval_seconds: float = 5.0
    http_timeout_seconds: float = 60.0

    @field_validator("poll_interval_seconds", "http_timeout_seconds")
    @classmethod
    def _positive_number(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("extraction timeout/interval must be positive")
        return value


class TimeoutSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extraction_seconds: float = 1800.0

    @field_validator("extraction_seconds")
    @classmethod
    def _positive_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("timeouts.extraction_seconds must be positive")
        return value


class FailureSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_auto_attempts: int = 3
    backoff_seconds: list[int] = Field(default_factory=lambda: [30, 120, 600])

    @field_validator("max_auto_attempts")
    @classmethod
    def _positive_attempts(cls, value: int) -> int:
        if value < 1:
            raise ValueError("failure.max_auto_attempts must be >= 1")
        return value


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: DatabaseSettings
    storage: StorageSettings
    domains: list[str] = Field(default_factory=list)
    uploads: UploadSettings = Field(default_factory=UploadSettings)
    extraction: ExtractionSettings = Field(default_factory=ExtractionSettings)
    timeouts: TimeoutSettings = Field(default_factory=TimeoutSettings)
    failure: FailureSettings = Field(default_factory=FailureSettings)


def config_path() -> Path:
    """返回配置文件路径（可用环境变量 CLB_CONFIG 覆盖默认值）。"""
    raw = os.environ.get("CLB_CONFIG", "clb-config.yaml")
    return Path(raw).expanduser().resolve()


def repo_root() -> Path:
    """返回仓库根目录（clb 包的上一级）。"""
    return Path(__file__).resolve().parents[1]


def load_env_file(path: Path | None = None) -> None:
    """把 .env 中的 KEY=VALUE 载入环境变量；已存在的环境变量不覆盖。

    只解析简单的 KEY=VALUE 行，支持 `export ` 前缀和成对引号；不引入额外依赖。
    """
    env_path = path or (repo_root() / ".env")
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _resolve(base: Path, path: Path) -> Path:
    return path if path.is_absolute() else (base / path).resolve()


def load_settings(path: Path | None = None) -> Settings:
    cfg_path = path or config_path()
    if not cfg_path.exists():
        raise FileNotFoundError(f"config file not found: {cfg_path}")

    data: Any = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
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
