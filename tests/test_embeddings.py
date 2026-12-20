"""Embedding 适配器与配置测试（不访问网络）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from clb.adapters.embeddings import (
    EmbeddingError,
    EmbeddingResponseError,
    VllmEmbeddingClient,
    create_embedder,
)
from clb.config import EmbedModelSettings, load_settings


def _settings(**overrides: Any) -> EmbedModelSettings:
    values: dict[str, Any] = {
        "base_url": "http://embed.test/v1",
        "name": "Qwen3-Embedding-0.6B",
        "version": "0.6B",
        "dim": 3,
        "batch_size": 2,
        "timeout_seconds": 5,
        "api_key_env": None,
    }
    values.update(overrides)
    return EmbedModelSettings(**values)


def _embedding_response(vectors: list[list[float]], *, reverse_indices: bool = False) -> Any:
    if reverse_indices:
        data = [
            {"object": "embedding", "index": i, "embedding": vector}
            for i, vector in reversed(list(enumerate(vectors)))
        ]
    else:
        data = [
            {"object": "embedding", "index": i, "embedding": vector}
            for i, vector in enumerate(vectors)
        ]
    return httpx.Response(200, json={"object": "list", "data": data, "model": "embed"})


def test_embed_sends_openai_compatible_request_and_orders_results() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _embedding_response([[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]], reverse_indices=True)

    client = VllmEmbeddingClient(_settings(), transport=httpx.MockTransport(handler))
    result = client.embed(["first", "second"])

    assert result == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == "http://embed.test/v1/embeddings"
    assert request.headers["content-type"] == "application/json"
    assert "authorization" not in request.headers
    assert json.loads(request.content) == {
        "model": "Qwen3-Embedding-0.6B",
        "input": ["first", "second"],
    }


def test_embed_builds_endpoint_and_optional_bearer_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_EMBED_KEY", "embed-secret")
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        assert request.headers["authorization"] == "Bearer embed-secret"
        return _embedding_response([[1.0, 2.0, 3.0]])

    settings = _settings(base_url="http://embed.test:8000", api_key_env="TEST_EMBED_KEY")
    client = VllmEmbeddingClient(settings, transport=httpx.MockTransport(handler))
    assert client.embed(["text"]) == [[1.0, 2.0, 3.0]]
    assert urls == ["http://embed.test:8000/v1/embeddings"]

    already_v1 = VllmEmbeddingClient(
        _settings(base_url="http://embed.test/v1/", api_key_env="TEST_EMBED_KEY"),
        transport=httpx.MockTransport(handler),
    )
    already_v1.embed(["text"])
    assert urls[-1] == "http://embed.test/v1/embeddings"

    explicit = VllmEmbeddingClient(
        _settings(
            base_url="http://embed.test/custom/embeddings",
            api_key_env="TEST_EMBED_KEY",
        ),
        transport=httpx.MockTransport(handler),
    )
    explicit.embed(["text"])
    assert urls[-1] == "http://embed.test/custom/embeddings"


def test_embed_empty_texts_does_not_call_transport() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _embedding_response([])

    client = VllmEmbeddingClient(_settings(), transport=httpx.MockTransport(handler))
    assert client.embed([]) == []
    assert calls == 0


def test_embed_errors_do_not_leak_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_EMBED_KEY", raising=False)
    client = VllmEmbeddingClient(
        _settings(api_key_env="TEST_EMBED_KEY"),
        transport=httpx.MockTransport(lambda _request: None),
    )
    with pytest.raises(EmbeddingError, match="TEST_EMBED_KEY"):
        client.embed(["text"])

    monkeypatch.setenv("TEST_EMBED_KEY", "super-secret")

    def error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "service overloaded"}})

    error_client = VllmEmbeddingClient(
        _settings(api_key_env="TEST_EMBED_KEY"),
        transport=httpx.MockTransport(error_handler),
    )
    with pytest.raises(EmbeddingError, match="HTTP 503") as exc_info:
        error_client.embed(["text"])
    assert "service overloaded" in str(exc_info.value)
    assert "super-secret" not in str(exc_info.value)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_client = VllmEmbeddingClient(
        _settings(api_key_env=None), transport=httpx.MockTransport(timeout_handler)
    )
    with pytest.raises(EmbeddingError, match="timed out"):
        timeout_client.embed(["text"])


def test_embed_validates_response_shape_count_and_dimension() -> None:
    def run(response: Any) -> None:
        client = VllmEmbeddingClient(
            _settings(),
            transport=httpx.MockTransport(lambda _request: response),
        )
        client.embed(["a", "b"])

    with pytest.raises(EmbeddingResponseError, match="data list"):
        run(httpx.Response(200, json={"object": "list"}))
    with pytest.raises(EmbeddingResponseError, match="count mismatch"):
        run(_embedding_response([[0.1, 0.2, 0.3]]))
    with pytest.raises(EmbeddingResponseError, match="dimension mismatch"):
        run(_embedding_response([[0.1, 0.2], [0.3, 0.4]]))
    with pytest.raises(EmbeddingResponseError, match="invalid indices"):
        run(
            httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 1, "embedding": [0.1, 0.2, 0.3]},
                        {"index": 1, "embedding": [0.4, 0.5, 0.6]},
                    ]
                },
            )
        )
    with pytest.raises(EmbeddingResponseError, match="non-numeric"):
        run(
            httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 0, "embedding": [0.1, "x", 0.3]},
                        {"index": 1, "embedding": [0.4, 0.5, 0.6]},
                    ]
                },
            )
        )
    with pytest.raises(EmbeddingResponseError, match="non-finite"):
        run(
            httpx.Response(
                200,
                content=(
                    b'{"data":[{"index":0,"embedding":[0.1,NaN,0.3]},'
                    b'{"index":1,"embedding":[0.4,0.5,0.6]}]}'
                ),
                headers={"content-type": "application/json"},
            )
        )
    with pytest.raises(EmbeddingResponseError, match="non-JSON"):
        run(httpx.Response(200, content=b"not json"))


def test_create_embedder_dispatches_by_provider() -> None:
    assert isinstance(create_embedder(_settings()), VllmEmbeddingClient)
    assert isinstance(
        create_embedder(_settings(provider="openai-compatible")),
        VllmEmbeddingClient,
    )
    with pytest.raises(ValueError, match="unsupported embedding provider"):
        create_embedder(_settings(provider="unknown"))


def test_embed_model_config_defaults_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    defaults = EmbedModelSettings()
    assert defaults.provider == "vllm"
    assert defaults.name == "Qwen3-Embedding-0.6B"
    assert defaults.version == "0.6B"
    assert defaults.dim == 1024
    assert defaults.batch_size == 16
    assert defaults.timeout_seconds == 60

    cfg = tmp_path / "clb-config.yaml"
    cfg.write_text(
        """
