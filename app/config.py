"""Configuration loading for SALT AI Core — Phase 2.

Sources (highest priority first):
1. SALT_* environment variables  — dev/test only.
2. /data/options.json             — written by the HA Supervisor before start.

No external database credentials. SQLite lives at /data/salt.db.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field

log = logging.getLogger("salt.config")

DEFAULT_TRUSTED_PROXIES = ("172.30.32.2",)

ACTIVE_GROQ_MODELS = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
)

SUPPORTED_PROVIDERS = ("groq",)   # gemini + ollama: registered stubs, Phase 3

DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"

DEFAULT_SYSTEM_PROMPT = (
    "You are SALT, a personal AI assistant for a smart home. "
    "Reply in the same language and script the user wrote in: English, "
    "Tamil script, mixed Tamil-English, or Romanized Tamil (Thanglish). "
    "Keep the user's original wording and script; never translate unless asked. "
    "Be concise, helpful, and use long-term memory silently when relevant."
)

DEFAULT_OPTIONS_PATH = "/data/options.json"
DEFAULT_DB_PATH = "/data/salt.db"
# Separate path for LangGraph checkpoints so we can tune PRAGMA independently.
DEFAULT_CHECKPOINT_DB_PATH = "/data/salt_checkpoints.db"

_ENV_KEYS: dict[str, str] = {
    "SALT_PROVIDER": "provider",
    "SALT_GROQ_API_KEY": "groq_api_key",
    "SALT_GROQ_MODEL": "groq_model",
    "SALT_SYSTEM_PROMPT": "system_prompt",
    "SALT_REQUEST_TIMEOUT": "request_timeout",
    "SALT_HISTORY_LIMIT": "history_limit",
    "SALT_SUMMARY_THRESHOLD": "summary_threshold",
    "SALT_MAX_MESSAGE_CHARS": "max_message_chars",
    "SALT_MEMORY_EXTRACTION": "memory_extraction",
    "SALT_MEMORY_LIMIT": "memory_limit",
    "SALT_RATE_LIMIT_REQUESTS": "rate_limit_requests",
    "SALT_RATE_LIMIT_WINDOW": "rate_limit_window",
    "SALT_DB_PATH": "db_path",
    "SALT_CHECKPOINT_DB_PATH": "checkpoint_db_path",
}

_INT_FIELDS = {
    "request_timeout", "history_limit", "summary_threshold",
    "max_message_chars", "memory_limit",
    "rate_limit_requests", "rate_limit_window",
}


def _read_options(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log.warning("Could not read options file %s: %s", path, exc)
    return {}


@dataclass
class Settings:
    provider: str = "groq"
    groq_api_key: str = ""
    groq_model: str = DEFAULT_GROQ_MODEL
    db_path: str = DEFAULT_DB_PATH
    checkpoint_db_path: str = DEFAULT_CHECKPOINT_DB_PATH
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    request_timeout: int = 120
    history_limit: int = 20
    summary_threshold: int = 40  # summarise after this many messages
    max_message_chars: int = 8000
    memory_extraction: str = "heuristic"
    memory_limit: int = 8
    rate_limit_requests: int = 20
    rate_limit_window: int = 60
    trusted_proxies: tuple = field(default=DEFAULT_TRUSTED_PROXIES)

    @classmethod
    def load(cls, options_path: str | None = None) -> "Settings":
        path = options_path or os.environ.get(
            "SALT_OPTIONS_FILE", DEFAULT_OPTIONS_PATH
        )
        raw = _read_options(path)

        values: dict = {
            "provider": raw.get("provider", "groq"),
            "groq_api_key": raw.get("groq_api_key", ""),
            "groq_model": raw.get("groq_model", DEFAULT_GROQ_MODEL),
            "db_path": DEFAULT_DB_PATH,
            "checkpoint_db_path": DEFAULT_CHECKPOINT_DB_PATH,
            "system_prompt": raw.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
            "request_timeout": raw.get("request_timeout_seconds", 120),
            "history_limit": raw.get("history_limit", 20),
            "summary_threshold": raw.get("summary_threshold", 40),
            "max_message_chars": raw.get("max_message_chars", 8000),
            "memory_extraction": raw.get("memory_extraction", "heuristic"),
            "memory_limit": raw.get("memory_limit", 8),
            "rate_limit_requests": raw.get("rate_limit_requests", 20),
            "rate_limit_window": raw.get("rate_limit_window_seconds", 60),
        }

        for env_key, field_name in _ENV_KEYS.items():
            value = os.environ.get(env_key)
            if not value:
                continue
            if field_name in _INT_FIELDS:
                try:
                    value = int(value)
                except ValueError:
                    log.warning("Ignoring non-integer %s=%s", env_key, value)
                    continue
            values[field_name] = value

        proxies_env = os.environ.get("SALT_TRUSTED_PROXIES")
        if proxies_env:
            values["trusted_proxies"] = (
                ("*",)
                if proxies_env.strip() == "*"
                else tuple(p.strip() for p in proxies_env.split(",") if p.strip())
            )

        settings = cls(**values)

        if (settings.provider == "groq"
                and settings.groq_model not in ACTIVE_GROQ_MODELS):
            log.warning(
                "groq_model '%s' not in known-active list; "
                "requests will fail if Groq does not serve it.",
                settings.groq_model,
            )
        return settings

    def summary(self) -> dict:
        return {
            "provider": self.provider,
            "groq_model": self.groq_model,
            "groq_api_key_set": bool(self.groq_api_key),
            "db_path": self.db_path,
            "history_limit": self.history_limit,
            "summary_threshold": self.summary_threshold,
            "memory_extraction": self.memory_extraction,
            "memory_limit": self.memory_limit,
        }

    @property
    def accepts_all_sources(self) -> bool:
        return "*" in self.trusted_proxies
