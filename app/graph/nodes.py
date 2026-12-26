"""LangGraph node functions for SALT AI Core.

Each node function is a pure async callable that receives SALTState and
returns a partial state update dict. Nodes do not stream directly; the
graph builder wires streaming through the llm_node via a callback.

Nodes in the Phase 2 graph:
 1. context_node  — load history + summary from SQLite
 2. memory_node   — FTS5 recall of relevant long-term memories
 3. llm_node      — invoke the AI provider, accumulate full response
 4. persist_node  — write assistant message + touch used memories
 5. memory_update_node — heuristic memory extraction from user turn
 6. summarise_node — trigger summarisation if threshold exceeded
"""

from __future__ import annotations

import logging

from ..config import Settings
from ..database.repository import Database, Message
from ..providers import UnknownProviderError, get_provider
from ..providers.base import AIProvider, ChatMessage, ProviderError
from ..services import language as lang
from ..services.memory import MemoryService
from ..services.summariser import Summariser
from .state import SALTState

log = logging.getLogger("salt.graph.nodes")

DEFAULT_TITLE = "New conversation"


# ========================================================= context_node

async def context_node(state: SALTState, *, db: Database,
                       settings: Settings) -> dict:
    """Load recent messages and any existing summary from SQLite."""
    cid = state["conversation_id"]

    history_rows: list[Message] = await db.conversations.list_messages(
        cid, limit=settings.history_limit
    )
    history: list[ChatMessage] = [
        ChatMessage(role=m.role, content=m.content)
        for m in history_rows
        if m.role in ("user", "assistant")
    ]

    summary_obj = await db.summaries.get(cid)
    summary = summary_obj.summary if summary_obj else None

    total = await db.conversations.count_messages(cid)
    should_summarise = (
        settings.summary_threshold > 0
        and total >= settings.summary_threshold
    )

    return {
        "history": history,
        "summary": summary,
        "should_summarise": should_summarise,
    }


# ========================================================= memory_node

async def memory_node(state: SALTState, *, db: Database,
                      settings: Settings) -> dict:
    """Retrieve relevant long-term memories via FTS5 search."""
    query = state.get("user_message", "")
    memories = await db.memories.search(query, limit=settings.memory_limit)

    from ..services.memory import MemoryService
    block = MemoryService.memory_block(memories)

    return {
        "memories": memories,
        "memory_block": block,
        "memories_used": len(memories),
    }


# ========================================================= llm_node

async def llm_node(state: SALTState, *, settings: Settings,
                   chunk_callback=None) -> dict:
    """Invoke the AI provider and collect the full response.

    ``chunk_callback``, if provided, is called with each text delta so
    the calling code can stream to the frontend while the graph continues.
    """
    try:
        provider: AIProvider = get_provider(settings)
    except UnknownProviderError as exc:
        return {"error": str(exc), "full_response": "", "response_chunks": []}

    summary = state.get("summary")
    memory_block = state.get("memory_block", "")
    history = state.get("history", [])
    user_message = state.get("user_message", "")

    # Build system content: base instructions + summary + memories
    system_parts = [settings.system_prompt]
    if summary:
        system_parts.append(
            f"\n\nSummary of earlier conversation:\n{summary}"
        )
    if memory_block:
        system_parts.append(memory_block)

    prompt: list[ChatMessage] = [
        ChatMessage(role="system", content="".join(system_parts))
    ]
    prompt.extend(history)
    prompt.append(ChatMessage(role="user", content=user_message))

    chunks: list[str] = []
    try:
        async for chunk in provider.stream_chat(prompt):
            chunks.append(chunk)
            if chunk_callback is not None:
                await chunk_callback(chunk)
    except (ProviderError, UnknownProviderError) as exc:
        err = getattr(exc, "message", str(exc))
        log.warning("Provider failure in llm_node: %s", err[:200])
        return {
            "error": err,
            "full_response": "",
            "response_chunks": [],
            "provider_name": provider.name,
            "model_name": provider.model,
        }

    full = "".join(chunks)
    return {
        "response_chunks": chunks,
        "full_response": full,
        "provider_name": provider.name,
        "model_name": provider.model,
        "error": None,
    }


# ========================================================= persist_node

async def persist_node(state: SALTState, *, db: Database) -> dict:
    """Persist the assistant message to SQLite and touch used memories."""
    cid = state["conversation_id"]
    full_response = state.get("full_response", "")
    provider_name = state.get("provider_name", "")
    model_name = state.get("model_name", "")

    if full_response:
        await db.conversations.add_message(
            conversation_id=cid,
            role="assistant",
            content=full_response,
            provider=provider_name,
            model=model_name,
        )

    memories_used: list = state.get("memories", [])
    if memories_used:
        await db.memories.touch([m.id for m in memories_used])

    return {}


# ========================================================= memory_update_node

async def memory_update_node(state: SALTState, *,
                              db: Database, settings: Settings) -> dict:
    """Extract durable facts from the user's message and store them."""
    if settings.memory_extraction != "heuristic":
        return {}

    user_message = state.get("user_message", "")
    service = MemoryService(db.memories)
    await service.remember(user_message, extraction_enabled=True)
    return {}


# ========================================================= summarise_node

async def summarise_node(state: SALTState, *, db: Database,
                         settings: Settings) -> dict:
    """Trigger conversation summarisation if the threshold was exceeded."""
    if not state.get("should_summarise"):
        return {}

    try:
        provider: AIProvider = get_provider(settings)
    except UnknownProviderError:
        return {}

    summariser = Summariser(db=db, provider=provider)
    cid = state["conversation_id"]
    await summariser.maybe_summarise(cid, settings.summary_threshold)
    return {}
