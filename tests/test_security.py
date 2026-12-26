"""Security middleware and redaction tests."""

from __future__ import annotations

from app.security import RateLimitMiddleware, redact
from app.config import Settings


def test_redact_masks_secret_like_keys_recursively():
    payload = {
        "provider": "groq",
        "groq_api_key": "super-secret",
        "database_url": "postgres://user:pw@host/db",
        "nested": {"authorization": "Bearer x", "ok": 1},
    }
    safe = redact(payload)
    assert safe["provider"] == "groq"
    assert safe["groq_api_key"] == "***"
    assert "pw" not in str(safe["database_url"])
    assert safe["nested"]["authorization"] == "***"
    assert safe["nested"]["ok"] == 1
    # Original untouched
    assert payload["groq_api_key"] == "super-secret"


class _App:
    async def __call__(self, scope, receive, send):
        return None


def test_rate_limit_bucket_allows_then_blocks():
    settings = Settings(rate_limit_requests=2, rate_limit_window=60)
    middleware = RateLimitMiddleware(_App(), settings=settings)

    for _ in range(2):
        assert middleware._allow("172.30.32.2") is True
    assert middleware._allow("172.30.32.2") is False

    # Other sources have their own bucket.
    assert middleware._allow("10.0.0.9") is True


def test_settings_defaults_only_trust_supervisor():
    settings = Settings()
    assert settings.trusted_proxies == ("172.30.32.2",)
    assert settings.accepts_all_sources is False

    wide = Settings(trusted_proxies=("*",))
    assert wide.accepts_all_sources is True