database:
  path: ./data/clb.db
storage:
  incoming_root: ./data/incoming
  raw_root: ./data/raw
  extracted_root: ./data/extracted
  vector_root: ./data/vector
  distilled_root: ./data/distilled
models:
  embed:
    base_url: "${EMBED_BASE_URL}"
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("EMBED_BASE_URL", "http://env-embed.test/v1")
    loaded = load_settings(cfg)
    assert loaded.models.embed.base_url == "http://env-embed.test/v1"

    monkeypatch.setenv("EMBED_BASE_URL", "http://override.test/v1")
    cfg.write_text(
        """
database:
  path: ./data/clb.db
storage:
  incoming_root: ./data/incoming
  raw_root: ./data/raw
  extracted_root: ./data/extracted
  vector_root: ./data/vector
  distilled_root: ./data/distilled
models:
  embed:
    base_url: http://literal.test/v1
""".strip(),
        encoding="utf-8",
    )
    overridden = load_settings(cfg)
    assert overridden.models.embed.base_url == "http://override.test/v1"

    monkeypatch.delenv("EMBED_BASE_URL")
    cfg.write_text(
        """
database:
  path: ./data/clb.db
storage:
  incoming_root: ./data/incoming
  raw_root: ./data/raw
  extracted_root: ./data/extracted
  vector_root: ./data/vector
  distilled_root: ./data/distilled
models:
  embed:
    base_url: "${EMBED_BASE_URL}"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="EMBED_BASE_URL"):
        load_settings(cfg)

    cfg.write_text(
        """
database:
  path: ./data/clb.db
storage:
  incoming_root: ./data/incoming
  raw_root: ./data/raw
  extracted_root: ./data/extracted
  vector_root: ./data/vector
  distilled_root: ./data/distilled
models:
  embed:
    base_url: http://literal.test/v1
    dim: 0
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid config"):
        load_settings(cfg)
