"""LangGraph prep graph tests — Phase 2."""

from __future__ import annotations

import asyncio

import pytest
from langgraph.checkpoint.memory import MemorySaver

from app.config import Settings
from app.database.migrations import apply
from app.database.repository import Database
from app.graph.builder import build_prep_graph


async def _make(tmp_path, name="g"):
    db_path = str(tmp_path / f"{name}.db")
    ck_path = str(tmp_path / f"{name}_ck.db")
    apply(db_path)
    db = Database(path=db_path)
    settings = Settings(
        db_path=db_path, checkpoint_db_path=ck_path,
        groq_api_key="test-key", groq_model="mock-model",
        memory_extraction="off", history_limit=5,
        summary_threshold=100,
    )
    return db, settings


@pytest.mark.asyncio
async def test_graph_runs_without_error(tmp_path):
    db, settings = await _make(tmp_path, "run")
    conv = await db.conversations.create_conversation("Test")

    graph = build_prep_graph(db, settings, MemorySaver())
    result = await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "hi", "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )

    assert result.get("error") is None
    assert "history" in result


@pytest.mark.asyncio
async def test_graph_loads_persisted_history(tmp_path):
    db, settings = await _make(tmp_path, "hist")
    conv = await db.conversations.create_conversation("History test")
    await db.conversations.add_message(conv.id, "user", "turn 1")
    await db.conversations.add_message(conv.id, "assistant", "reply 1")

    graph = build_prep_graph(db, settings, MemorySaver())
    result = await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "turn 2", "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )

    history = result.get("history", [])
    assert any(m.role == "user" and m.content == "turn 1" for m in history)
    assert any(m.role == "assistant" and m.content == "reply 1" for m in history)


@pytest.mark.asyncio
async def test_graph_recalls_relevant_memory(tmp_path):
    db, base_settings = await _make(tmp_path, "mem")
    settings = Settings(
        db_path=base_settings.db_path,
        checkpoint_db_path=base_settings.checkpoint_db_path,
        groq_api_key="test-key", groq_model="mock-model",
        memory_limit=5, memory_extraction="off",
        summary_threshold=100,
    )
    await db.memories.add("water pump timer is 40 minutes", category="fact")
    conv = await db.conversations.create_conversation("Mem test")

    graph = build_prep_graph(db, settings, MemorySaver())
    result = await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "what is the pump timer?",
         "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )

    assert result.get("memories_used", 0) >= 1
    assert "pump" in result.get("memory_block", "").lower()


@pytest.mark.asyncio
async def test_graph_extracts_memory_from_user_message(tmp_path):
    db, base_settings = await _make(tmp_path, "ext")
    settings = Settings(
        db_path=base_settings.db_path,
        checkpoint_db_path=base_settings.checkpoint_db_path,
        groq_api_key="test-key", groq_model="mock-model",
        memory_extraction="heuristic", summary_threshold=100,
    )
    conv = await db.conversations.create_conversation("Extract test")

    graph = build_prep_graph(db, settings, MemorySaver())
    await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "Remember that my gate code is 4321.",
         "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )

    # memory_update_node should have stored the fact
    count = await db.memories.count()
    assert count >= 1
    hits = await db.memories.search("gate code", 5)
    assert hits


@pytest.mark.asyncio
async def test_graph_checkpoint_persists_across_invocations(tmp_path):
    """The same thread_id picks up where it left off."""
    db, settings = await _make(tmp_path, "ckpt")
    conv = await db.conversations.create_conversation("Ckpt test")

    ck = MemorySaver()
    graph = build_prep_graph(db, settings, ck)
    # First invocation
    await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "first", "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )
    # Second invocation — the checkpoint must exist and not raise
    result2 = await graph.ainvoke(
        {"conversation_id": conv.id,
         "user_message": "second", "messages": []},
        config={"configurable": {"thread_id": conv.id}},
    )

    assert result2.get("error") is None
