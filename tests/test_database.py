"""Database layer tests — Phase 2: ConversationStore, SummaryStore, MemoryStore."""

from __future__ import annotations

import asyncio

import pytest

from app.database.migrations import apply
from app.database.repository import (
    Database,
    NotFoundError,
    build_database,
)
from app.config import Settings


def run(coro):
    return asyncio.run(coro)


def make_db(tmp_path, name="test.db") -> Database:
    path = str(tmp_path / name)
    apply(path)
    return Database(path=path)


# ====================================================== ConversationStore

def test_conversation_persist_and_reload(tmp_path):
    """Conversations survive closing and reopening the database."""
    path = str(tmp_path / "persist.db")
    apply(path)

    db1 = Database(path=path)
    conv = run(db1.conversations.create_conversation("Test convo"))
    assert conv.id
    run(db1.conversations.add_message(conv.id, "user", "hello"))
    run(db1.close())

    db2 = Database(path=path)
    convs = run(db2.conversations.list_conversations())
    assert any(c.id == conv.id for c in convs)
    msgs = run(db2.conversations.list_messages(conv.id))
    assert msgs[0].content == "hello"
    run(db2.close())


def test_conversation_crud(tmp_path):
    db = make_db(tmp_path)

    conv = run(db.conversations.create_conversation("My conv"))
    assert conv.title == "My conv"

    listed = run(db.conversations.list_conversations())
    assert any(c.id == conv.id for c in listed)

    fetched = run(db.conversations.get_conversation(conv.id))
    assert fetched.title == "My conv"

    run(db.conversations.set_conversation_title(conv.id, "Renamed"))
    assert run(db.conversations.get_conversation(conv.id)).title == "Renamed"

    run(db.conversations.delete_conversation(conv.id))
    with pytest.raises(NotFoundError):
        run(db.conversations.get_conversation(conv.id))


def test_missing_conversation_raises(tmp_path):
    db = make_db(tmp_path)
    with pytest.raises(NotFoundError):
        run(db.conversations.get_conversation("nonexistent"))


def test_message_ordering(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("order test"))
    for text in ("a", "b", "c"):
        run(db.conversations.add_message(conv.id, "user", text))
    msgs = run(db.conversations.list_messages(conv.id))
    assert [m.content for m in msgs] == ["a", "b", "c"]


def test_message_limit_returns_newest(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("limit test"))
    for i in range(10):
        run(db.conversations.add_message(conv.id, "user", str(i)))
    tail = run(db.conversations.list_messages(conv.id, limit=3))
    assert [m.content for m in tail] == ["7", "8", "9"]


def test_conversation_isolation(tmp_path):
    db = make_db(tmp_path)
    c1 = run(db.conversations.create_conversation("C1"))
    c2 = run(db.conversations.create_conversation("C2"))
    run(db.conversations.add_message(c1.id, "user", "msg-c1"))
    run(db.conversations.add_message(c2.id, "user", "msg-c2"))
    assert run(db.conversations.list_messages(c1.id))[0].content == "msg-c1"
    assert run(db.conversations.list_messages(c2.id))[0].content == "msg-c2"


def test_delete_conversation_cascades_messages(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("del"))
    run(db.conversations.add_message(conv.id, "user", "hi"))
    run(db.conversations.delete_conversation(conv.id))
    # After delete the conversation is gone.
    with pytest.raises(NotFoundError):
        run(db.conversations.get_conversation(conv.id))
    # Cascade delete must have removed the message row too.
    # list_messages queries the messages table directly by conversation_id;
    # since the row is gone it returns an empty list (not an error).
    msgs = run(db.conversations.list_messages(conv.id))
    assert msgs == []


def test_message_count(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("count"))
    for i in range(5):
        run(db.conversations.add_message(conv.id, "user", str(i)))
    assert run(db.conversations.count_messages(conv.id)) == 5


# ====================================================== SummaryStore

def test_summary_upsert_and_get(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("sum"))
    msg = run(db.conversations.add_message(conv.id, "user", "hello"))

    s = run(db.summaries.upsert(
        conv.id, "Summary text.", msg.id, 1
    ))
    assert s.summary == "Summary text."
    assert s.message_count_at_summary == 1

    fetched = run(db.summaries.get(conv.id))
    assert fetched.summary == "Summary text."

    # Upsert again (update).
    run(db.summaries.upsert(conv.id, "Updated summary.", msg.id, 2))
    assert run(db.summaries.get(conv.id)).summary == "Updated summary."


def test_summary_none_for_new_conversation(tmp_path):
    db = make_db(tmp_path)
    conv = run(db.conversations.create_conversation("no-sum"))
    assert run(db.summaries.get(conv.id)) is None


# ====================================================== MemoryStore

def test_memory_add_dedupe_persist(tmp_path):
    path = str(tmp_path / "mem.db")
    apply(path)
    db1 = Database(path=path)
    m1 = run(db1.memories.add("My name is Arun.", category="identity", importance=5))
    m2 = run(db1.memories.add("My name is Arun!", category="identity", importance=3))
    assert m1.id == m2.id  # deduped
    assert run(db1.memories.count()) == 1
    run(db1.close())

    db2 = Database(path=path)
    assert run(db2.memories.count()) == 1
    run(db2.close())


def test_memory_fts_search(tmp_path):
    db = make_db(tmp_path)
    run(db.memories.add("Remember that my water pump timer is 40 minutes."))
    run(db.memories.add("My name is Arun."))

    hits = run(db.memories.search("water pump", 10))
    assert len(hits) == 1
    assert "pump" in hits[0].content.lower()

    no_hits = run(db.memories.search("completely unrelated xyz", 10))
    assert no_hits == []


def test_memory_update(tmp_path):
    db = make_db(tmp_path)
    m = run(db.memories.add("Original content.", category="fact"))
    updated = run(db.memories.update(
        m.id, content="Updated content.", category="preference", importance=4
    ))
    assert updated.content == "Updated content."
    assert updated.category == "preference"
    assert updated.importance == 4


def test_memory_delete(tmp_path):
    db = make_db(tmp_path)
    m = run(db.memories.add("Delete me."))
    run(db.memories.delete(m.id))
    assert run(db.memories.count()) == 0
    with pytest.raises(NotFoundError):
        run(db.memories.delete(m.id))


def test_memory_clear_all(tmp_path):
    db = make_db(tmp_path)
    for i in range(5):
        run(db.memories.add(f"Fact number {i}."))
    deleted = run(db.memories.clear_all())
    assert deleted == 5
    assert run(db.memories.count()) == 0


def test_memory_category_filter(tmp_path):
    db = make_db(tmp_path)
    run(db.memories.add("I am Arun.", category="identity"))
    run(db.memories.add("I like coffee.", category="preference"))
    identities = run(db.memories.list(category="identity"))
    assert len(identities) == 1
    assert identities[0].category == "identity"


def test_memory_touch(tmp_path):
    db = make_db(tmp_path)
    m = run(db.memories.add("Touch me."))
    assert m.last_used_at is not None
    run(db.memories.touch([m.id]))
    fetched = run(db.memories.get(m.id))
    assert fetched.last_used_at is not None
