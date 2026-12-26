"""Shared implementation for OpenAI-compatible chat APIs.

Groq exposes an OpenAI-compatible ``/chat/completions`` endpoint, and so do
several other providers. Subclasses only set ``base_url`` and defaults, which
keeps a future OpenAI provider to a few lines.
"""

from __future__ import annotations

import json
import logging
from typing import AsyncIterator

import httpx

from ..config import Settings
from .base import AIProvider, ChatMessage, ProviderError

log = logging.getLogger("salt.provider.openai_compat")


class OpenAICompatibleProvider(AIProvider):
    """Streams chat completions from an OpenAI-compatible API."""

    base_url: str = "https://api.openai.com/v1"

    def __init__(self, api_key: str, model: str, timeout: int = 120,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        super().__init__(api_key, model, timeout)
        self._transport = transport  # injected by tests only

    @classmethod
    def from_settings(cls, settings: Settings) -> "OpenAICompatibleProvider":
        return cls(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            timeout=settings.request_timeout,
        )

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _payload(self, messages: list[ChatMessage]) -> dict:
        return {
            "model": self.model,
            "messages": [
                {"role": m.role, "content": m.content} for m in messages
            ],
            "stream": True,
        }

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        if not self.configured:
            raise ProviderError(
                "The AI provider is not configured: set the Groq API key "
                "in the app configuration."
            )

        url = f"{self.base_url}/chat/completions"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                transport=self._transport,
            ) as client:
                async with client.stream(
                    "POST", url, json=self._payload(messages),
                    headers=self._headers(),
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode(
                            "utf-8", errors="replace"
                        )[:500]
                        # Body text of the provider error is kept short and
                        # never contains our credentials.
                        raise ProviderError(
                            f"{self.name} API error "
                            f"(HTTP {response.status_code}): {body}",
                            status=response.status_code,
                        )

                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[len("data:"):].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = (choices[0].get("delta") or {}).get("content")
                        if delta:
                            yield delta
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"{self.name} request timed out after {self.timeout}s.",
                timeout=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"Could not reach {self.name} API: {exc.__class__.__name__}"
            ) from exc
