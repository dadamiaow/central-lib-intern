"""Embedding 适配器：一次调用外部 Embedding 服务并返回同顺序向量。

默认按 vLLM/OpenAI 兼容的 ``POST /v1/embeddings`` 协议实现，只做一次请求；
超时、非 2xx、响应结构/数量/维度不合法都抛 ``EmbeddingError``，不做隐藏重试；
失败记录与索引构建状态由领域层负责。
"""

from __future__ import annotations

import hashlib
import math
import os
import random
from typing import Any, Protocol

import httpx

from clb.config import EmbedModelSettings


class EmbeddingError(RuntimeError):
    """Embedding 调用失败（网络、超时、非 2xx 或密钥缺失）。"""


class EmbeddingResponseError(EmbeddingError):
    """Embedding 响应结构、数量或维度不符合契约。"""


class Embedder(Protocol):
    """Embedding 适配器统一接口：输入文本数组，返回同顺序向量数组。"""

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _error_summary(response: httpx.Response) -> str:
    """提取上游错误摘要，最多 300 字，不包含请求体与密钥。"""
    try:
        data = response.json()
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    error = data.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("type")
    else:
        message = data.get("message")
    return str(message)[:300] if message else ""


def _api_key(settings: EmbedModelSettings) -> str | None:
    env_name = settings.api_key_env
    if env_name is None:
        return None
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise EmbeddingError(
            f"missing embedding API key: environment variable {env_name} is not set"
        )
    return value


def _embedding_endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/embeddings"):
        return base
    if base.endswith("/v1"):
        return f"{base}/embeddings"
    return f"{base}/v1/embeddings"


def _ordered_data(data: list[Any]) -> list[Any]:
    """按 OpenAI 响应的 index 排序；没有 index 时保持返回顺序。"""
    if data and all(
        isinstance(item, dict)
        and isinstance(item.get("index"), int)
        and not isinstance(item.get("index"), bool)
        for item in data
    ):
        indices = [item["index"] for item in data]
        if sorted(indices) != list(range(len(data))):
            raise EmbeddingResponseError("embedding response has invalid indices")
        return [item for _, item in sorted(zip(indices, data, strict=True), key=lambda p: p[0])]
    return list(data)


class VllmEmbeddingClient:
    """vLLM / OpenAI 兼容 embeddings 接口客户端。"""

    def __init__(
        self,
        settings: EmbedModelSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        headers = {"content-type": "application/json", "accept": "application/json"}
        key = _api_key(self._settings)
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        payload: dict[str, Any] = {"model": self._settings.name, "input": texts}
        client_kwargs: dict[str, Any] = {"timeout": httpx.Timeout(self._settings.timeout_seconds)}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            with httpx.Client(**client_kwargs) as client:
                response = client.post(
                    _embedding_endpoint(self._settings.base_url),
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise EmbeddingError(
                f"embedding request timed out after {self._settings.timeout_seconds} seconds"
            ) from exc
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"embedding request failed: {type(exc).__name__}") from exc

        if not 200 <= response.status_code < 300:
            summary = _error_summary(response)
            detail = f": {summary}" if summary else ""
            raise EmbeddingError(f"embedding request failed: HTTP {response.status_code}{detail}")

        try:
            body = response.json()
        except ValueError as exc:
            raise EmbeddingResponseError("embedding service returned non-JSON response") from exc
        if not isinstance(body, dict):
            raise EmbeddingResponseError("embedding response must be a JSON object")
        data = body.get("data")
        if not isinstance(data, list):
            raise EmbeddingResponseError("embedding response missing data list")
        if len(data) != len(texts):
            raise EmbeddingResponseError(
                f"embedding count mismatch: expected {len(texts)}, got {len(data)}"
            )

        vectors: list[list[float]] = []
        for item in _ordered_data(data):
            raw = item.get("embedding") if isinstance(item, dict) else item
            if not isinstance(raw, list):
                raise EmbeddingResponseError("embedding item is not a float list")
            if len(raw) != self._settings.dim:
                raise EmbeddingResponseError(
                    f"embedding dimension mismatch: expected {self._settings.dim}, got {len(raw)}"
                )
            vector: list[float] = []
            for value in raw:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise EmbeddingResponseError("embedding contains a non-numeric value")
                numeric = float(value)
                if not math.isfinite(numeric):
                    raise EmbeddingResponseError("embedding contains a non-finite value")
                vector.append(numeric)
            vectors.append(vector)
        return vectors


def create_embedder(
    settings: EmbedModelSettings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> Embedder:
    """按配置的 provider 创建 Embedding 客户端。"""
    provider = settings.provider.strip().lower()
    if provider in {"vllm", "openai-compatible", "openai", "compatible"}:
        return VllmEmbeddingClient(settings, transport=transport)
    raise ValueError(f"unsupported embedding provider: {settings.provider!r}")


def deterministic_vector(text: str, dim: int = 1024) -> list[float]:
    """测试用确定性单位向量：同一文本始终返回同一组经过 L2 归一化的浮点数。"""
    seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    values = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values]


class FakeEmbedder:
    """确定性 Embedding 替身：不访问网络，可注入错误或自定义返回值。"""

    def __init__(
        self,
        *,
        dim: int = 1024,
        error: Exception | None = None,
        vectors: list[list[float]] | None = None,
    ) -> None:
        self.dim = dim
        self.error = error
        self.vectors = vectors
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.error is not None:
            raise self.error
        if self.vectors is not None:
            return self.vectors
        return [deterministic_vector(text, self.dim) for text in texts]
