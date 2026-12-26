"""Persistence layer for SALT AI Core — local SQLite only.

Three stores share one SQLite connection pool (single connection + WAL):

* :class:`ConversationStore`  — persistent conversations + messages.
  Survives restarts. Loaded back into the sidebar on start.
* :class:`SummaryStore`       — conversation summaries for short-term memory.
* :class:`MemoryStore`        — long-term fact memories with FTS5 keyword search.

All blocking sqlite3 calls are dispatched via asyncio.to_thread so the
event loop is never stalled. A single shared connection in WAL mode gives
safe concurrent reads and serialised writes.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from ..config import Settings

log = logging.getLogger("salt.db")

DEFAULT_DB_PATH = "/data/salt.db"


# ------------------------------------------------------------------ helpers

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _require_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _memory_key(content: str) -> str:
    """Whitespace-normalised, case-folded, trailing-punctuation-stripped key."""
    import re
    stripped = re.sub(r"[,;:\-\.!?…।]+$", "", " ".join(content.split()))
    return stripped.casefold()


# ---------------------------------------------------------------- dataclasses

class NotFoundError(Exception):
    """Requested object does not exist."""


@dataclass
class Conversation:
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


@dataclass
class Message:
    id: str
    conversation_id: str
    role: str
    content: str
    provider: str | None
    model: str | None
    created_at: datetime


@dataclass
class ConversationSummary:
    id: str
    conversation_id: str
    summary: str
    summarised_up_to_message_id: str | None
    message_count_at_summary: int
    created_at: datetime
    updated_at: datetime


@dataclass
class Memory:
    id: str
    content: str
    source: str
    category: str
    importance: int
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None


# ---------------------------------------------------------------- row helpers

def _row_conversation(row) -> Conversation:
    return Conversation(
        id=row[0], title=row[1],
        created_at=_require_dt(row[2]),
        updated_at=_require_dt(row[3]),
    )


def _row_message(row) -> Message:
    return Message(
        id=row[0], conversation_id=row[1], role=row[2], content=row[3],
        provider=row[4], model=row[5],
        created_at=_require_dt(row[6]),
    )


def _row_summary(row) -> ConversationSummary:
    return ConversationSummary(
        id=row[0], conversation_id=row[1], summary=row[2],
        summarised_up_to_message_id=row[3],
        message_count_at_summary=row[4],
        created_at=_require_dt(row[5]),
        updated_at=_require_dt(row[6]),
    )


def _row_memory(row) -> Memory:
    return Memory(
        id=row[0], content=row[1], source=row[2],
        category=row[3], importance=int(row[4]),
        created_at=_require_dt(row[5]),
        updated_at=_require_dt(row[6]),
        last_used_at=_parse_dt(row[7]),
    )


# ---------------------------------------------------------------- connection

class _DB:
    """Shared sqlite3 connection with WAL mode + foreign keys."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._conn: sqlite3.Connection | None = None

    def open(self) -> sqlite3.Connection:
        if self._conn is None:
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
            # isolation_level="" lets us issue BEGIN/COMMIT explicitly while
            # still staying compatible with executescript in migrations.
            conn = sqlite3.connect(
                self._path, check_same_thread=False, isolation_level=""
            )
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.row_factory = sqlite3.Row
            self._conn = conn
            log.info("SQLite opened at %s", self._path)
        return self._conn

    @contextlib.contextmanager
    def tx(self) -> Generator[sqlite3.Connection, None, None]:
        conn = self.open()
        conn.execute("BEGIN")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
            self._conn = None


# ============================================================ ConversationStore

