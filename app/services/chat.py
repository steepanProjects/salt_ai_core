"""Chat orchestration — Phase 2.

Architecture: hybrid graph + direct streaming.

The LangGraph graph handles all non-streaming work:
  context (load history + summary from SQLite)
  → memory_recall (FTS5 retrieve relevant long-term facts)
  → memory_update (heuristic extraction from user message)
  → summarise (trigger summarisation if threshold exceeded)

The provider stream is called directly in this service so tokens reach
the SSE client in real-time without buffering inside the graph. The
assistant message is persisted here after streaming completes.

This avoids tight coupling with LangChain's event dispatch primitives
while keeping the graph as the orchestration backbone — ready to route
tool calls, multi-step reasoning, etc. in Phase 3.

SSE frame contract (unchanged from Phase 1):
  event: meta   — conversation metadata, memories_used
  event: delta  — {"text": "..."} one or more
  event: done   — final metadata
  event: error  — {"message": "..."} terminates the stream
"""

from __future__ import annotations

import json
import logging
from typing import AsyncIterator, Any

from ..config import Settings
from ..database.repository import Database, Memory, NotFoundError
from ..providers import UnknownProviderError, get_provider
from ..providers.base import ChatMessage, ProviderError
from ..services import language as lang
from ..services.memory import MemoryService

log = logging.getLogger("salt.chat")

DEFAULT_TITLE = "New conversation"


class ChatValidationError(Exception):
    pass


class StreamEvent:
    @staticmethod
    def encode(event: str, data: dict) -> str:
        return (
            f"event: {event}\n"
            f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
        )


class ChatService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        prep_graph: Any,       # compiled LangGraph: context→memory→update→summarise
    ) -> None:
        self._settings = settings
        self._db = db
        self._prep_graph = prep_graph

    @property
    def db(self) -> Database:
        return self._db

    # ----------------------------------------------------- conversations

    async def create_conversation(self, title: str | None = None) -> dict:
        c = await self._db.conversations.create_conversation(
            title or DEFAULT_TITLE
        )
        return _conv_payload(c, [])

    async def list_conversations(self) -> list[dict]:
        convs = await self._db.conversations.list_conversations()
        return [
            {
                "id": c.id,
                "title": c.title,
                "created_at": c.created_at.isoformat(),
                "updated_at": c.updated_at.isoformat(),
            }
            for c in convs
        ]

    async def get_conversation(self, conversation_id: str) -> dict:
        c = await self._db.conversations.get_conversation(conversation_id)
        messages = await self._db.conversations.list_messages(conversation_id)
        return _conv_payload(c, messages)

    async def rename_conversation(
        self, conversation_id: str, title: str
    ) -> dict:
        await self._db.conversations.set_conversation_title(
            conversation_id, title
        )
        return await self.get_conversation(conversation_id)

    async def delete_conversation(self, conversation_id: str) -> None:
        await self._db.conversations.delete_conversation(conversation_id)

    async def list_messages(self, conversation_id: str) -> list[dict]:
        await self._db.conversations.get_conversation(conversation_id)
        msgs = await self._db.conversations.list_messages(conversation_id)
        return [_msg_payload(m) for m in msgs]

    # ------------------------------------------------------------ chat

    def validate_message(self, message: str) -> str:
        text = lang.preserve(message)
        if not text.strip():
            raise ChatValidationError("Message must not be empty.")
        if len(text) > self._settings.max_message_chars:
            raise ChatValidationError(
                f"Message is too long "
                f"(limit {self._settings.max_message_chars} chars)."
            )
        return text

    async def stream_reply(
        self, conversation_id: str, message: str
    ) -> AsyncIterator[str]:
        """Run one conversational turn, yielding SSE frames."""
        text = self.validate_message(message)

        # --- guard: conversation must exist ---
        try:
            conversation = await self._db.conversations.get_conversation(
                conversation_id
            )
        except NotFoundError:
            yield StreamEvent.encode(
                "error", {"message": "Conversation not found."}
            )
            return

        # --- persist user message ---
        user_msg = await self._db.conversations.add_message(
            conversation_id, "user", text
        )

        # --- auto-title on first user turn ---
        title = conversation.title
        if title == DEFAULT_TITLE:
            title = lang.conversation_title(text)
            await self._db.conversations.set_conversation_title(
                conversation_id, title
            )

        profile = lang.script_profile(text)

        # --- run prep graph (context + memory recall + update + summarise) ---
        config = {"configurable": {"thread_id": conversation_id}}
        initial_state = {
            "conversation_id": conversation_id,
            "user_message": text,
            "messages": [],
        }

        try:
            prep_result = await self._prep_graph.ainvoke(
                initial_state, config=config
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("Prep graph failed for %s", conversation_id)
            yield StreamEvent.encode("error", {"message": str(exc)})
            return

        # --- extract prep results ---
        history: list[ChatMessage] = prep_result.get("history", [])
        summary: str | None = prep_result.get("summary")
        memories: list[Memory] = prep_result.get("memories", [])
        memory_block: str = prep_result.get("memory_block", "")
        memories_used: int = prep_result.get("memories_used", 0)
        prep_error: str | None = prep_result.get("error")

        if prep_error:
            yield StreamEvent.encode("error", {"message": prep_error})
            return

        yield StreamEvent.encode("meta", {
            "conversation_id": conversation_id,
            "title": title,
            "user_message_id": user_msg.id,
            "language": profile["script"],
            "memories_used": memories_used,
        })

        # --- build prompt ---
        try:
            provider = get_provider(self._settings)
        except UnknownProviderError as exc:
            yield StreamEvent.encode("error", {"message": str(exc)})
            return

        system_parts = [self._settings.system_prompt]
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
        prompt.append(ChatMessage(role="user", content=text))

        # --- stream provider response ---
        accumulated: list[str] = []
        try:
            async for chunk in provider.stream_chat(prompt):
                accumulated.append(chunk)
                yield StreamEvent.encode("delta", {"text": chunk})
        except (ProviderError, UnknownProviderError) as exc:
            err = getattr(exc, "message", str(exc))
            log.warning("Provider error: %s", err[:200])
            yield StreamEvent.encode("error", {"message": err})
            return

        # --- persist assistant message ---
        full_response = "".join(accumulated)
        assistant_msg = await self._db.conversations.add_message(
            conversation_id,
            "assistant",
            full_response,
            provider=provider.name,
            model=provider.model,
        )

        # --- touch recalled memories ---
        if memories:
            await self._db.memories.touch([m.id for m in memories])

        yield StreamEvent.encode("done", {
            "conversation_id": conversation_id,
            "title": title,
            "assistant_message_id": assistant_msg.id,
            "provider": provider.name,
            "model": provider.model,
            "memories_used": memories_used,
        })


# ---------------------------------------------------------------- helpers

def _conv_payload(c, messages) -> dict:
    return {
        "id": c.id,
        "title": c.title,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
        "messages": [_msg_payload(m) for m in messages],
    }


def _msg_payload(m) -> dict:
    return {
        "id": m.id,
        "conversation_id": m.conversation_id,
        "role": m.role,
        "content": m.content,
        "provider": m.provider,
        "model": m.model,
        "created_at": m.created_at.isoformat(),
    }
