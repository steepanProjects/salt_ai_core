"""Test bootstrap — Phase 2.

Sets SALT_* env vars before any app module imports, pins all storage to
temp files so tests never touch /data, and registers the mock provider.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()

os.environ["SALT_OPTIONS_FILE"] = str(ROOT / "tests" / "options.absent.json")
os.environ["SALT_TRUSTED_PROXIES"] = "*"
os.environ["SALT_PROVIDER"] = "mock"
os.environ["SALT_GROQ_API_KEY"] = "test-key"
os.environ["SALT_GROQ_MODEL"] = "mock-model"
os.environ["SALT_SYSTEM_PROMPT"] = "You are SALT under test."
os.environ["SALT_MAX_MESSAGE_CHARS"] = "400"
os.environ["SALT_REQUEST_TIMEOUT"] = "10"
os.environ["SALT_RATE_LIMIT_REQUESTS"] = "1000"
os.environ["SALT_RATE_LIMIT_WINDOW"] = "60"
os.environ["SALT_MEMORY_EXTRACTION"] = "heuristic"
os.environ["SALT_MEMORY_LIMIT"] = "8"
os.environ["SALT_HISTORY_LIMIT"] = "20"
os.environ["SALT_SUMMARY_THRESHOLD"] = "100"   # high: suppress auto-summarise in tests
os.environ["SALT_DB_PATH"] = _tmp_db.name

from app.providers import register_provider  # noqa: E402
from tests.mock_provider import MockProvider  # noqa: E402

register_provider(MockProvider)