class ConversationStore:
    """Persistent conversations and messages in SQLite."""

    backend = "sqlite"

    def __init__(self, db: _DB) -> None:
        self._db = db

    async def ping(self) -> bool:
        def _check():
            return self._db.open().execute("SELECT 1").fetchone()[0] == 1
        try:
            return await asyncio.to_thread(_check)
        except Exception as exc:
            log.warning("SQLite ping failed: %s", exc)
            return False

    # ------------------------------------------------- conversations

    async def create_conversation(self, title: str) -> Conversation:
        now = _now_iso()
        cid = str(uuid.uuid4())

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "INSERT INTO conversations(id,title,created_at,updated_at)"
                    " VALUES(?,?,?,?)",
                    (cid, title, now, now),
                )
            return Conversation(
                id=cid, title=title,
                created_at=_require_dt(now),
                updated_at=_require_dt(now),
            )

        return await asyncio.to_thread(_run)

    async def list_conversations(self) -> list[Conversation]:
        def _run():
            rows = self._db.open().execute(
                "SELECT id,title,created_at,updated_at"
                " FROM conversations ORDER BY updated_at DESC"
            ).fetchall()
            return [_row_conversation(r) for r in rows]

        return await asyncio.to_thread(_run)

    async def get_conversation(self, conversation_id: str) -> Conversation:
        def _run():
            row = self._db.open().execute(
                "SELECT id,title,created_at,updated_at"
                " FROM conversations WHERE id=?",
                (conversation_id,),
            ).fetchone()
            return row

        row = await asyncio.to_thread(_run)
        if row is None:
            raise NotFoundError(f"Conversation {conversation_id} not found")
        return _row_conversation(row)

    async def set_conversation_title(
        self, conversation_id: str, title: str
    ) -> None:
        now = _now_iso()

        def _run():
            with self._db.tx() as conn:
                cur = conn.execute(
                    "UPDATE conversations SET title=?,updated_at=? WHERE id=?",
                    (title, now, conversation_id),
                )
                return cur.rowcount

        changed = await asyncio.to_thread(_run)
        if not changed:
            raise NotFoundError(f"Conversation {conversation_id} not found")

    async def touch_conversation(self, conversation_id: str) -> None:
        now = _now_iso()

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "UPDATE conversations SET updated_at=? WHERE id=?",
                    (now, conversation_id),
                )

        await asyncio.to_thread(_run)

    async def delete_conversation(self, conversation_id: str) -> None:
        def _run():
            with self._db.tx() as conn:
                cur = conn.execute(
                    "DELETE FROM conversations WHERE id=?", (conversation_id,)
                )
                return cur.rowcount

        deleted = await asyncio.to_thread(_run)
        if not deleted:
            raise NotFoundError(f"Conversation {conversation_id} not found")

    # ------------------------------------------------- messages

    async def add_message(
        self, conversation_id: str, role: str, content: str,
        provider: str | None = None, model: str | None = None,
    ) -> Message:
        now = _now_iso()
        mid = str(uuid.uuid4())

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "INSERT INTO messages"
                    "(id,conversation_id,role,content,provider,model,created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (mid, conversation_id, role, content, provider, model, now),
                )
                conn.execute(
                    "UPDATE conversations SET updated_at=? WHERE id=?",
                    (now, conversation_id),
                )
            return Message(
                id=mid, conversation_id=conversation_id, role=role,
                content=content, provider=provider, model=model,
                created_at=_require_dt(now),
            )

        return await asyncio.to_thread(_run)

    async def list_messages(
        self, conversation_id: str, limit: int | None = None,
        offset_id: str | None = None,
    ) -> list[Message]:
        def _run():
            if limit is not None:
                rows = self._db.open().execute(
                    "SELECT id,conversation_id,role,content,provider,model,created_at"
                    " FROM ("
                    "   SELECT id,conversation_id,role,content,provider,model,created_at"
                    "   FROM messages WHERE conversation_id=?"
                    "   ORDER BY created_at DESC LIMIT ?"
                    " ) ORDER BY created_at ASC",
                    (conversation_id, int(limit)),
                ).fetchall()
            else:
                rows = self._db.open().execute(
                    "SELECT id,conversation_id,role,content,provider,model,created_at"
                    " FROM messages WHERE conversation_id=?"
                    " ORDER BY created_at ASC",
                    (conversation_id,),
                ).fetchall()
            return [_row_message(r) for r in rows]

        return await asyncio.to_thread(_run)

    async def count_messages(self, conversation_id: str) -> int:
        def _run():
            return self._db.open().execute(
                "SELECT count(*) FROM messages WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0]

        return await asyncio.to_thread(_run)


# ============================================================ SummaryStore

class SummaryStore:
    """Stores and retrieves conversation summaries."""

    def __init__(self, db: _DB) -> None:
        self._db = db

    async def get(self, conversation_id: str) -> ConversationSummary | None:
        def _run():
            row = self._db.open().execute(
                "SELECT id,conversation_id,summary,"
                "summarised_up_to_message_id,message_count_at_summary,"
                "created_at,updated_at"
                " FROM conversation_summaries WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            return row

        row = await asyncio.to_thread(_run)
        return _row_summary(row) if row else None

    async def upsert(
        self, conversation_id: str, summary: str,
        up_to_message_id: str | None, message_count: int,
    ) -> ConversationSummary:
        now = _now_iso()
        sid = str(uuid.uuid4())

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "INSERT INTO conversation_summaries"
                    "(id,conversation_id,summary,"
                    " summarised_up_to_message_id,message_count_at_summary,"
                    " created_at,updated_at)"
                    " VALUES(?,?,?,?,?,?,?)"
                    " ON CONFLICT(conversation_id) DO UPDATE SET"
                    "   summary=excluded.summary,"
                    "   summarised_up_to_message_id=excluded.summarised_up_to_message_id,"
                    "   message_count_at_summary=excluded.message_count_at_summary,"
                    "   updated_at=excluded.updated_at",
                    (sid, conversation_id, summary,
                     up_to_message_id, message_count, now, now),
                )
                row = conn.execute(
                    "SELECT id,conversation_id,summary,"
                    "summarised_up_to_message_id,message_count_at_summary,"
                    "created_at,updated_at"
                    " FROM conversation_summaries WHERE conversation_id=?",
                    (conversation_id,),
                ).fetchone()
            return _row_summary(row)

        return await asyncio.to_thread(_run)

    async def delete(self, conversation_id: str) -> None:
        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "DELETE FROM conversation_summaries WHERE conversation_id=?",
                    (conversation_id,),
                )

        await asyncio.to_thread(_run)


