"""LLM 适配器测试：Anthropic Messages 协议、错误映射与 JSON 解析（不访问网络）。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from clb.adapters.llm import (
    ANTHROPIC_VERSION,
    AnthropicLLMClient,
    LLMError,
    LLMResponseFormatError,
    OpenAICompatibleLLMClient,
    create_llm_client,
)
from clb.config import CardModelSettings


def _settings(**overrides: Any) -> CardModelSettings:
    values: dict[str, Any] = {
        "base_url": "https://llm.test/apps/anthropic",
        "api_key_env": "TEST_LLM_KEY",
        "name": "deepseek-v4.1-flash-1214",
        "version": "1214",
        "max_tokens": 123,
        "timeout_seconds": 5,
    }
    values.update(overrides)
    return CardModelSettings(**values)


def test_generate_card_sends_anthropic_request_and_parses_text_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "ignored"},
                    {"type": "text", "text": '```json\n{"title": "卡片"}\n```'},
                ],
                "stop_reason": "end_turn",
            },
        )

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(handler))
    result = client.generate_card(system="sys prompt", user="user prompt")

    assert result == {"title": "卡片"}
    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == "https://llm.test/apps/anthropic/v1/messages"
    assert request.headers["x-api-key"] == "test-key"
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION
    payload = json.loads(request.content)
    assert payload["model"] == "deepseek-v4.1-flash-1214"
    assert payload["max_tokens"] == 123
    assert payload["system"] == "sys prompt"
    assert payload["messages"] == [{"role": "user", "content": "user prompt"}]


def test_generate_card_accepts_base_url_ending_with_v1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(200, json={"content": [{"type": "text", "text": '{"ok": 1}'}]})

    client = AnthropicLLMClient(
        _settings(base_url="https://llm.test/apps/anthropic/v1"),
        transport=httpx.MockTransport(handler),
    )
    assert client.generate_card(system="s", user="u") == {"ok": 1}
    assert urls == ["https://llm.test/apps/anthropic/v1/messages"]


def test_non_2xx_raises_llm_error_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "super-secret")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502,
            json={"error": {"message": "upstream unavailable", "type": "server_error"}},
        )

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError, match="HTTP 502") as exc_info:
        client.generate_card(system="s", user="u")
    assert "upstream unavailable" in str(exc_info.value)
    assert "super-secret" not in str(exc_info.value)


def test_invalid_json_and_empty_content_raise_format_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")

    def invalid_json(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"content": [{"type": "text", "text": "not json"}]})

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(invalid_json))
    with pytest.raises(LLMResponseFormatError, match="valid JSON"):
        client.generate_card(system="s", user="u")

    def non_object(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"content": [{"type": "text", "text": "[1, 2]"}]})

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(non_object))
    with pytest.raises(LLMResponseFormatError, match="object"):
        client.generate_card(system="s", user="u")

    def empty(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"content": [{"type": "thinking", "thinking": "only thinking"}]}
        )

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(empty))
    with pytest.raises(LLMResponseFormatError, match="empty"):
        client.generate_card(system="s", user="u")


def test_missing_key_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_LLM_KEY", raising=False)
    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(lambda _: None))
    with pytest.raises(LLMError, match="TEST_LLM_KEY"):
        client.generate_card(system="s", user="u")

    monkeypatch.setenv("TEST_LLM_KEY", "test-key")

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(LLMError, match="timed out"):
        client.generate_card(system="s", user="u")


def test_openai_compatible_request_and_content_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"title": "qwen 卡片"}',
                            "reasoning_content": "ignored thinking",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    client = OpenAICompatibleLLMClient(
        _settings(
            provider="openai-compatible",
            base_url="https://llm.test/compatible-mode/v1",
            name="qwen3.8-flash",
            max_tokens=321,
        ),
        transport=httpx.MockTransport(handler),
    )
    result = client.generate_card(system="sys", user="usr")

    assert result == {"title": "qwen 卡片"}
    request = captured[0]
    assert str(request.url) == "https://llm.test/compatible-mode/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    payload = json.loads(request.content)
    assert payload["model"] == "qwen3.8-flash"
    assert payload["max_tokens"] == 321
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]


def test_openai_compatible_can_disable_json_mode_and_builds_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": '{"ok": 1}'}}]}
        )

    client = OpenAICompatibleLLMClient(
        _settings(base_url="https://llm.test/compatible-mode/v1", json_mode=False),
        transport=httpx.MockTransport(handler),
    )
    assert client.generate_card(system="s", user="u") == {"ok": 1}
    assert "response_format" not in payloads[0]

    urls: list[str] = []

    def url_handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": '{"ok": 1}'}}]}
        )

    bare_client = OpenAICompatibleLLMClient(
        _settings(base_url="https://llm.test"),
        transport=httpx.MockTransport(url_handler),
    )
    bare_client.generate_card(system="s", user="u")
    assert urls == ["https://llm.test/v1/chat/completions"]


def test_openai_compatible_format_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")

    def run(body: dict[str, Any]) -> None:
        client = OpenAICompatibleLLMClient(
            _settings(),
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=body)),
        )
        client.generate_card(system="s", user="u")

    with pytest.raises(LLMResponseFormatError, match="choices"):
        run({"id": "x"})
    with pytest.raises(LLMResponseFormatError, match="empty"):
        run({"choices": [{"message": {"role": "assistant", "content": ""}}]})
    with pytest.raises(LLMResponseFormatError, match="valid JSON"):
        run({"choices": [{"message": {"role": "assistant", "content": "not json"}}]})


def test_answer_question_uses_chat_protocol_and_returns_json_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"answer": "TfR1 是转铁蛋白受体。", "citations": ["c1"]}',
                        }
                    }
                ]
            },
        )

    client = OpenAICompatibleLLMClient(
        _settings(provider="openai-compatible", base_url="https://llm.test/v1"),
        transport=httpx.MockTransport(handler),
    )
    result = client.answer_question(system="qa system", user="qa user")

    assert result == {"answer": "TfR1 是转铁蛋白受体。", "citations": ["c1"]}
    request = captured[0]
    assert str(request.url) == "https://llm.test/v1/chat/completions"
    payload = json.loads(request.content)
    assert payload["messages"] == [
        {"role": "system", "content": "qa system"},
        {"role": "user", "content": "qa user"},
    ]


def test_answer_question_anthropic_uses_messages_protocol_and_returns_json_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_LLM_KEY", "test-key")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"answer": "TfR1 是转铁蛋白受体。", "citations": ["c1"]},
                            ensure_ascii=False,
                        ),
                    }
                ]
            },
        )

    client = AnthropicLLMClient(_settings(), transport=httpx.MockTransport(handler))
    result = client.answer_question(system="qa system", user="qa user")

    assert result == {"answer": "TfR1 是转铁蛋白受体。", "citations": ["c1"]}
    request = captured[0]
    assert str(request.url) == "https://llm.test/apps/anthropic/v1/messages"
    payload = json.loads(request.content)
    assert payload["system"] == "qa system"
    assert payload["messages"] == [{"role": "user", "content": "qa user"}]


def test_create_llm_client_dispatches_by_provider() -> None:
    assert isinstance(
        create_llm_client(_settings(provider="openai-compatible")),
        OpenAICompatibleLLMClient,
    )
    assert isinstance(create_llm_client(_settings(provider="anthropic")), AnthropicLLMClient)
    with pytest.raises(ValueError, match="unsupported LLM provider"):
        create_llm_client(_settings(provider="unknown"))
