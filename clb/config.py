"""加载并校验 clb-config.yaml。

相对路径按配置文件所在目录解析，因此无论从哪个目录启动服务，行为都一致。
密钥本身只从环境变量（或仓库根目录 .env）读取，配置里只写环境变量名。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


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
    index_build_seconds: float = 3600.0

    @field_validator("extraction_seconds", "index_build_seconds")
    @classmethod
    def _positive_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("timeouts must be positive")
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


class CardModelSettings(BaseModel):
    """卡片生成 LLM 配置（支持 OpenAI 兼容与 Anthropic Messages 协议）。

    密钥由 api_key_env 指向的环境变量提供；protocol 差异隔离在 adapters/llm.py。
    """

    model_config = ConfigDict(extra="forbid")

    provider: str = "openai-compatible"
    base_url: str = "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
    api_key_env: str = "LLM_API_KEY"
    name: str = "qwen3.8-flash"
    version: str = "3.8"
    max_tokens: int = 8192
    timeout_seconds: float = 600.0
    json_mode: bool = True

    @field_validator("max_tokens")
    @classmethod
    def _positive_max_tokens(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("models.card.max_tokens must be positive")
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def _positive_model_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("models.card.timeout_seconds must be positive")
        return value


class EmbedModelSettings(BaseModel):
    """Embedding 服务配置（默认按 vLLM 的 OpenAI 兼容 /v1/embeddings 调用）。"""

    model_config = ConfigDict(extra="forbid")

    provider: str = "vllm"
    base_url: str = "http://127.0.0.1:8001/v1"
    api_key_env: str | None = None
    name: str = "Qwen3-Embedding-0.6B"
    version: str = "0.6B"
    dim: int = 1024
    batch_size: int = 16
    timeout_seconds: float = 60.0

    @field_validator("provider", "base_url", "name", "version")
    @classmethod
    def _non_empty_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("models.embed text fields must not be empty")
        return stripped

    @field_validator("api_key_env")
    @classmethod
    def _normalize_api_key_env(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("dim", "batch_size")
    @classmethod
    def _positive_int(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("models.embed dim/batch_size must be positive")
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def _positive_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("models.embed.timeout_seconds must be positive")
        return value


class SearchSettings(BaseModel):
    """切块、检索与问答上下文参数。

    切块参数变化会计入 config_hash，必须全量重建索引；``top_k_default``、
    ``top_k_max`` 与 ``qa_context_max_tokens`` 只影响查询和问答，不改变索引。
    ``qa_context_max_tokens`` 是 QA 送入模型的命中片段总 token 预算（按切块的
    ``estimate_tokens`` 口径估算），默认值覆盖默认 top_k 下的最坏情况
    （20 × 512 = 10240）。
    """

    model_config = ConfigDict(extra="forbid")

    chunk_max_tokens: int = 512
    chunk_overlap_tokens: int = 64
    top_k_default: int = 20
    top_k_max: int = 50
    qa_context_max_tokens: int = 12000

    @field_validator("chunk_max_tokens", "top_k_default", "top_k_max", "qa_context_max_tokens")
    @classmethod
    def _positive_int(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("search token/top-k settings must be positive")
        return value

    @field_validator("chunk_overlap_tokens")
    @classmethod
    def _non_negative_overlap(cls, value: int) -> int:
        if value < 0:
            raise ValueError("search.chunk_overlap_tokens must be >= 0")
        return value

    @model_validator(mode="after")
    def _consistent_limits(self) -> SearchSettings:
        if self.chunk_overlap_tokens >= self.chunk_max_tokens:
            raise ValueError("search.chunk_overlap_tokens must be < chunk_max_tokens")
        if self.top_k_default > self.top_k_max:
            raise ValueError("search.top_k_default must be <= top_k_max")
        if self.qa_context_max_tokens < self.chunk_max_tokens:
            raise ValueError("search.qa_context_max_tokens must be >= chunk_max_tokens")
        return self


class ModelsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card: CardModelSettings = Field(default_factory=CardModelSettings)
    embed: EmbedModelSettings = Field(default_factory=EmbedModelSettings)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: DatabaseSettings
    storage: StorageSettings
    domains: list[str] = Field(default_factory=list)
    uploads: UploadSettings = Field(default_factory=UploadSettings)
    extraction: ExtractionSettings = Field(default_factory=ExtractionSettings)
    models: ModelsSettings = Field(default_factory=ModelsSettings)
    search: SearchSettings = Field(default_factory=SearchSettings)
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


_ENV_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env_placeholders(value: Any) -> Any:
    """递归展开配置中的 ${VAR} 占位符；缺少环境变量时给出明确错误。"""
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in os.environ:
                raise ValueError(f"environment variable {name} is not set")
            return os.environ[name]

        return _ENV_PLACEHOLDER_RE.sub(replace, value)
    if isinstance(value, list):
        return [_expand_env_placeholders(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env_placeholders(item) for key, item in value.items()}
    return value


def load_settings(path: Path | None = None) -> Settings:
    cfg_path = path or config_path()
    if not cfg_path.exists():
        raise FileNotFoundError(f"config file not found: {cfg_path}")

    raw_data: Any = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    try:
        data = _expand_env_placeholders(raw_data)
        settings = Settings.model_validate(data)
    except ValueError as exc:
        raise ValueError(f"invalid config {cfg_path}: {exc}") from exc

    # 部署时可用 EMBED_BASE_URL 覆盖配置里的默认地址（SSH 隧道/内网地址切换）。
    embed_base_url = os.environ.get("EMBED_BASE_URL", "").strip()
    if embed_base_url:
        settings.models.embed.base_url = embed_base_url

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
