"""AI provider registry — Phase 2.

Registered providers: groq (default).
Stubs with clear NotImplementedError for Phase 3: gemini, ollama.
"""

from __future__ import annotations

import logging

from ..config import Settings
from .base import AIProvider, ChatMessage, ProviderError
from .groq import GroqProvider

log = logging.getLogger("salt.providers")

_PROVIDERS: dict[str, type[AIProvider]] = {}


def register_provider(cls: type[AIProvider]) -> type[AIProvider]:
    _PROVIDERS[cls.name] = cls
    return cls


register_provider(GroqProvider)


class UnknownProviderError(ProviderError):
    pass


def available_providers() -> list[str]:
    return sorted(_PROVIDERS)


def get_provider(settings: Settings) -> AIProvider:
    cls = _PROVIDERS.get(settings.provider)
    if cls is None:
        raise UnknownProviderError(
            f"Provider '{settings.provider}' is not available. "
            f"Available: {', '.join(available_providers())}"
        )
    return cls.from_settings(settings)
