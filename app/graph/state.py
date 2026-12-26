"""SALTState — the shared state typed-dict that flows through the graph.

Each node receives the current state dict and returns a partial update.
LangGraph merges the update into the channel using the channel's reducer
(default is "replace"). List channels use "append" reducers declared in
the graph builder.
"""

from __future__ import annotations

from typing import Annotated, Any

from langgraph.graph import add_messages
from typing_extensions import TypedDict

from ..providers.base import ChatMessage


class SALTState(TypedDict, total=False):
    # Routing / input
    conversation_id: str
    user_message: str

    # Context assembled by context_node
    summary: str | None
    history: list[ChatMessage]           # recent session turns

    # Memory
    memories: list[Any]                  # list[Memory] from MemoryStore
    memory_block: str                    # formatted for the system prompt

    # LLM messages channel — append-reducer so nodes can push messages
    messages: Annotated[list[ChatMessage], add_messages]

    # Streaming output accumulated by llm_node
    response_chunks: list[str]
    full_response: str

    # Metadata emitted to the frontend via the meta SSE frame
    provider_name: str
    model_name: str
    language: str
    memories_used: int
    title: str

    # Short-term memory / summarisation
    should_summarise: bool

    # Tool results (Phase 2 framework; actual tool calling in Phase 3)
    tool_results: list[dict]

    # Error passthrough
    error: str | None
