# SALT AI Core — Phase 1

SALT is a personal AI assistant for this Home Assistant installation.
Phase 1 delivers the core app: a FastAPI backend with a provider-neutral
AI layer (Groq first), ChatGPT-style long-term fact memory in Neon
PostgreSQL, Alexa-style bounded context management, and a polished dark
SALT chat interface served inside Home Assistant through Ingress.

Raw chat conversations are deliberately **not** stored anywhere: the
durable database holds only the small set of facts SALT was told to
remember.

The app lives beside the existing `salt_serial_bridge` local app and
does not touch it (see "Existing infrastructure" below).

## Architecture

```
Home Assistant UI (browser)
        │  logged-in session
        ▼
Home Assistant ──► Supervisor ingress proxy ──► SALT AI Core :8099
                                                  (only 172.30.32.2 accepted)
                                                  │
                     ┌────────────────────────────┼───────────────┐
                     ▼                            ▼               ▼
              frontend/ (static,            app/services/    app/providers/
              relative URLs only)           chat.py           base.py ─ groq.py
                                           + memory.py        (OpenAI-compat
                                                  │            streaming)
                                                  ▼
                                     app/database/repository.py
                                       ├─ SessionStore (RAM only: talks, titles)
                                       └─ MemoryStore ─► Neon "memories" table
                                                        or in-RAM fallback
```

Phase 1 boundaries:

* No device control. The Arduino relay path stays exactly as it is:
  Home Assistant ⇄ MQTT (Mosquitto) ⇄ `salt_serial_bridge` ⇄ serial.
  SALT AI Core has **no** `uart`, `devices`, `gpio`, `usb` or
  privileged access, and no AI output ever reaches serial or shell.
* No local LLM. Inference happens at the Groq API with a server-side key.
* Phase 2 building blocks (LangGraph orchestration, LLM memory
  extraction, Home Assistant tools, ESP32 voice satellite, STT/TTS,
  multi-user profiles) are deliberately not implemented; the seams are
  described in "Extending to Phase 2".

## Storage model: volatile sessions, durable memories

Two lifetimes, on purpose:

* **Sessions** (conversations, messages, titles) live in process memory
  only. Closing/restarting the app clears the sidebar; nothing about your
  chats is written to disk, the database, or any network store. The
  model's context window is managed by replaying only the newest
  `history_limit` turns of the running session (Alexa-style), so prompt
  size stays flat no matter how long you talk.
* **Memories** are the important information alone, ChatGPT-style. When
  your message contains a remember-worthy statement — "remember that…",
  "my name is…", "நினைவில் வை…", Thanglish equivalents, preferences —
  that single sentence is extracted and stored durably (deduplicated by
  normalized text, so retelling a fact updates one row). Plain chatter
  is never stored. Each new message recalls the most relevant memories by
  keyword overlap and recency (capped at `memory_limit` facts) and
  injects them into the system prompt silently.

Storage footprint: one small row per remembered fact (a few hundred
bytes), not one row per chat turn. A hundred memories is tens of
kilobytes in Neon — effectively unmeasurable against the free tier.

Phase 2 upgrades land in `app/services/memory.py` without changing the
API or stores: swap heuristic extraction for an LLM extraction pass
(writing through the same `add` path with source `llm`), and swap
keyword recall for semantic recall using pgvector in the same Neon
database.

### Project layout

```
salt_ai_core/
├── config.yaml              # Supervisor app manifest (ingress, options)
├── Dockerfile               # HA base image + Python venv (same pattern as bridge)
├── requirements.txt         # fastapi, uvicorn, httpx, pg8000 (+pydantic)
├── translations/en.yaml     # readable names for the options form
├── migrations/
│   ├── 0001_init.sql         # Neon schema: memories table (idempotent)
│   └── 0002_drop_raw_chats.sql  # removes legacy Phase-1.0 chat tables
├── docs/
│   ├── API.md               # full endpoint reference
│   └── options.example.json  # option placeholders
├── app/
│   ├── main.py              # FastAPI app, routes, middleware, lifespan
│   ├── config.py             # options.json + SALT_* env merging
│   ├── security.py          # trusted-source check, rate limit, redaction
│   ├── providers/
│   │   ├── base.py           # AIProvider interface, ChatMessage, ProviderError
│   │   ├── openai_compat.py  # shared streaming client (payload/auth/SSE parse)
│   │   ├── groq.py           # Groq endpoint
│   │   └── __init__.py       # registry; future openai.py/gemini.py plug in here
│   ├── database/
│   │   ├── connection.py     # connection-string parsing, pg8000 pool with
│   │   │                     # stale-connection revival for Neon autosuspend
│   │   └── repository.py     # SessionStore (RAM) + MemoryStore (Neon or RAM)
│   └── services/
│       ├── chat.py           # session + memory + provider orchestration
│       ├── memory.py         # extraction, dedupe, recall, prompt injection
│       └── language.py       # Tamil/Thanglish detection, lossless passthrough
├── frontend/
│   ├── index.html, style.css, app.js
└── tests/                    # pytest suite (no network required)
```

