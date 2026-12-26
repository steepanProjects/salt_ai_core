# SALT AI Core — API Reference

All endpoints are JSON-over-HTTP and are reachable only through Home
Assistant Ingress (`/api/hassio_ingress/<token>/…`) or on `127.0.0.1`
inside the app container. There is no public port. Requests from any
source other than the Supervisor proxy (`172.30.32.2`) are rejected with
`403`, and API routes (except `/api/health`) are rate limited per source
with a configurable token bucket.

Streaming chat responses use Server-Sent Events over `POST` (the browser
consumes them with `fetch` + a readable body, not `EventSource`, which is
GET-only).

---

## GET /api/health

Reports readiness without leaking configuration.

```json
{
  "status": "ok",
  "app": "SALT AI Core",
  "version": "1.0.0",
  "provider": "groq",
  "provider_ready": true,
  "session": "memory",
  "memory": "postgres",
  "memory_ok": true,
  "memory_extraction": "heuristic",
  "memory_limit": 8,
  "memory_count": 42,
  "providers_available": ["groq", "mock"]
}
```

* `provider_ready` is `false` when the Groq API key option is empty.
* `session` is always `memory`: conversations are volatile by design.
* `memory` is `postgres` when a database URL is configured, `memory`
  otherwise; `memory` mode means remembered facts live only as long as
  the app process. `memory_count` is the number of stored facts.

## POST /api/conversations

Create a conversation. Conversations are session-scoped and volatile:
they (and their messages) exist only in the running app process and are
never persisted to the database. Restarting the app clears the sidebar.

Request body (optional):

```json
{ "title": "வீட்டு உதவியாளர்" }
```

Response `200`:

```json
{
  "id": "9b6a…-uuid",
  "title": "வீட்டு உதவியாளர்",
  "created_at": "2026-12-25T10:00:00+00:00",
  "updated_at": "2026-12-25T10:00:00+00:00",
  "messages": []
}
```

If no title is given, the first user message names the conversation
(derived from the user's own words and script, truncated to ~60
characters).

## GET /api/conversations

List conversations, newest activity first. Response: array of
`{ id, title, created_at, updated_at }`.

## GET /api/conversations/{id}

One conversation including its full message history.

## DELETE /api/conversations/{id}

Delete a conversation and its messages (cascade). Returns
`{ "ok": true }`. Unknown ids yield `404`
`{ "detail": "Conversation not found." }`.

## GET /api/conversations/{id}/messages

Message history of one conversation within the current session, oldest
first. Each message:

```json
{
  "id": "…",
  "conversation_id": "…",
  "role": "assistant",
  "content": "வணக்கம்! என்ன உதவி வேண்டும்?",
  "provider": "groq",
  "model": "llama-3.3-70b-versatile",
  "created_at": "2026-12-25T10:01:12+00:00"
}
```

## POST /api/chat

Send one user turn and stream the assistant reply.

Request body:

```json
{ "conversation_id": "9b6a…-uuid", "message": "vanakkam SALT!" }
```

Validation:

* `conversation_id` must be a UUID → otherwise `422`.
* `message` must be non-empty → `422` (missing/empty) or `400`
  (whitespace-only).
* `message` longer than the `max_message_chars` option → `413`.

Response `200` with `Content-Type: text/event-stream`. Frames:

1. `event: meta` — `conversation_id`, `title`, `user_message_id`,
   `provider`, `model`, `memories_used` (how many remembered facts were
   injected into the system prompt for this turn), and `language`
   (detected script class: `tamil`, `latin`, `mixed_tamil_latin`,
   `other`, `empty`).
2. `event: delta` — `{ "text": "…" }` zero or more times, streamed as
   the provider produces them. Tamil Unicode passes through unescaped.
3. `event: error` — `{ "message": "…" }` if the provider fails or the
   conversation disappears mid-request. The stream ends after this frame.
4. `event: done` — `assistant_message_id`, `title`, `provider`,
   `model`, `memories_used`. Emitted only after the full reply has been
   stored in the session.

Example stream:

```
event: meta
data: {"conversation_id": "9b6a…", "title": "vanakkam SALT!", "user_message_id": "…", "provider": "groq", "model": "llama-3.3-70b-versatile", "language": "latin"}

event: delta
data: {"text": "வ"}

event: delta
data: {"text": "ணக்கம்!"}

event: done
data: {"conversation_id": "9b6a…", "title": "vanakkam SALT!", "assistant_message_id": "…", "provider": "groq", "model": "llama-3.3-70b-versatile"}
```

### Error semantics

| Condition | Response |
| --- | --- |
| Unknown conversation id (chat) | SSE `event: error` with "Conversation not found." |
| Unknown conversation id (REST) | `404` with `detail` |
| Provider HTTP error / timeout | SSE `event: error` with a redacted message; nothing assistant-side is persisted |
| Malformed body | `422` (FastAPI/pydantic) |
| Too many requests | `429` |
| Request not via Supervisor | `403` |
| Unhandled server error | `500` with a generic `detail` (full trace only in app logs) |

### Concurrency and limits

* One uvicorn worker by default (Intel Atom friendly).
* History sent to the provider is capped by the `history_limit` option
  (system prompt + newest N messages).
* Request bodies are validated by pydantic models before any database or
  provider work happens.
* The AI tool/agent surface is intentionally absent in Phase 1: the
  backend never executes shell, serial or GPIO operations based on model
  output.
