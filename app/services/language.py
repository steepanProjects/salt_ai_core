"""Language handling for SALT.

Phase 1 requirement: accept English, Tamil script, mixed Tamil-English and
Romanized Tamil (Thanglish) without translating or normalizing user text
away. ``preserve`` is therefore deliberately lossless; it exists as the
single extension point where future detection/normalization hooks in
(memory extraction, Tamil-aware chunking, language routing) without
touching the chat pipeline.
"""

from __future__ import annotations

# Tamil Unicode block and supplements: U+0B80..U+0BFF (covers Tamil,
# Tamil Supplement usage stays inside the block boundary for detection).
_TAMIL_START = 0x0B80
_TAMIL_END = 0x0BFF


def script_profile(text: str) -> dict:
    """Describe the script mix of ``text`` without altering it."""
    tamil = latin = other = 0
    for char in text:
        code = ord(char)
        if _TAMIL_START <= code <= _TAMIL_END:
            tamil += 1
        elif "a" <= char.lower() <= "z":
            latin += 1
        elif not char.isspace():
            other += 1

    total = tamil + latin + other
    if total == 0:
        script = "empty"
    elif tamil and latin:
        script = "mixed_tamil_latin"
    elif tamil:
        script = "tamil"
    elif other and not latin:
        script = "other"
    else:
        script = "latin"

    return {
        "script": script,
        "tamil_ratio": round(tamil / total, 2) if total else 0.0,
        "latin_ratio": round(latin / total, 2) if total else 0.0,
    }


def preserve(text: str) -> str:
    """Return user text unchanged (lossless language passthrough).

    Future normalization (e.g. Unicode NFC for Tamil, Thanglish spelling
    canonicalization for retrieval) must happen inside this function so the
    stored original can still be kept alongside any normalized form.
    """
    return text


def conversation_title(text: str, max_chars: int = 60) -> str:
    """Derive a conversation title from the first user message.

    Keeps the original script/language; only trims length and whitespace.
    """
    title = " ".join(text.split())
    if len(title) > max_chars:
        title = title[: max_chars - 1].rstrip() + "…"
    return title or "New conversation"
