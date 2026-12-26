"""Schema migration manager for SALT AI Core.

Maintains a ``schema_version`` table and runs idempotent DDL scripts in
order. All scripts are plain SQL strings defined in this module; no
external migration files needed. The database file lives at
``/data/salt.db`` (the HA app's private persistent data directory).

Design goals:
- Idempotent: running migrations twice is harmless.
- Additive: new columns/tables are added with IF NOT EXISTS or by
  checking schema_version first.
- Transactional: each migration version runs inside a single transaction.
- Safe: foreign keys and WAL mode are enabled before any migrations run.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("salt.db.migrations")

# Every version runs in numeric order. Already-applied versions are
# skipped. Versions must only add or extend — never drop or rename.
_MIGRATIONS: dict[int, str] = {
    1: """
-- Enable WAL mode and foreign keys.  PRAGMA statements take effect
-- immediately and must run outside the BEGIN block.
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_version (
    version  INTEGER PRIMARY KEY
);

-- Conversations: persisted across restarts.
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New conversation',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS conversations_updated_idx
    ON conversations (updated_at DESC);

-- Messages: append-only, chronological order via created_at.
CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL
                        REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK(role IN ('system','user','assistant')),
    content         TEXT NOT NULL,
    provider        TEXT,
    model           TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS messages_conversation_created_idx
    ON messages (conversation_id, created_at);

-- Conversation summaries: one per conversation, updated as more turns
-- accumulate. Stores the highest message id included in the summary so
-- new messages can be appended without re-summarising from scratch.
CREATE TABLE IF NOT EXISTS conversation_summaries (
    id                          TEXT PRIMARY KEY,
    conversation_id             TEXT NOT NULL UNIQUE
                                    REFERENCES conversations(id) ON DELETE CASCADE,
    summary                     TEXT NOT NULL,
    summarised_up_to_message_id TEXT,
    message_count_at_summary    INTEGER NOT NULL DEFAULT 0,
    created_at                  TEXT NOT NULL,
    updated_at                  TEXT NOT NULL
);

-- Long-term memories.
CREATE TABLE IF NOT EXISTS memories (
    id           TEXT PRIMARY KEY,
    content      TEXT NOT NULL,
    content_key  TEXT NOT NULL UNIQUE,
    category     TEXT NOT NULL DEFAULT 'fact'
                     CHECK(category IN
                       ('identity','preference','fact','routine','project','other')),
    source       TEXT NOT NULL DEFAULT 'heuristic'
                     CHECK(source IN ('heuristic','llm','user')),
    importance   INTEGER NOT NULL DEFAULT 3 CHECK(importance BETWEEN 1 AND 5),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    last_used_at TEXT
);

CREATE INDEX IF NOT EXISTS memories_updated_idx
    ON memories (updated_at DESC);

CREATE INDEX IF NOT EXISTS memories_category_idx
    ON memories (category);

-- FTS5 virtual table mirroring memories.content for keyword search.
-- content='' means FTS5 stores its own copy; triggers keep them in sync.
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content,
    content_id UNINDEXED,
    tokenize = 'unicode61'
);

CREATE TRIGGER IF NOT EXISTS memories_fts_insert
    AFTER INSERT ON memories BEGIN
        INSERT INTO memory_fts(content, content_id) VALUES (new.content, new.id);
    END;

CREATE TRIGGER IF NOT EXISTS memories_fts_update
    AFTER UPDATE ON memories BEGIN
        DELETE FROM memory_fts WHERE content_id = old.id;
        INSERT INTO memory_fts(content, content_id) VALUES (new.content, new.id);
    END;

CREATE TRIGGER IF NOT EXISTS memories_fts_delete
    AFTER DELETE ON memories BEGIN
        DELETE FROM memory_fts WHERE content_id = old.id;
    END;

-- Placeholder for Phase 3 semantic embeddings (unused in Phase 2).
CREATE TABLE IF NOT EXISTS memory_embeddings (
    memory_id   TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
    embedding   BLOB,
    model       TEXT,
    created_at  TEXT NOT NULL
);

-- Tool execution audit log.
CREATE TABLE IF NOT EXISTS tool_execution_logs (
    id          TEXT PRIMARY KEY,
    tool_name   TEXT NOT NULL,
    input_json  TEXT,
    output_json TEXT,
    error       TEXT,
    duration_ms INTEGER,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS tool_logs_created_idx
    ON tool_execution_logs (created_at DESC);
""",
}

CURRENT_VERSION = max(_MIGRATIONS)


def _get_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute(
            "SELECT MAX(version) FROM schema_version"
        ).fetchone()
        return row[0] or 0
    except sqlite3.OperationalError:
        return 0


def apply(db_path: str) -> None:
    """Open db_path and apply all pending migrations."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    # isolation_level="" uses Python's legacy autocommit helper; avoids
    # conflicts with executescript, which issues an implicit COMMIT first.
    conn = sqlite3.connect(
        db_path,
        check_same_thread=False,
        isolation_level="",
    )
    conn.row_factory = sqlite3.Row

    # Pragmas must run outside transactions.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")

    current = _get_version(conn)
    for version, sql in sorted(_MIGRATIONS.items()):
        if version <= current:
            continue
        log.info("Applying schema migration v%d", version)
        try:
            # executescript commits any pending transaction automatically,
            # then executes all statements; we just need to record the version.
            conn.executescript(sql)
            conn.execute("BEGIN")
            conn.execute(
                "INSERT OR REPLACE INTO schema_version(version) VALUES (?)",
                (version,),
            )
            conn.commit()
            log.info("Migration v%d applied", version)
        except Exception:
            conn.rollback()
            conn.close()
            raise

    conn.close()
    log.info("Schema at version %d (db: %s)", CURRENT_VERSION, db_path)
