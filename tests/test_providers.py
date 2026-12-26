"""Groq provider tests against a mocked OpenAI-compatible transport."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.providers.base import ProviderError
from app.providers.groq import GroqProvider
from app.providers.openai_compat import OpenAICompatibleProvider


def sse_response(chunks: list[str]) -> httpx.Response:
    lines = []
    for chunk in chunks:
        lines.append("data: " + json.dumps({
            "choices": [{"delta": {"content": chunk}}],
        }))
    lines.append("data: [DONE]")
    body = "\n".join(lines) + "\n"
    return httpx.Response(200, text=body,
                          headers={"content-type": "text/event-stream"})


def make_provider(handler) -> GroqProvider:
    transport = httpx.MockTransport(handler)
    return GroqProvider(api_key="key", model="llama-3.3-70b-versatile",
                       timeout=5, transport=transport)


def collect(provider, messages):
    async def run():
        return [chunk async for chunk in provider.stream_chat(messages)]

    return asyncio.run(run())


def test_groq_streams_deltas_and_sends_auth_and_payload():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content)
        return sse_response(["வ", "ணக்கம்", "!"])

    provider = make_provider(handler)
    from app.providers.base import ChatMessage

    chunks = collect(provider, [
        ChatMessage(role="system", content="sys"),
        ChatMessage(role="user", content="hi"),
    ])

    assert chunks == ["வ", "ணக்கம்", "!"]
    assert captured["url"] == \
        "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer key"
    assert captured["payload"]["model"] == "llama-3.3-70b-versatile"
    assert captured["payload"]["stream"] is True
    assert captured["payload"]["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
    ]


def test_groq_ignores_keepalive_and_malformed_chunks():
    body = (
        ": keepalive\n\n"
        'data: {"choices": [{"delta": {}}]}\n\n'
        "data: not-json\n\n"
        'data: {"choices": [{"delta": {"content": "ok"}}]}\n\n'
        "data: [DONE]\n\n"
        'data: {"choices": [{"delta": {"content": "ignored"}}]}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    provider = make_provider(handler)
    assert collect(provider, []) == ["ok"]


def test_groq_maps_http_error_to_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text='{"error": "invalid api key"}')

    provider = make_provider(handler)
    with pytest.raises(ProviderError) as excinfo:
        collect(provider, [])
    assert excinfo.value.status == 401
    assert "401" in excinfo.value.message


def test_groq_maps_timeout_to_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("boom")

    provider = make_provider(handler)
    with pytest.raises(ProviderError) as excinfo:
        collect(provider, [])
    assert excinfo.value.timeout is True


def test_groq_requires_api_key():
    provider = GroqProvider(api_key="", model="m", timeout=5)
    assert provider.configured is False
    with pytest.raises(ProviderError) as excinfo:
        collect(provider, [])
    assert "not configured" in excinfo.value.message


def test_openai_compatible_base_is_reusable_for_future_providers():
    class FutureOpenAIProvider(OpenAICompatibleProvider):
        name = "openai"
        base_url = "https://api.openai.com/v1"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith("https://api.openai.com/v1/")
        return sse_response(["hello"])

    transport = httpx.MockTransport(handler)
    provider = FutureOpenAIProvider(api_key="k", model="gpt-x",
                                   timeout=5, transport=transport)
    assert collect(provider, []) == ["hello"]
