"""Memory extraction, ranking and service tests — Phase 2."""

from __future__ import annotations

import asyncio

from app.database.migrations import apply
from app.database.repository import Database
from app.services.memory import MemoryService, extract_facts, tokens_of


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- extraction

def test_extracts_remember_statement():
    facts = extract_facts(
        "Hey. Remember that my water pump timer is 40 minutes. "
        "Weather is nice."
    )
    assert any("pump timer" in f.text.lower() for f in facts)


def test_extracts_identity():
    facts = extract_facts("My name is Arun.")
    assert facts and facts[0].category == "identity"
    assert facts[0].importance >= 5


def test_extracts_preference():
    facts = extract_facts("I prefer replies in Tamil.")
    assert facts and facts[0].category == "preference"


def test_extracts_tamil_script():
    facts = extract_facts("நினைவில் வை: என் அப்பா பெயர் ராம்.")
    assert facts and "ராம்" in facts[0].text


def test_extracts_routine():
    facts = extract_facts("Every morning I check the pump status.")
    assert facts and facts[0].category == "routine"


def test_bare_remember_this_uses_preceding_sentence():
    """'En appa peru Ponraj. Remember this.' must store the name, not 'Remember this'."""
    facts = extract_facts("En appa peru Ponraj. Remember this.")
    assert facts
    assert any("Ponraj" in f.text for f in facts)
    # Must NOT store the bare trigger phrase alone
    assert not any(f.text.strip().lower() == "remember this" for f in facts)


def test_family_relation_name_patterns():
    facts = extract_facts("En appa peru Ponraj.")
    assert facts and "Ponraj" in facts[0].text
    assert facts[0].category == "identity"

    facts2 = extract_facts("My dad's name is Ponraj.")
    assert facts2 and "Ponraj" in facts2[0].text
    assert facts2[0].category == "identity"

    facts3 = extract_facts("En amma peru Jayanthi.")
    assert facts3 and "Jayanthi" in facts3[0].text


def test_bare_remember_alone_stores_nothing():
    """A standalone 'Remember this.' with nothing preceding has no fact to store."""
    assert extract_facts("Remember this.") == []
    assert extract_facts("Don't forget.") == []


def test_multi_sentence_remember_with_name():
    """Full sentence + bare remember = full sentence stored."""
    facts = extract_facts("My water pump runs at 6am. Remember this.")
    assert facts
    # The pump fact should be what gets stored
    assert any("pump" in f.text.lower() or "6am" in f.text for f in facts)



def test_plain_chatter_extracts_nothing():
    assert extract_facts("How are you today?") == []
    assert extract_facts("") == []

    facts = extract_facts(
        "Remember that I like tea. Remember that I like tea. "
        "Don't forget the gate code is 4321."
    )
    assert len(facts) == 2


def test_one_fact_per_sentence():
    facts = extract_facts(
        "My name is Arun. I prefer coffee. Keep in mind the timer is 30."
    )
    assert len(facts) == 3


# ---------------------------------------------------------------- tokens

def test_tokens_skip_stopwords():
    tokens = tokens_of("What is the WATER pump timer?")
    assert "water" in tokens and "pump" in tokens
    assert "what" not in tokens


def test_tokens_include_tamil():
    assert "நினைவில்" in tokens_of("நினைவில் வை ராம்")


# ---------------------------------------------------------------- service

def test_service_stores_and_recalls(tmp_path):
    path = str(tmp_path / "svc.db")
    apply(path)
    db = Database(path=path)
    service = MemoryService(db.memories)

    run(service.remember("Remember that my pump timer is 40 minutes.", True))
    run(service.remember("My name is Arun.", True))
    assert run(db.memories.count()) == 2

    recalled = run(service.recall("what is the pump timer", 8))
    assert any("pump" in m.content.lower() for m in recalled)


def test_service_extraction_off(tmp_path):
    path = str(tmp_path / "off.db")
    apply(path)
    db = Database(path=path)
    service = MemoryService(db.memories)
    run(service.remember("Remember everything!", False))
    assert run(db.memories.count()) == 0


def test_memory_block_format(tmp_path):
    path = str(tmp_path / "blk.db")
    apply(path)
    db = Database(path=path)
    service = MemoryService(db.memories)
    assert MemoryService.memory_block([]) == ""
    mems = run(service.remember("My name is Arun.", True))
    block = MemoryService.memory_block(mems)
    assert block.startswith("\n\nLong-term memory")
    assert "Arun" in block
