"""API integration tests — Phase 2."""

from __future__ import annotations

import json
import uuid

from fastapi.testclient import TestClient

from app.main import app


def parse_sse(text: str) -> list[tuple[str, dict]]:
    frames = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        event, data = "message", None
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                try:
                    data = json.loads(line[5:].strip())
                except Exception:
                    pass
        frames.append((event, data))
    return frames


def client():
    return TestClient(app)


# -------------------------------------------------------------- health

def test_health_reports_sqlite():
    with client() as c:
        body = c.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["db_backend"] == "sqlite"
    assert body["version"] == "2.0.0"
    assert "mock" in body["providers_available"]


# ---------------------------------------------------------- conversations

def test_conversation_crud_persistent():
    with client() as c:
        created = c.post("/api/conversations", json={}).json()
        cid = created["id"]
        assert created["title"] == "New conversation"

        listed = c.get("/api/conversations").json()
        assert any(x["id"] == cid for x in listed)

        renamed = c.patch(
            f"/api/conversations/{cid}", json={"title": "Renamed"}
        ).json()
        assert renamed["title"] == "Renamed"

        c.delete(f"/api/conversations/{cid}")
        assert c.get(f"/api/conversations/{cid}").status_code == 404


def test_missing_conversation_is_404():
    with client() as c:
        resp = c.get(f"/api/conversations/{uuid.uuid4()}")
        assert resp.status_code == 404


# -------------------------------------------------------------- chat

def test_chat_stream_meta_delta_done():
    with client() as c:
        cid = c.post("/api/conversations", json={}).json()["id"]
        resp = c.post(
            "/api/chat",
            json={"conversation_id": cid, "message": "வணக்கம் SALT!"},
        )
        assert resp.headers["content-type"].startswith("text/event-stream")
        frames = parse_sse(resp.text)
        events = [e for e, _ in frames]

        assert "meta" in events
        assert "delta" in events
        assert "done" in events

        deltas = [d["text"] for e, d in frames if e == "delta"]
        assert "".join(deltas) == "வணக்கம் — hello from SALT"

        # messages persisted in SQLite
        msgs = c.get(f"/api/conversations/{cid}/messages").json()
        assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_chat_title_derived_from_first_message():
    with client() as c:
        cid = c.post("/api/conversations", json={}).json()["id"]
        c.post("/api/chat",
               json={"conversation_id": cid, "message": "வணக்கம் SALT"})
        conv = c.get(f"/api/conversations/{cid}").json()
        assert conv["title"] != "New conversation"


def test_chat_provider_failure_sends_error_event():
    with client() as c:
        cid = c.post("/api/conversations", json={}).json()["id"]
        resp = c.post(
            "/api/chat",
            json={"conversation_id": cid,
                  "message": "trigger __provider_fail__"},
        )
        frames = parse_sse(resp.text)
        events = [e for e, _ in frames]
        assert "error" in events
        # Only user message persisted, no assistant row.
        msgs = c.get(f"/api/conversations/{cid}/messages").json()
        assert [m["role"] for m in msgs] == ["user"]


def test_chat_missing_conversation_returns_error():
    with client() as c:
        resp = c.post(
            "/api/chat",
            json={"conversation_id": str(uuid.uuid4()), "message": "hi"},
        )
        frames = parse_sse(resp.text)
        assert frames[0][0] == "error"


def test_chat_validation():
    with client() as c:
        cid = c.post("/api/conversations", json={}).json()["id"]
        assert c.post("/api/chat",
                      json={"conversation_id": cid, "message": ""}).status_code == 422
        assert c.post("/api/chat",
                      json={"conversation_id": cid, "message": "   "}).status_code == 400
        assert c.post("/api/chat",
                      json={"conversation_id": cid,
                            "message": "x" * 1000}).status_code == 413


# -------------------------------------------------------------- memories

def test_memory_crud():
    with client() as c:
        # Add via chat
        cid = c.post("/api/conversations", json={}).json()["id"]
        c.post("/api/chat",
               json={"conversation_id": cid,
                     "message": "Remember that my gate code is 4321."})
        mems = c.get("/api/memories").json()
        assert any("gate code" in m["content"].lower() for m in mems)

        mem_id = mems[0]["id"]

        # Edit
        updated = c.patch(
            f"/api/memories/{mem_id}",
            json={"importance": 5, "category": "fact"},
        ).json()
        assert updated["importance"] == 5

        # Delete
        c.delete(f"/api/memories/{mem_id}")
        c.get("/api/memories")
        # Clear all
        c.delete("/api/memories")
        assert c.get("/api/memories").json() == []


def test_memory_search_api():
    with client() as c:
        cid = c.post("/api/conversations", json={}).json()["id"]
        c.post("/api/chat",
               json={"conversation_id": cid,
                     "message": "Remember my pump timer is 40 minutes."})
        results = c.get("/api/memories/search?q=pump+timer").json()
        assert any("pump" in m["content"].lower() for m in results)


# -------------------------------------------------------------- tools

def test_tools_list_has_builtins():
    with client() as c:
        tools = c.get("/api/tools").json()
    names = [t["name"] for t in tools]
    assert "get_current_time" in names
    assert "get_salt_version" in names


def test_tool_execute_time():
    with client() as c:
        result = c.post("/api/tools/get_current_time", json={}).json()
    assert result["success"] is True
    assert "utc" in result["output"]


def test_tool_unknown_returns_error():
    with client() as c:
        result = c.post("/api/tools/nonexistent_tool", json={}).json()
    assert result["success"] is False


# --------------------------------------------------------- static

def test_frontend_assets():
    with client() as c:
        html = c.get("/").text
        assert 'href="style.css"' in html
        assert 'src="app.js"' in html
        assert c.get("/style.css").status_code == 200
        assert c.get("/app.js").status_code == 200
        assert c.get("/memories.js").status_code == 200
