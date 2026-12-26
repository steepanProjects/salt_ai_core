"""Conversation summariser for short-term memory management.

When a conversation grows beyond ``summary_threshold`` messages, the oldest
turns are summarised into a single paragraph via the AI provider. The
summary is stored in SQLite and injected at the top of the context window
for future turns, keeping the prompt size flat regardless of conversation
length.

Summarisation happens at most once per ``stream_reply`` call and only when
the threshold is crossed. Existing summaries are updated incrementally:
only the new unsummarised turns are sent to the model.
"""

from __future__ import annotations

import logging

from ..database.repository import ConversationSummary, Database, Message
from ..providers.base import AIProvider, ChatMessage, ProviderError

log = logging.getLogger("salt.summariser")

_SUMMARISE_PROMPT = (
    "You are a conversation memory assistant. Summarise the following "
    "conversation history concisely in 2–4 sentences, preserving key "
    "facts, decisions and the user's preferred language. "
    "Do not add commentary. Output the summary only."
)


class Summariser:
    def __init__(self, db: Database, provider: AIProvider) -> None:
        self._db = db
        self._provider = provider

    async def maybe_summarise(
        self, conversation_id: str, threshold: int
    ) -> ConversationSummary | None:
        """Summarise if the conversation has grown past ``threshold`` messages.

        Returns the updated/new summary, or None if no summarisation
        was needed or if the provider call failed (non-fatal).
        """
        total = await self._db.conversations.count_messages(conversation_id)
        if total <= threshold:
            return None

        existing = await self._db.summaries.get(conversation_id)
        already_summarised = (
            existing.message_count_at_summary if existing else 0
        )
        # Only summarise if there are genuinely new unsummarised messages.
        if total - already_summarised < max(4, threshold // 3):
            return existing

        # Fetch all messages; we summarise everything before the most
        # recent (threshold // 2) turns to leave a fresh tail in context.
        all_messages = await self._db.conversations.list_messages(
            conversation_id
        )
        tail_size = max(2, threshold // 2)
        to_summarise = all_messages[: len(all_messages) - tail_size]
        if not to_summarise:
            return existing

        return await self._do_summarise(
            conversation_id, to_summarise, existing
        )

    async def _do_summarise(
        self, conversation_id: str,
        messages: list[Message],
        existing: ConversationSummary | None,
    ) -> ConversationSummary | None:
        lines: list[str] = []
        if existing:
            lines.append(f"Previous summary: {existing.summary}")
            lines.append("")
        for msg in messages:
            lines.append(f"{msg.role.upper()}: {msg.content}")
        conversation_text = "\n".join(lines)

        prompt: list[ChatMessage] = [
            ChatMessage(role="system", content=_SUMMARISE_PROMPT),
            ChatMessage(role="user", content=conversation_text),
        ]

        try:
            chunks: list[str] = []
            async for chunk in self._provider.stream_chat(prompt):
                chunks.append(chunk)
            summary_text = "".join(chunks).strip()
        except ProviderError as exc:
            log.warning("Summarisation failed: %s", exc.message)
            return existing

        if not summary_text:
            return existing

        last_msg = messages[-1]
        updated = await self._db.summaries.upsert(
            conversation_id=conversation_id,
            summary=summary_text,
            up_to_message_id=last_msg.id,
            message_count=await self._db.conversations.count_messages(
                conversation_id
            ),
        )
        log.info(
            "Summary updated for conversation %s (%d messages → %d chars)",
            conversation_id, len(messages), len(summary_text),
        )
        return updated
