"""Long-term memory extraction and recall for SALT AI Core — Phase 2.

Memory is extracted heuristically from the user's words (see
``extract_facts``). Facts are categorised, deduped, and stored in SQLite
via ``MemoryStore``. Recall uses FTS5 keyword search — this is NOT
cosine/semantic similarity. A proper semantic embedding layer is the
Phase 3 upgrade; the ``MemoryStore.search`` interface already accepts it.

Language coverage:
- English + Thanglish (romanised Tamil) via regex patterns.
- Tamil script via Unicode block U+0B80–U+0BFF patterns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..database.repository import Memory, MemoryStore

# --------------------------------------------------------------------- tokens

_STOPWORDS = {
    "the", "and", "that", "this", "with", "what", "when", "how", "you",
    "your", "are", "for", "about", "please", "salt", "tell", "know",
    "have", "has", "had", "can", "will", "just", "been",
}
_TOKEN_RE = re.compile(r"[\w\u0b80-\u0bff]+", re.UNICODE)


def tokens_of(text: str) -> list[str]:
    tokens = [
        t.casefold()
        for t in _TOKEN_RE.findall(text or "")
        if len(t) >= 3 and t.casefold() not in _STOPWORDS
    ]
    seen: set[str] = set()
    unique: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return unique


# ---------------------------------------------------------------- extraction

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?।])\s+")

@dataclass
class _ExtractionHit:
    text: str
    category: str
    importance: int


# (pattern, category, importance)
_PATTERNS: list[tuple[re.Pattern, str, int]] = [
    # Identity — my/en name
    (re.compile(r"\bmy name is\b[^.!?।]*", re.IGNORECASE), "identity", 5),
    (re.compile(r"\ben peru\b[^.!?।]*", re.IGNORECASE), "identity", 5),
    (re.compile(r"என்?\s*பெயர்[^.!?।]*"), "identity", 5),
    # Identity — family member names (Thanglish + English)
    # Matches: "en appa peru Ponraj", "en amma peru Jayanthi", etc.
    (re.compile(
        r"\ben\s+(?:appa|amma|anna|akka|thambi|thangachi|husband|wife|"
        r"son|daughter|thatha|paati)\s+peru\b[^.!?।]*",
        re.IGNORECASE,
    ), "identity", 5),
    # Matches: "my dad's name is Ponraj", "my father name is …", etc.
    (re.compile(
        r"\bmy\s+(?:dad|father|appa|mom|mother|amma|brother|sister|anna|akka|"
        r"husband|wife|son|daughter|grandfather|grandmother|thatha|paati)"
        r"(?:'s)?\s+name\s+is\b[^.!?।]*",
        re.IGNORECASE,
    ), "identity", 5),
    # Preferences
    (re.compile(r"\bi (?:prefer|like|always|usually|hate|love|dislike)\b"
                r"[^.!?।]*", re.IGNORECASE), "preference", 4),
    (re.compile(r"நான்\s*(?:விரும்ப|பிடிக்க|வெறு)[^.!?।]*"), "preference", 4),
    # Explicit remember markers
    (re.compile(r"\bremember\b[^.!?।]*", re.IGNORECASE), "fact", 4),
    (re.compile(r"\bdon'?t forget\b[^.!?।]*", re.IGNORECASE), "fact", 4),
    (re.compile(r"\bkeep in mind\b[^.!?।]*", re.IGNORECASE), "fact", 4),
    (re.compile(r"\brem?[ea]mber that\b[^.!?।]*", re.IGNORECASE), "fact", 4),
    (re.compile(r"\bni?n?aivil\s*va[iy]pp[au]\b[^.!?।]*", re.IGNORECASE), "fact", 4),
    (re.compile(r"நினைவில்\s*வை[^.!?།]*"), "fact", 4),
    # Routines
    (re.compile(r"\bevery\s+(?:day|morning|night|week)\b[^.!?།]*",
                re.IGNORECASE), "routine", 3),
    (re.compile(r"எப்போதும்[^.!?།]*"), "routine", 3),
]

# Bare "Remember this" / "Remember that" with no payload — the actual fact
# lives in the preceding sentence.  We detect this and fall back to storing
# the full message text instead of just the trigger phrase.
_BARE_REMEMBER = re.compile(
    r"^(?:remember\s+(?:this|that|it|ok|okay|please)|"
    r"don'?t forget|keep in mind|ninaivil vaipu|நினைவில் வை)\.?$",
    re.IGNORECASE,
)


def _clean(text: str) -> str:
    return " ".join(str(text).split()).strip(" ,;:-.!?…।")


def extract_facts(user_text: str) -> list[_ExtractionHit]:
    """Return a list of _ExtractionHit from one user message.

    Handles two cases the old code missed:
    1. "En appa peru Ponraj." — family-name patterns now cover this.
    2. "En appa peru Ponraj. Remember this." — when the last sentence is a
       bare remember-marker with no payload, the whole message text is used
       as the fact instead of the trigger phrase alone.
    """
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(user_text or "") if s.strip()]
    if not sentences:
        return []

    results: list[_ExtractionHit] = []
    seen_keys: set[str] = set()

    # Detect: last sentence is a bare remember-marker ("Remember this." etc.)
    # In that case the real fact is everything that came before it.
    bare_remember_at_end = (
        len(sentences) >= 2
        and bool(_BARE_REMEMBER.match(sentences[-1]))
    )

    # If the whole message is just "Remember this." with nothing before it,
    # skip entirely — there is no fact to store.
    if bare_remember_at_end and len(sentences) == 1:
        return []

    # For bare-remember messages, treat all preceding sentences as one block
    # and try to extract from them; if no structured pattern matches, store
    # the entire preceding text as a plain fact.
    if bare_remember_at_end:
        payload = " ".join(sentences[:-1])
        # Try structured patterns on the payload first.
        candidates: list[_ExtractionHit] = []
        for pattern, category, importance in _PATTERNS:
            match = pattern.search(payload)
            if match:
                fact = _clean(match.group(0))
                if fact and len(fact) >= 6:
                    candidates.append(_ExtractionHit(fact, category, importance))
        if candidates:
            best = max(candidates, key=lambda h: (h.importance, len(h.text)))
            key = best.text.casefold()
            if key not in seen_keys:
                seen_keys.add(key)
                results.append(best)
        else:
            # No pattern matched — store the whole payload as a plain fact.
            fact = _clean(payload)
            if fact and len(fact) >= 6:
                key = fact.casefold()
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append(_ExtractionHit(fact, "fact", 4))
        return results

    # Normal path: process each sentence independently.
    for sentence in sentences:
        candidates = []
        for pattern, category, importance in _PATTERNS:
            match = pattern.search(sentence)
            if match is None:
                continue
            fact = _clean(match.group(0))
            if not fact or len(fact) < 6:
                continue
            # Discard bare trigger phrases that captured no actual payload.
            # e.g. "Remember this", "Don't forget", "Keep in mind" alone.
            if _BARE_REMEMBER.match(fact):
                continue
            candidates.append(_ExtractionHit(fact, category, importance))
        if not candidates:
            continue
        best = max(candidates, key=lambda h: (h.importance, len(h.text)))
        key = best.text.casefold()
        if key not in seen_keys:
            seen_keys.add(key)
            results.append(best)

    return results


# ----------------------------------------------------------------- service

class MemoryService:
    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    @property
    def store(self) -> MemoryStore:
        return self._store

    async def remember(
        self, user_text: str, extraction_enabled: bool
    ) -> list[Memory]:
        if not extraction_enabled:
            return []
        stored: list[Memory] = []
        for hit in extract_facts(user_text):
            mem = await self._store.add(
                content=hit.text,
                source="heuristic",
                category=hit.category,
                importance=hit.importance,
            )
            stored.append(mem)
        return stored

    async def recall(self, query: str, limit: int) -> list[Memory]:
        return await self._store.search(query, limit)

    async def mark_used(self, memories: list[Memory]) -> None:
        await self._store.touch([m.id for m in memories])

    @staticmethod
    def memory_block(memories: list[Memory]) -> str:
        if not memories:
            return ""
        lines = "\n".join(f"- {m.content}" for m in memories)
        return (
            "\n\nLong-term memory about the user "
            "(use when relevant, silently):\n" + lines
        )
