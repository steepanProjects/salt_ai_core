"""Compile the SALT LangGraph preparation graph.

The 'prep graph' handles all non-streaming work per turn:
  context (load history + summary from SQLite)
  → memory_node (FTS5 recall)
  → memory_update_node (heuristic extraction from user message)
  → summarise_node (trigger summarisation if threshold exceeded)

Provider streaming and message persistence are handled directly by
ChatService so SSE tokens reach the client without buffering. The graph
is responsible only for deterministic, latency-tolerant setup work.

LangGraph checkpoints via MemorySaver give each conversation a
persistent state slot (thread_id = conversation_id) for the duration
of the app's lifetime. Conversation history is durably stored in
SQLite via the Database layer and reloaded by context_node on each turn.
"""

from __future__ import annotations

import functools
import logging
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from ..config import Settings
from ..database.repository import Database
from .nodes import (
    context_node,
    memory_node,
    memory_update_node,
    summarise_node,
)
from .state import SALTState

log = logging.getLogger("salt.graph.builder")


def _bind(fn: Callable, **kwargs) -> Callable:
    @functools.wraps(fn)
    async def _wrapped(state: SALTState) -> Any:
        return await fn(state, **kwargs)
    return _wrapped


def build_prep_graph(
    db: Database,
    settings: Settings,
    checkpointer: Any,
) -> Any:
    """Return a compiled StateGraph for per-turn preparation.

    Parameters
    ----------
    db:
        Shared Database instance.
    settings:
        Runtime settings.
    checkpointer:
        An opened LangGraph checkpointer instance (e.g. MemorySaver).
    """
    g: StateGraph = StateGraph(SALTState)

    g.add_node("context",
               _bind(context_node, db=db, settings=settings))
    g.add_node("memory",
               _bind(memory_node, db=db, settings=settings))
    g.add_node("memory_update",
               _bind(memory_update_node, db=db, settings=settings))
    g.add_node("summarise",
               _bind(summarise_node, db=db, settings=settings))

    g.add_edge(START, "context")
    g.add_edge("context", "memory")
    g.add_edge("memory", "memory_update")
    g.add_edge("memory_update", "summarise")
    g.add_edge("summarise", END)

    compiled = g.compile(checkpointer=checkpointer)
    log.info(
        "LangGraph prep graph compiled "
        "(context → memory → memory_update → summarise)"
    )
    return compiled
