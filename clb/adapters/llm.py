"""LLM 适配器：支持 OpenAI 兼容与 Anthropic Messages 两种协议。

适配器只负责一次外部调用：拼请求、校验 HTTP 响应、从文本内容中解析 JSON 对象。
结构校验、引文定位、状态与失败记录都由领域层完成；不做隐藏重试。
"""

from __future__ import annotations

import json
import os
from typing import Any, Protocol

import httpx

from clb.config import CardModelSettings

ANTHROPIC_VERSION = "2023-06-01"


class LLMError(RuntimeError):
    """LLM 调用失败（网络、超时、非 2xx 或密钥缺失）。"""


class LLMResponseFormatError(LLMError):
    """LLM 响应内容为空、非 JSON 或不是 JSON 对象。"""


class LLMClient(Protocol):
    """模型适配器统一接口：返回模型输出的 JSON 对象（尚未做结构校验）。"""

    def generate_card(self, *, system: str, user: str) -> dict[str, Any]: ...

    def check_anchor(self, *, system: str, user: str) -> dict[str, Any]: ...

    def answer_question(self, *, system: str, user: str) -> dict[str, Any]: ...


def _parse_json_object(text: str) -> dict[str, Any]:
    """解析模型返回的 JSON 对象；容忍被 ```json 代码块包裹的情况。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    if not stripped:
        raise LLMResponseFormatError("LLM returned empty content")
    try:
        value = json.loads(stripped)
    except ValueError as exc:
        raise LLMResponseFormatError("LLM content is not valid JSON") from exc
    if not isinstance(value, dict):
        raise LLMResponseFormatError("LLM JSON content must be an object")
    return value


def _extract_anthropic_text(body: dict[str, Any]) -> str:
    """从 Anthropic Messages 响应中拼接 type=text 的文本块（忽略 thinking 块）。"""
    content = body.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        raise LLMResponseFormatError("LLM response missing content")
    pieces: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                pieces.append(text)
    return "\n".join(pieces)


def _extract_openai_text(body: dict[str, Any]) -> str:
    """从 OpenAI 兼容 chat/completions 响应中取 choices[0].message.content。"""
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMResponseFormatError("LLM response missing choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise LLMResponseFormatError("LLM response has invalid choice")
    message = first.get("message")
    if not isinstance(message, dict):
        raise LLMResponseFormatError("LLM response missing message")
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        pieces: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    pieces.append(text)
        return "\n".join(pieces)
    return ""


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


def _api_key(settings: CardModelSettings) -> str:
    env_name = settings.api_key_env
    value = os.environ.get(env_name, "").strip()
    if not value:
        raise LLMError(f"missing LLM API key: environment variable {env_name} is not set")
    return value


def _post_json_request(
    *,
    settings: CardModelSettings,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    transport: httpx.BaseTransport | None,
) -> dict[str, Any]:
    client_kwargs: dict[str, Any] = {"timeout": httpx.Timeout(settings.timeout_seconds)}
    if transport is not None:
        client_kwargs["transport"] = transport
    try:
        with httpx.Client(**client_kwargs) as client:
            response = client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise LLMError(f"LLM request timed out after {settings.timeout_seconds} seconds") from exc
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed: {type(exc).__name__}") from exc

    if not 200 <= response.status_code < 300:
        summary = _error_summary(response)
        detail = f": {summary}" if summary else ""
        raise LLMError(f"LLM request failed: HTTP {response.status_code}{detail}")

    try:
        body = response.json()
    except ValueError as exc:
        raise LLMResponseFormatError("LLM returned non-JSON response") from exc
    if not isinstance(body, dict):
        raise LLMResponseFormatError("LLM response must be a JSON object")
    return body


class AnthropicLLMClient:
    """Anthropic Messages 兼容接口客户端。"""

    def __init__(
        self,
        settings: CardModelSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def _endpoint(self) -> str:
        base = self._settings.base_url.rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/messages"
        return f"{base}/v1/messages"

    def generate_card(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def check_anchor(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def answer_question(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def _complete(self, *, system: str, user: str) -> dict[str, Any]:
        key = _api_key(self._settings)
        payload: dict[str, Any] = {
            "model": self._settings.name,
            "max_tokens": self._settings.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {
            "x-api-key": key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
            "accept": "application/json",
        }
        body = _post_json_request(
            settings=self._settings,
            url=self._endpoint(),
            headers=headers,
            payload=payload,
            transport=self._transport,
        )
        text = _extract_anthropic_text(body)
        if not text.strip():
            raise LLMResponseFormatError("LLM returned empty content")
        return _parse_json_object(text)


class OpenAICompatibleLLMClient:
    """OpenAI 兼容 /chat/completions 客户端（如 Token Plan 的 compatible-mode）。"""

    def __init__(
        self,
        settings: CardModelSettings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport

    def _endpoint(self) -> str:
        base = self._settings.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    def generate_card(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def check_anchor(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def answer_question(self, *, system: str, user: str) -> dict[str, Any]:
        return self._complete(system=system, user=user)

    def _complete(self, *, system: str, user: str) -> dict[str, Any]:
        key = _api_key(self._settings)
        payload: dict[str, Any] = {
            "model": self._settings.name,
            "max_tokens": self._settings.max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self._settings.json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {key}",
            "content-type": "application/json",
            "accept": "application/json",
        }
        body = _post_json_request(
            settings=self._settings,
            url=self._endpoint(),
            headers=headers,
            payload=payload,
            transport=self._transport,
        )
        text = _extract_openai_text(body)
        if not text.strip():
            raise LLMResponseFormatError("LLM returned empty content")
        return _parse_json_object(text)


def create_llm_client(
    settings: CardModelSettings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> LLMClient:
    """按配置的 provider 创建对应的 LLM 客户端。"""
    provider = settings.provider.strip().lower()
    if provider in {"openai-compatible", "openai", "compatible"}:
        return OpenAICompatibleLLMClient(settings, transport=transport)
    if provider == "anthropic":
        return AnthropicLLMClient(settings, transport=transport)
    raise ValueError(f"unsupported LLM provider: {settings.provider!r}")
