"""Configuration tests — Phase 2."""

from __future__ import annotations

import json

from app.config import (
    ACTIVE_GROQ_MODELS,
    DEFAULT_GROQ_MODEL,
    Settings,
)

SALT_ENVS = [
    "SALT_PROVIDER", "SALT_GROQ_API_KEY", "SALT_GROQ_MODEL",
    "SALT_SYSTEM_PROMPT", "SALT_REQUEST_TIMEOUT",
    "SALT_HISTORY_LIMIT", "SALT_SUMMARY_THRESHOLD",
    "SALT_MAX_MESSAGE_CHARS", "SALT_MEMORY_EXTRACTION", "SALT_MEMORY_LIMIT",
    "SALT_RATE_LIMIT_REQUESTS", "SALT_RATE_LIMIT_WINDOW",
    "SALT_TRUSTED_PROXIES", "SALT_OPTIONS_FILE",
    "SALT_DB_PATH", "SALT_CHECKPOINT_DB_PATH",
]


def _clear(monkeypatch):
    for k in SALT_ENVS:
        monkeypatch.delenv(k, raising=False)


def test_defaults(tmp_path, monkeypatch):
    _clear(monkeypatch)
    s = Settings.load(options_path=str(tmp_path / "none.json"))
    assert s.provider == "groq"
    assert s.groq_model == DEFAULT_GROQ_MODEL
    assert DEFAULT_GROQ_MODEL in ACTIVE_GROQ_MODELS
    assert s.summary_threshold == 40
    assert s.memory_extraction == "heuristic"
    assert "database_url" not in s.summary()
    assert s.db_path.endswith("salt.db")


def test_options_file_loaded(tmp_path, monkeypatch):
    _clear(monkeypatch)
    opts = tmp_path / "options.json"
    opts.write_text(json.dumps({
        "groq_api_key": "file-key",
        "summary_threshold": 60,
        "history_limit": 15,
    }))
    s = Settings.load(options_path=str(opts))
    assert s.groq_api_key == "file-key"
    assert s.summary_threshold == 60
    assert s.history_limit == 15


def test_env_overrides(tmp_path, monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("SALT_GROQ_API_KEY", "env-key")
    monkeypatch.setenv("SALT_SUMMARY_THRESHOLD", "25")
    s = Settings.load(options_path=str(tmp_path / "none.json"))
    assert s.groq_api_key == "env-key"
    assert s.summary_threshold == 25


def test_summary_no_secrets():
    s = Settings(groq_api_key="secret")
    rendered = repr(s.summary())
    assert "secret" not in rendered
    assert s.summary()["groq_api_key_set"] is True
