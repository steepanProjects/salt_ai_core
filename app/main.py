"""SALT AI Core — FastAPI application, Phase 2.

Startup sequence:
1. Apply SQLite schema migrations.
2. Open the shared Database.
3. Create the LangGraph MemorySaver checkpointer.
4. Build the prep graph.
5. Register built-in tools.
6. Mount middleware and routes.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Optional
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings
from .database.migrations import apply as apply_migrations
from .database.repository import NotFoundError, build_database
from .graph.builder import build_prep_graph
from .providers import available_providers
from .security import RateLimitMiddleware, TrustedSourceMiddleware, redact
from .services.chat import ChatService, ChatValidationError
from .tools.builtin import register_builtin_tools
from .tools.registry import ToolRegistry

log = logging.getLogger("salt.main")
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

settings = Settings.load()


# ----------------------------------------------------------------- models

class ConversationCreate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ChatRequest(BaseModel):
    conversation_id: UUID
    message: str = Field(min_length=1, max_length=128000)


class MemoryUpdate(BaseModel):
    content: Optional[str] = Field(default=None, min_length=1)
    category: Optional[str] = None
    importance: Optional[int] = Field(default=None, ge=1, le=5)


# ----------------------------------------------------------------- lifespan

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("SALT AI Core v2 starting: %s", redact(settings.summary()))

    # 1. Schema migrations.
    apply_migrations(settings.db_path)

    # 2. Database.
    db = build_database(settings)
    if not await db.ping():
        log.warning("SQLite ping failed — check /data permissions.")

    # 3. LangGraph checkpointer (in-process, no extra dependencies).
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.checkpoint.base import BaseCheckpointSaver

    checkpointer: BaseCheckpointSaver = MemorySaver()

    # 4. Build graph.
    prep_graph = build_prep_graph(db, settings, checkpointer)

    # 5. Tools.
    tool_registry = ToolRegistry()
    register_builtin_tools(tool_registry)

    # 6. Services.
    chat_service = ChatService(settings, db, prep_graph)

    app.state.settings = settings
    app.state.db = db
    app.state.chat_service = chat_service
    app.state.tool_registry = tool_registry
    app.state.checkpointer = checkpointer

    try:
        yield
    finally:
        await db.close()
        log.info("SALT AI Core stopped")


# ----------------------------------------------------------------- app

app = FastAPI(
    title="SALT AI Core",
    version="2.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)

app.add_middleware(RateLimitMiddleware, settings=settings)
app.add_middleware(TrustedSourceMiddleware, settings=settings)


def _svc(request: Request) -> ChatService:
    return request.app.state.chat_service


def _db(request: Request):
    return request.app.state.db


# ---------------------------------------------------------------- exception handlers

@app.exception_handler(NotFoundError)
async def _not_found(request: Request, exc: NotFoundError):
    return JSONResponse({"detail": str(exc)}, status_code=404)


@app.exception_handler(ChatValidationError)
async def _bad_message(request: Request, exc: ChatValidationError):
    status = 413 if "too long" in str(exc) else 400
    return JSONResponse({"detail": str(exc)}, status_code=status)


@app.exception_handler(Exception)
async def _unexpected(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(
        {"detail": "Internal SALT error. Check the app logs."},
        status_code=500,
    )


# ---------------------------------------------------------------- health

@app.get("/api/health")
async def health(request: Request) -> dict:
    s = request.app.state.settings
    db = request.app.state.db
    registry: ToolRegistry = request.app.state.tool_registry
    try:
        mem_count = await db.memories.count()
    except Exception:
        mem_count = None
    return {
        "status": "ok",
        "app": "SALT AI Core",
        "version": request.app.version,
        "provider": s.provider,
        "provider_ready": bool(s.groq_api_key),
        "db_backend": "sqlite",
        "db_path": s.db_path,
        "memory_count": mem_count,
        "memory_extraction": s.memory_extraction,
        "summary_threshold": s.summary_threshold,
        "tools_available": registry.available(),
        "providers_available": available_providers(),
    }


# ---------------------------------------------------------------- conversations

@app.post("/api/conversations")
async def create_conversation(body: ConversationCreate, request: Request):
    title = body.title.strip() if body.title else None
    return await _svc(request).create_conversation(title)


@app.get("/api/conversations")
async def list_conversations(request: Request):
    return await _svc(request).list_conversations()


@app.get("/api/conversations/{conversation_id}")
async def get_conversation(conversation_id: UUID, request: Request):
    return await _svc(request).get_conversation(str(conversation_id))


@app.patch("/api/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: UUID, body: ConversationRename, request: Request
):
    return await _svc(request).rename_conversation(
        str(conversation_id), body.title.strip()
    )


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: UUID, request: Request):
    await _svc(request).delete_conversation(str(conversation_id))
    return {"ok": True}


@app.get("/api/conversations/{conversation_id}/messages")
async def list_messages(conversation_id: UUID, request: Request):
    return await _svc(request).list_messages(str(conversation_id))


# ---------------------------------------------------------------- chat

@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request):
    _svc(request).validate_message(body.message)

    async def _stream() -> AsyncIterator[str]:
        async for frame in _svc(request).stream_reply(
            str(body.conversation_id), body.message
        ):
            yield frame

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------- memories

@app.get("/api/memories")
async def list_memories(
    request: Request,
    category: Optional[str] = None,
    limit: int = 50,
):
    mems = await _db(request).memories.list(
        limit=min(limit, 200),
        category=category or None,
    )
    return [_mem_payload(m) for m in mems]


@app.get("/api/memories/search")
async def search_memories(request: Request, q: str = "", limit: int = 20):
    mems = await _db(request).memories.search(q, limit=min(limit, 100))
    return [_mem_payload(m) for m in mems]


@app.get("/api/memories/{memory_id}")
async def get_memory(memory_id: str, request: Request):
    mem = await _db(request).memories.get(memory_id)
    return _mem_payload(mem)


@app.patch("/api/memories/{memory_id}")
async def update_memory(
    memory_id: str, body: MemoryUpdate, request: Request
):
    mem = await _db(request).memories.update(
        memory_id,
        content=body.content,
        category=body.category,
        importance=body.importance,
    )
    return _mem_payload(mem)


@app.delete("/api/memories/{memory_id}")
async def delete_memory(memory_id: str, request: Request):
    await _db(request).memories.delete(memory_id)
    return {"ok": True}


@app.delete("/api/memories")
async def clear_all_memories(request: Request):
    deleted = await _db(request).memories.clear_all()
    return {"deleted": deleted}


# ---------------------------------------------------------------- tools

@app.get("/api/tools")
async def list_tools(request: Request):
    registry: ToolRegistry = request.app.state.tool_registry
    tools = []
    for name in registry.available():
        t = registry.get(name)
        tools.append({
            "name": name,
            "description": t.description,
            "timeout": t.timeout,
        })
    return tools


@app.post("/api/tools/{tool_name}")
async def execute_tool(tool_name: str, request: Request):
    registry: ToolRegistry = request.app.state.tool_registry
    raw = await request.json()
    result = await registry.execute(
        tool_name, raw, db=request.app.state.db
    )
    return result.to_dict()


# ---------------------------------------------------------------- summaries

@app.get("/api/conversations/{conversation_id}/summary")
async def get_summary(conversation_id: UUID, request: Request):
    s = await _db(request).summaries.get(str(conversation_id))
    if s is None:
        return {"summary": None}
    return {
        "id": s.id,
        "conversation_id": s.conversation_id,
        "summary": s.summary,
        "message_count_at_summary": s.message_count_at_summary,
        "updated_at": s.updated_at.isoformat(),
    }


# ---------------------------------------------------------------- helpers

def _mem_payload(m) -> dict:
    return {
        "id": m.id,
        "content": m.content,
        "category": m.category,
        "source": m.source,
        "importance": m.importance,
        "created_at": m.created_at.isoformat(),
        "updated_at": m.updated_at.isoformat(),
        "last_used_at": m.last_used_at.isoformat() if m.last_used_at else None,
    }


# ---------------------------------------------------------------- static

app.mount(
    "/",
    StaticFiles(directory=str(FRONTEND_DIR), html=True),
    name="frontend",
)