# ============================================================ MemoryStore

class MemoryStore:
    """Long-term fact memories with FTS5 keyword retrieval."""

    backend = "sqlite"

    def __init__(self, db: _DB) -> None:
        self._db = db

    _COLS = (
        "id,content,source,category,importance,"
        "created_at,updated_at,last_used_at"
    )

    async def add(
        self, content: str, source: str = "heuristic",
        category: str = "fact", importance: int = 3,
        key: str | None = None,
    ) -> Memory:
        normalized = key or _memory_key(content)
        now = _now_iso()
        mid = str(uuid.uuid4())

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "INSERT INTO memories"
                    "(id,content,content_key,source,category,importance,"
                    " created_at,updated_at,last_used_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(content_key) DO UPDATE SET"
                    "   updated_at=excluded.updated_at,"
                    "   last_used_at=excluded.last_used_at,"
                    "   importance=MAX(memories.importance,excluded.importance)",
                    (mid, content, normalized, source, category,
                     importance, now, now, now),
                )
                row = conn.execute(
                    f"SELECT {self._COLS} FROM memories WHERE content_key=?",
                    (normalized,),
                ).fetchone()
            return _row_memory(row)

        return await asyncio.to_thread(_run)

    async def update(
        self, memory_id: str, content: str | None = None,
        category: str | None = None, importance: int | None = None,
    ) -> Memory:
        now = _now_iso()

        def _run():
            sets, params = [], []
            if content is not None:
                sets += ["content=?", "content_key=?", "updated_at=?"]
                params += [content, _memory_key(content), now]
            if category is not None:
                sets += ["category=?", "updated_at=?"]
                params += [category, now]
            if importance is not None:
                sets += ["importance=?", "updated_at=?"]
                params += [importance, now]
            if not sets:
                raise ValueError("No fields to update")
            params.append(memory_id)
            with self._db.tx() as conn:
                cur = conn.execute(
                    f"UPDATE memories SET {','.join(sets)} WHERE id=?",
                    params,
                )
                if not cur.rowcount:
                    raise NotFoundError(f"Memory {memory_id} not found")
                row = conn.execute(
                    f"SELECT {self._COLS} FROM memories WHERE id=?",
                    (memory_id,),
                ).fetchone()
            return _row_memory(row)

        return await asyncio.to_thread(_run)

    async def delete(self, memory_id: str) -> None:
        def _run():
            with self._db.tx() as conn:
                cur = conn.execute(
                    "DELETE FROM memories WHERE id=?", (memory_id,)
                )
                return cur.rowcount

        deleted = await asyncio.to_thread(_run)
        if not deleted:
            raise NotFoundError(f"Memory {memory_id} not found")

    async def clear_all(self) -> int:
        def _run():
            with self._db.tx() as conn:
                cur = conn.execute("DELETE FROM memories")
                return cur.rowcount

        return await asyncio.to_thread(_run)

    async def touch(self, memory_ids: list[str]) -> None:
        if not memory_ids:
            return
        now = _now_iso()

        def _run():
            with self._db.tx() as conn:
                conn.executemany(
                    "UPDATE memories SET last_used_at=? WHERE id=?",
                    [(now, mid) for mid in memory_ids],
                )

        await asyncio.to_thread(_run)

    async def list(
        self, limit: int | None = None, category: str | None = None,
    ) -> list[Memory]:
        def _run():
            cond = "WHERE category=?" if category else ""
            params = (category,) if category else ()
            sql = (
                f"SELECT {self._COLS} FROM memories"
                f" {cond} ORDER BY updated_at DESC"
            )
            if limit is not None:
                sql += " LIMIT ?"
                params = params + (int(limit),)
            return [_row_memory(r)
                    for r in self._db.open().execute(sql, params).fetchall()]

        return await asyncio.to_thread(_run)

    async def search(self, query: str, limit: int) -> list[Memory]:
        """FTS5 keyword search over memory content, ranked by BM25."""
        if not query or not query.strip():
            return await self.list(limit)

        def _run():
            # Build FTS5 query: individual tokens joined as OR phrase
            from ..services.memory import tokens_of
            tokens = tokens_of(query)
            if not tokens:
                return []
            fts_query = " OR ".join(tokens)
            rows = self._db.open().execute(
                "SELECT m.id,m.content,m.source,m.category,m.importance,"
                "       m.created_at,m.updated_at,m.last_used_at"
                " FROM memory_fts f"
                " JOIN memories m ON m.id = f.content_id"
                " WHERE memory_fts MATCH ?"
                " ORDER BY rank LIMIT ?",
                (fts_query, int(limit)),
            ).fetchall()
            return [_row_memory(r) for r in rows]

        return await asyncio.to_thread(_run)

    async def get(self, memory_id: str) -> Memory:
        def _run():
            return self._db.open().execute(
                f"SELECT {self._COLS} FROM memories WHERE id=?",
                (memory_id,),
            ).fetchone()

        row = await asyncio.to_thread(_run)
        if row is None:
            raise NotFoundError(f"Memory {memory_id} not found")
        return _row_memory(row)

    async def count(self) -> int:
        def _run():
            return self._db.open().execute(
                "SELECT count(*) FROM memories"
            ).fetchone()[0]

        return await asyncio.to_thread(_run)