## Prerequisites

1. A Groq API key from <https://console.groq.com> (server-side only).
2. A Neon project (<https://neon.com>) so remembered facts survive
   restarts. Without it the app still runs fully — chats behave the same
   inside a session, and remembered facts last only as long as the app
   process.

## Groq models (active catalog)

The Configuration tab offers the chat-capable model ids that were active
on GroqCloud when this app version was written (December 2026). The
authoritative, always-current list is <https://console.groq.com/docs/models>,
and the live machine-readable one is
`GET https://api.groq.com/openai/v1/models` with the app's key.

| Model id | Groq tier | Throughput | Price / 1M tokens (input/output) | Notes |
| --- | --- | --- | --- | --- |
| `llama-3.3-70b-versatile` | Production | 280 t/s | Enterprise/dev-plan limits | default; best overall quality, 131k context |
| `llama-3.1-8b-instant` | Production | 560 t/s | Enterprise/dev-plan limits | fastest replies, lighter reasoning |
| `openai/gpt-oss-120b` | Production | 500 t/s | $0.33 / $0.71 | strong all-rounder with built-in reasoning |
| `openai/gpt-oss-20b` | Production | 1000 t/s | $0.17 / $0.36 | cheapest per token, highest throughput |
| `qwen/qwen3.8-27b` | Preview | 450 t/s | $0.80 / $4.00 | strong reasoning; preview ids can be retired with short notice |

Groq also hosts non-chat ids that are deliberately absent from the
dropdown: `whisper-large-v3` and `whisper-large-v3-turbo` (speech to
text — the Phase 2 voice seam), Orpheus text-to-speech models, and the
Prompt Guard / GPT OSS Safeguard classifiers. The model id stays fully
configurable: pick from the dropdown in Home Assistant, or set any id
Groq serves via the option value or the `SALT_GROQ_MODEL` environment
variable; an id outside the known-active list logs a startup warning but
is still passed through to the API, so newly launched models work before
this app is updated.

## Memory database setup (Neon PostgreSQL)

1. Create a project at <https://console.neon.com>; use the default branch
   and database (`neondb`) or a dedicated one — the URI's database name
   is what matters.
2. Open the project's **SQL Editor** and run
   `migrations/0001_init.sql`. It creates a single `memories` table
   (UUID key, unique normalized-text key for dedupe, timestamps) plus an
   index — nothing else. No roles, no grants.
3. If this Neon database previously carried the old Phase-1.0 schema
   (`conversations`/`messages`), also run
   `migrations/0002_drop_raw_chats.sql` to delete those legacy
   tables — after exporting them if you ever want the raw history back.
4. Copy a connection string from **Project Dashboard → Connection
   string**: the *pooled* URI (host containing `-pooler`) is recommended;
   keep `?sslmode=require`.
5. Use that string as the app's `database_url` option (below). It lives
   only in Home Assistant's private options store
   (`/data/options.json`) and never reaches the browser or logs.

Neon has no anon/service-role keys to leak — the Postgres connection
string *is* the credential. Do not create additional roles with grants
on `memories`.

### Autosuspend behaviour

Neon suspends the compute endpoint when idle and drops idle
server-side connections. The app's pool handles this: every reused
connection is validated (rolled back) first, and a dropped connection is
closed and transparently replaced on the next request. The first query
after a long idle pause may pay a cold-start delay rather than an error.

## Installation

1. This folder is already on the machine: `\\HASSIO\local_apps\salt_ai_core`
   (the Samba `local_apps` share). Nothing to copy.
2. In Home Assistant, open **Settings → Apps**, reload the app store, and
   find *SALT AI Core* under **Local apps**.
3. Install it. The Supervisor builds the image on the device from the
   `Dockerfile` (same Alpine base image family as the existing
   `salt_serial_bridge`; the build needs internet access for `pip`
   once).
4. Before starting, open the app's **Configuration** tab and fill in:
   * *Groq API key* — from console.groq.com.
   * *Groq model* — pick from the dropdown; the active catalog and its
     trade-offs are in the "Groq models" section above. The default is
     `llama-3.3-70b-versatile`.
   * *Neon database URL* — pooled URI from the steps above; leave empty
     to keep memories process-local too.
   * *Memory extraction* — `heuristic` (default) or `off`.
   * *Memories injected per message* — how many recalled facts ride
     along with each request (default 8).
   Optional: system instructions, timeout, history depth, message-size
   and rate-limit values. A filled-in example lives in
   `docs/options.example.json`.
5. Start the app. Watch the **Log** tab: startup prints a redacted
   settings summary and whether the memory database answered `ping()`.

### Where the secrets live

`/data/options.json` inside the app container, populated by the
Supervisor from the Configuration tab (users can also reference
`!secret` entries). The app reads them at startup and keeps them in
process memory only. The frontend receives provider/model *names* and
memory *counts*, never keys. Logs print `groq_api_key_set: true/false`
instead of any key material.

## Accessing SALT Chat

* The app page shows **Open web UI** → opens SALT Chat through Ingress.
* Enable **Show in sidebar** to get the *SALT Chat* entry (icon
  `mdi:robot-outline`). Login is your Home Assistant login; the app
  performs no authentication of its own and rejects any client that is
  not the Supervisor proxy.

## Running the tests

On any machine with Python 3.10+ (no Home Assistant, Neon or network
required; provider calls are mocked, memory tests use the in-RAM store):

```powershell
py -m venv "$env:TEMP\salt_tests"
& "$env:TEMP\salt_tests\Scripts\python.exe" -m pip install fastapi uvicorn httpx "pytest==8.3.5"
& "$env:TEMP\salt_tests\Scripts\python.exe" -m pytest tests -q
```

Run pytest from a local directory (copy the app folder off the UNC
share first) — running it with the share as the working directory makes
pytest scan the local drive root and fail.

To also exercise the live Neon memory round-trip (including an
autosuspend revival cycle), set `SALT_TEST_DB_URL` to your pooled
connection string; without it that single test skips (reported as
skipped, not passed).

## Existing infrastructure

* `salt_serial_bridge`, its `config.yaml`, `Dockerfile`, `bridge.py` and
  MQTT topics are untouched by this app.
* The relay control path remains Home Assistant ⇄ MQTT ⇄ serial bridge ⇄
  Arduino. SALT AI Core declares no hardware access at all, so the two
  apps cannot interfere.

## Limitations (Phase 1)

* Markdown rendering loads `marked` + `DOMPurify` from a CDN; browsers
  without internet fall back to escaped plain text. Vendoring the libs
  into the image is a straightforward later change.
* Session history never survives restarts by design — that is the
  privacy/storage posture requested. With no Neon URL, remembered facts
  are process-local too.
* Memory extraction is heuristic (remember-markers, identity and
  preference statements across English, Tamil script and Thanglish). It
  misses facts phrased without a marker and cannot consolidate
  paraphrases; LLM extraction is the Phase 2 upgrade seam.
* Memory recall is keyword-plus-recency ranking, not semantic search;
  pgvector in the same Neon database is the Phase 2 upgrade seam.
* Neon autosuspend adds a cold-start delay to the first query after a
  long idle period; the pool recovers automatically but the reply is not
  instant.
* A failed provider turn keeps the user message in the session but no
  assistant reply; the UI offers Retry.
* Titles are derived from the first user message, not generated by the
  model (cheap, offline, language-preserving).
* The model dropdown mirrors the Groq catalog at release time; newly
  added ids still work (the id is passed through with a startup warning),
  but appearing in the dropdown requires a manifest update.
* Options apply after an app restart (Supervisor semantics).

## Extending to Phase 2 (seams, not features)

* **Providers**: implement `AIProvider` (or reuse
  `OpenAICompatibleProvider`) for OpenAI/Gemini, register in
  `app/providers/__init__.py`, add the name to the `provider` schema
  list in `config.yaml`.
* **Orchestration**: `services/chat.py` is the single place where
  sessions, memories and the provider converge; a LangGraph agent
  replaces the direct `provider.stream_chat(...)` call with its own
  streaming runner behind the same SSE contract.
* **Memory (extraction)**: replace `services/memory.extract_facts`
  with an LLM extraction pass (or a LangGraph memory node) writing
  through `MemoryStore.add(..., source="llm")`; dedupe and recall stay
  unchanged. Semantic recall upgrades `MemoryStore.search` with a
  pgvector column and ANN index in the same Neon database; multi-user
  isolation adds a user column plus a scoped store.
* **Tools / device control**: must be introduced as explicit, allow-listed
  backend tools (e.g. Home Assistant WebSocket API with scoped tokens),
  never by granting the app container serial/shell/GPIO access.
* **Voice**: a future ESPHome satellite would speak to a Phase 2 STT/TTS
  endpoint; nothing in this app's network or ingress surface conflicts.
* **Language**: `services/language.py` is the single hook for detection
  and normalization; `preserve()` is currently lossless on purpose.
#   s a l t _ a i _ c o r e  
 