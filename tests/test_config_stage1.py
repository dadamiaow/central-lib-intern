"""阶段 1 新增配置段与 .env 载入测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from clb.config import load_env_file, load_settings


def _write_config(path: Path, extra: str = "") -> None:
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
""".strip()
        + extra,
        encoding="utf-8",
    )


def test_stage1_sections_have_defaults_and_parse_values(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(cfg)
    defaults = load_settings(cfg)
    assert defaults.uploads.max_bytes == 200 * 1024 * 1024
    assert defaults.uploads.roles == ["pdf", "supplement", "dataset", "code"]
    assert defaults.extraction.base_url == "https://mineru.net"
    assert defaults.extraction.api_key_env == "MINERU_API_KEY"
    assert defaults.extraction.model_version == "pipeline"
    assert defaults.extraction.is_ocr is False
    assert defaults.timeouts.extraction_seconds == 1800
    assert defaults.failure.max_auto_attempts == 3
    assert defaults.failure.backoff_seconds == [30, 120, 600]
    assert defaults.models.card.provider == "openai-compatible"
    assert (
        defaults.models.card.base_url
        == "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
    )
    assert defaults.models.card.api_key_env == "LLM_API_KEY"
    assert defaults.models.card.name == "qwen3.8-flash"
    assert defaults.models.card.timeout_seconds == 600
    assert defaults.models.card.json_mode is True
    assert defaults.search.chunk_max_tokens == 512
    assert defaults.search.chunk_overlap_tokens == 64
    assert defaults.search.top_k_default == 20
    assert defaults.search.top_k_max == 50
    assert defaults.search.qa_context_max_tokens == 12000

    _write_config(
        cfg,
        """
uploads:
  max_bytes: 1024
  roles: [pdf]
extraction:
  base_url: https://example.test
  api_key_env: TEST_MINERU_KEY
  model_version: vlm
  is_ocr: true
  enable_formula: false
  enable_table: false
  language: zh
  poll_interval_seconds: 1
  http_timeout_seconds: 10
models:
  card:
    provider: anthropic
    base_url: https://llm.test/apps/anthropic
    api_key_env: TEST_LLM_KEY
    name: test-model
    version: "1"
    max_tokens: 2048
    timeout_seconds: 30
    json_mode: false
timeouts:
  extraction_seconds: 60
failure:
  max_auto_attempts: 2
  backoff_seconds: [5, 10]
""",
    )
    loaded = load_settings(cfg)
    assert loaded.uploads.max_bytes == 1024
    assert loaded.uploads.roles == ["pdf"]
    assert loaded.extraction.base_url == "https://example.test"
    assert loaded.extraction.api_key_env == "TEST_MINERU_KEY"
    assert loaded.extraction.model_version == "vlm"
    assert loaded.extraction.is_ocr is True
    assert loaded.extraction.language == "zh"
    assert loaded.models.card.provider == "anthropic"
    assert loaded.models.card.base_url == "https://llm.test/apps/anthropic"
    assert loaded.models.card.api_key_env == "TEST_LLM_KEY"
    assert loaded.models.card.name == "test-model"
    assert loaded.models.card.max_tokens == 2048
    assert loaded.models.card.timeout_seconds == 30
    assert loaded.models.card.json_mode is False
    assert loaded.timeouts.extraction_seconds == 60
    assert loaded.failure.max_auto_attempts == 2
    assert loaded.failure.backoff_seconds == [5, 10]


def test_invalid_upload_limit_is_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(cfg, "\nuploads:\n  max_bytes: 0\n")
    with pytest.raises(ValueError, match="invalid config"):
        load_settings(cfg)


def test_qa_context_budget_must_cover_at_least_one_chunk(tmp_path: Path) -> None:
    cfg = tmp_path / "clb-config.yaml"
    _write_config(
        cfg,
        "\nsearch:\n  chunk_max_tokens: 512\n  qa_context_max_tokens: 100\n",
    )
    with pytest.raises(ValueError, match="invalid config"):
        load_settings(cfg)


def test_repo_config_file_is_valid() -> None:
    root = Path(__file__).resolve().parents[1]
    settings = load_settings(root / "clb-config.yaml")
    assert settings.extraction.provider == "mineru"
    assert settings.uploads.max_bytes == 209715200
    assert settings.models.card.provider == "openai-compatible"
    assert settings.models.card.api_key_env == "LLM_API_KEY"
    assert settings.models.card.name == "qwen3.8-flash"
    assert settings.models.embed.provider == "vllm"
    assert settings.models.embed.name == "Qwen3-Embedding-0.6B"
    assert settings.models.embed.dim == 1024
    assert settings.models.embed.batch_size == 16
    assert settings.search.chunk_max_tokens == 512
    assert settings.search.chunk_overlap_tokens == 64
    assert settings.search.top_k_default == 20
    assert settings.search.top_k_max == 50
    assert settings.search.qa_context_max_tokens == 12000


def test_load_env_file_does_not_override_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# comment\nMINERU_API_KEY="from-file"\nexport OTHER_KEY=from-file-2\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("MINERU_API_KEY", raising=False)
    monkeypatch.setenv("OTHER_KEY", "from-env")

    load_env_file(env_file)

    assert os.environ["MINERU_API_KEY"] == "from-file"
    assert os.environ["OTHER_KEY"] == "from-env"
