"""Deterministic mock provider for testing."""

from __future__ import annotations

from typing import AsyncIterator

from app.config import Settings
from app.providers.base import AIProvider, ChatMessage, ProviderError


class MockProvider(AIProvider):
    name = "mock"
    last_messages: list[ChatMessage] = []

    @classmethod
    def from_settings(cls, settings: Settings) -> "MockProvider":
        return cls(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            timeout=settings.request_timeout,
        )

    async def stream_chat(
        self, messages: list[ChatMessage]
    ) -> AsyncIterator[str]:
        if not self.configured:
            raise ProviderError("The AI provider is not configured.")
        MockProvider.last_messages = list(messages)
        joined = "\n".join(m.content for m in messages)
        if "__provider_fail__" in joined:
            raise ProviderError("Mock provider failed.")
        for chunk in ("வ", "ணக்கம் ", "— ", "hello ", "from ", "SALT"):
            yield chunk