# ============================================================ ToolLogStore

class ToolLogStore:
    def __init__(self, db: _DB) -> None:
        self._db = db

    async def log(
        self, tool_name: str, input_json: str | None,
        output_json: str | None, error: str | None, duration_ms: int,
    ) -> None:
        now = _now_iso()
        lid = str(uuid.uuid4())

        def _run():
            with self._db.tx() as conn:
                conn.execute(
                    "INSERT INTO tool_execution_logs"
                    "(id,tool_name,input_json,output_json,error,duration_ms,created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (lid, tool_name, input_json, output_json,
                     error, duration_ms, now),
                )

        await asyncio.to_thread(_run)


# ============================================================ Database facade

class Database:
    """Single entry-point that owns the shared SQLite connection."""

    def __init__(self, path: str = DEFAULT_DB_PATH) -> None:
        self._path = path
        self._db = _DB(path)
        self.conversations = ConversationStore(self._db)
        self.summaries = SummaryStore(self._db)
        self.memories = MemoryStore(self._db)
        self.tool_logs = ToolLogStore(self._db)

    @property
    def path(self) -> str:
        return self._path

    async def ping(self) -> bool:
        return await self.conversations.ping()

    async def close(self) -> None:
        await asyncio.to_thread(self._db.close)


def build_database(settings: Settings) -> Database:
    return Database(path=settings.db_path)
