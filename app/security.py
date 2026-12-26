"""Request-hardening middleware.

1. ``TrustedSourceMiddleware``: under Home Assistant Ingress the app is only
   reachable through the Supervisor proxy (172.30.32.2) and Home Assistant
   has already authenticated the user. Anything else connecting directly to
   the container port is rejected. ``SALT_TRUSTED_PROXIES="*"`` disables the
   check for local development and tests only.
2. ``RateLimitMiddleware``: per-source token bucket over ``/api/`` routes.
3. ``redact``: helper so secrets never reach logs.
"""

from __future__ import annotations

import logging
import threading
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

log = logging.getLogger("salt.security")

_SECRET_MARKERS = ("api_key", "apikey", "password", "authorization",
                   "database_url", "token")


def redact(payload: dict) -> dict:
    """Return a copy safe for logging: secret-ish values become '***'."""
    safe = {}
    for key, value in payload.items():
        if any(marker in str(key).lower() for marker in _SECRET_MARKERS):
            safe[key] = "***"
        elif isinstance(value, dict):
            safe[key] = redact(value)
        else:
            safe[key] = value
    return safe


class TrustedSourceMiddleware(BaseHTTPMiddleware):
    """Only allow requests arriving from the Supervisor ingress proxy."""

    def __init__(self, app, settings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request, call_next):
        if self._settings.accepts_all_sources:
            return await call_next(request)

        host = request.client.host if request.client else ""
        if host not in self._settings.trusted_proxies:
            log.warning("Rejected request from untrusted source '%s'", host)
            return JSONResponse(
                {"detail": "SALT AI Core is only reachable through "
                           "Home Assistant."},
                status_code=403,
            )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Per-source token bucket, applied to API routes only."""

    def __init__(self, app, settings) -> None:
        super().__init__(app)
        self._limit = settings.rate_limit_requests
        self._window = settings.rate_limit_window
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def _allow(self, source: str) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, updated = self._buckets.get(
                source, (float(self._limit), now)
            )
            elapsed = now - updated
            tokens = min(self._limit, tokens + elapsed * self._limit /
                         self._window)
            if tokens < 1.0:
                self._buckets[source] = (tokens, now)
                return False
            self._buckets[source] = (tokens - 1.0, now)
            return True

    async def dispatch(self, request, call_next):
        path = request.url.path
        if not path.rstrip("/").endswith("/api/health") and \
                "/api/" in path:
            source = request.client.host if request.client else "unknown"
            if not self._allow(source):
                return JSONResponse(
                    {"detail": "Too many requests, slow down."},
                    status_code=429,
                )
        return await call_next(request)
