"""Language-layer tests: script profiling, preservation, titles."""

from __future__ import annotations

from app.services.language import (
    conversation_title, preserve, script_profile,
)


def test_profile_detects_tamil():
    profile = script_profile("வணக்கம் சால்ட்")
    assert profile["script"] == "tamil"
    assert profile["tamil_ratio"] == 1.0


def test_profile_detects_latin():
    profile = script_profile("Hello SALT")
    assert profile["script"] == "latin"
    assert profile["latin_ratio"] > 0.9


def test_profile_detects_mixed_tamil_latin():
    profile = script_profile("வணக்கம் SALT, eppadi irukkeergal?")
    assert profile["script"] == "mixed_tamil_latin"
    assert 0.0 < profile["tamil_ratio"] < 1.0
    assert 0.0 < profile["latin_ratio"] < 1.0


def test_profile_handles_thanglish_and_empty():
    assert script_profile("vanakkam naan SALT")["script"] == "latin"
    assert script_profile("   ")["script"] == "empty"


def test_preserve_is_lossless_for_all_supported_modes():
    samples = [
        "Please turn on the relay",
        "வணக்கம், ரிலே ஆன் பண்ணு",
        "vanakkam SALT, light on pannu",
        "நல்ல இரவு good night!",
        "emoji 👍 and symbols — …",
    ]
    for sample in samples:
        assert preserve(sample) == sample


def test_title_preserves_script_and_truncates():
    tamil = "இது மிக நீண்ட தமிழ் உரையாடல் தலைப்பு ஆகும் என்பதை உறுதி செய்ய"
    title = conversation_title(tamil)
    assert title.startswith("இது")
    assert len(title) <= 60

    assert conversation_title("   hello   world  ") == "hello world"
    assert conversation_title("") == "New conversation"
