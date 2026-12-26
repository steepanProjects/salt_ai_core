"""Provider interface shared by every AI backend.

Phase 1 ships the Groq implementation. The interface is intentionally narrow
(streaming chat only) so future providers - OpenAI, Gemini, LangGraph-
orchestrated agents - can plug in without touching the service layer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator

from ..config import Settings


@dataclass(frozen=True)
class ChatMessage:
    """A single message in a provider conversation."""

    role: str  # "system" | "user" | "assistant"
    content: str


class ProviderError(Exception):
    """A provider failed in a way the caller can relay to the user."""

    def __init__(self, message: str, *, status: int | None = None,
                 timeout: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.timeout = timeout


class AIProvider(ABC):
    """Interface every SALT AI provider must implement."""

    #: Registry key, e.g. "groq", "openai", "gemini".
    name: str = "base"

    def __init__(self, api_key: str, model: str, timeout: int = 120) -> None:
        self.api_key = api_key
        self._model = model
        self.timeout = timeout

    @property
    def model(self) -> str:
        return self._model

    @property
    def configured(self) -> bool:
        """False when credentials are missing; requests then fail cleanly."""
        return bool(self.api_key)

    @classmethod
    def from_settings(cls, settings: Settings) -> "AIProvider":
        raise NotImplementedError

    @abstractmethod
    def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        """Yield assistant text chunks for the given conversation."""
        raise NotImplementedError
