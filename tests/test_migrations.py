"""Schema migration tests."""

import sqlite3

from app.database.migrations import CURRENT_VERSION, apply


def test_apply_creates_all_tables(tmp_path):
    db_path = str(tmp_path / "test.db")
    apply(db_path)

    conn = sqlite3.connect(db_path)
    tables = {
        row[0] for row in
        conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    conn.close()

    expected = {
        "schema_version", "conversations", "messages",
        "conversation_summaries", "memories",
        "memory_embeddings", "tool_execution_logs",
    }
    assert expected.issubset(tables)


def test_apply_records_version(tmp_path):
    db_path = str(tmp_path / "test.db")
    apply(db_path)
    conn = sqlite3.connect(db_path)
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn.close()
    assert version == CURRENT_VERSION


def test_apply_is_idempotent(tmp_path):
    db_path = str(tmp_path / "test.db")
    apply(db_path)
    apply(db_path)   # second call must not raise
    apply(db_path)


def test_wal_mode_enabled(tmp_path):
    db_path = str(tmp_path / "test.db")
    apply(db_path)
    conn = sqlite3.connect(db_path)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert mode == "wal"


def test_foreign_keys_enabled(tmp_path):
    db_path = str(tmp_path / "test.db")
    apply(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    # Inserting a message with a non-existent conversation must fail.
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO messages(id,conversation_id,role,content,created_at)"
            " VALUES('x','nonexistent','user','hi','2026-01-01T00:00:00')"
        )
        conn.execute("COMMIT")
        assert False, "FK constraint should have raised"
    except sqlite3.IntegrityError:
        pass
    finally:
        conn.execute("ROLLBACK")
    conn.close()
