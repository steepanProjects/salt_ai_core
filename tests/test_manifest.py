"""Manifest consistency — Phase 2."""

from __future__ import annotations

import re
from pathlib import Path

from app.config import ACTIVE_GROQ_MODELS, DEFAULT_GROQ_MODEL

MANIFEST = Path(__file__).resolve().parents[1] / "config.yaml"


def _read() -> str:
    return MANIFEST.read_text(encoding="utf-8")


def _dropdown_ids(manifest: str) -> list[str]:
    match = re.search(r'groq_model:\s*"list\(([^)]*)\)"', manifest)
    assert match
    return match.group(1).split("|")


def test_version_is_phase_2():
    assert 'version: "2.0.0"' in _read()


def test_dropdown_matches_active_models():
    assert set(_dropdown_ids(_read())) == set(ACTIVE_GROQ_MODELS)


def test_default_in_dropdown():
    manifest = _read()
    assert DEFAULT_GROQ_MODEL in _dropdown_ids(manifest)


def test_summary_threshold_in_manifest():
    manifest = _read()
    assert "summary_threshold" in manifest


def test_no_external_database_references():
    manifest = _read().lower()
    for forbidden in ("postgres", "neon", "supabase", "firebase", "database_url"):
        assert forbidden not in manifest
