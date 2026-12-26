/* SALT Chat frontend.
 *
 * All URLs are relative (Ingress serves the app under a per-installation
 * path). Streaming uses fetch + a readable body, so the chat endpoint can
 * be a POST with Server-Sent Events.
 */
(function () {
  "use strict";

  const state = {
    conversations: [],
    activeId: null,
    streaming: false,
    lastUserMessage: null,
    markdownReady: false,
  };

  const el = {
    sidebar: document.getElementById("sidebar"),
    history: document.getElementById("history"),
    newChat: document.getElementById("new-chat"),
    menuToggle: document.getElementById("menu-toggle"),
    messages: document.getElementById("messages"),
    empty: document.getElementById("empty-state"),
    title: document.getElementById("chat-title"),
    pill: document.getElementById("header-pill"),
    input: document.getElementById("composer-input"),
    send: document.getElementById("send"),
    statusDot: document.getElementById("status-dot"),
    statusText: document.getElementById("status-text"),
  };

  /* ------------------------------------------------------------- utilities */

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  function renderMarkdown(text) {
    if (state.markdownReady) {
      const raw = window.marked.parse(text);
      return window.DOMPurify.sanitize(raw, {
        USE_PROFILES: { html: true },
        FORBID_TAGS: ["style", "iframe", "form", "input", "script"],
        FORBID_ATTR: ["onerror", "onclick", "onload", "srcset"],
      });
    }
    // Offline fallback: escaped plain text with preserved line breaks.
    return "<p>" + escapeHtml(text).replace(/\n/g, "<br>") + "</p>";
  }

  if (window.marked && window.DOMPurify) {
    window.marked.setOptions({ breaks: true, gfm: true });
    state.markdownReady = true;
  }

  function nearBottom() {
    const box = el.messages;
    return box.scrollHeight - box.scrollTop - box.clientHeight < 90;
  }

  function autoScroll(force) {
    if (force || nearBottom()) {
      el.messages.scrollTop = el.messages.scrollHeight;
    }
  }

  function timeLabel(iso) {
    try {
      return new Date(iso).toLocaleTimeString([], {
        hour: "2-digit", minute: "2-digit",
      });
    } catch (e) { return ""; }
  }

  async function api(path, options) {
    const response = await fetch(path, options);
    if (!response.ok) {
      let detail = "Request failed (" + response.status + ")";
      try {
        const body = await response.json();
        if (body && body.detail) detail = String(body.detail);
      } catch (e) { /* non-JSON error body */ }
      throw new Error(detail);
    }
    return response;
  }

  /* --------------------------------------------------------------- rendering */

  function clearEmptyState() {
    if (el.empty && el.empty.parentNode) {
      el.empty.parentNode.removeChild(el.empty);
    }
  }

  function addRow(role) {
    const row = document.createElement("div");
    row.className = "row " + role;

    if (role === "assistant") {
      const avatar = document.createElement("div");
      avatar.className = "avatar";
      avatar.textContent = "S";
      row.appendChild(avatar);
    }

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    row.appendChild(bubble);
    el.messages.appendChild(row);
    return { row: row, bubble: bubble };
  }

  function appendMessage(msg) {
    clearEmptyState();
    const parts = addRow(msg.role);
    parts.bubble.innerHTML = msg.role === "assistant"
      ? renderMarkdown(msg.content)
      : "<p>" + escapeHtml(msg.content) + "</p>";
    if (msg.role === "assistant") {
      const meta = document.createElement("div");
      meta.className = "meta-line";
      meta.textContent =
        (msg.model ? msg.model + " · " : "") + timeLabel(msg.created_at);
      parts.bubble.appendChild(meta);
    }
    autoScroll(true);
  }

  function showError(message, retryable) {
    clearEmptyState();
    const box = document.createElement("div");
    box.className = "error-box";
    const text = document.createElement("span");
    text.textContent = message;
    box.appendChild(text);
    if (retryable && state.lastUserMessage) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = "Retry";
      retry.addEventListener("click", function () {
        box.remove();
        sendMessage(state.lastUserMessage);
      });
      box.appendChild(retry);
    }
    el.messages.appendChild(box);
    autoScroll(true);
  }

  function renderHistory() {
    el.history.textContent = "";
    state.conversations.forEach(function (conversation) {
      const item = document.createElement("div");
      item.className = "history-item" +
        (conversation.id === state.activeId ? " active" : "");

      const title = document.createElement("span");
      title.className = "title";
      title.textContent = conversation.title || "New conversation";
      item.appendChild(title);

      const del = document.createElement("button");
      del.className = "delete";
      del.type = "button";
      del.title = "Delete conversation";
      del.textContent = "✕";
      del.addEventListener("click", function (event) {
        event.stopPropagation();
        deleteConversation(conversation.id);
      });
      item.appendChild(del);

      item.addEventListener("click", function () {
        openConversation(conversation.id);
      });
      el.history.appendChild(item);
    });
  }

  function setStreaming(streaming) {
    state.streaming = streaming;
    el.send.disabled = streaming;
    el.input.disabled = streaming;
    if (!streaming) {
      el.input.focus();
      autoGrow();
    }
  }

  /* ------------------------------------------------------------- data flow */

  async function refreshHealth() {
    try {
      const response = await api("api/health");
      const data = await response.json();
      el.statusDot.className = "status-dot " +
        (data.provider_ready ? "ok" : "err");
      el.statusText.textContent = data.memory === "postgres"
        ? "SALT online · remembering facts"
        : "SALT online · session memory";
      el.pill.textContent = data.provider + " · " +
        (data.provider_ready ? "ready" : "API key missing") +
        (typeof data.memory_count === "number"
          ? " · " + data.memory_count + " memories"
          : "");
    } catch (e) {
      el.statusDot.className = "status-dot err";
      el.statusText.textContent = "Backend unreachable";
      el.pill.textContent = "";
    }
  }

  async function loadConversations() {
    try {
      const response = await api("api/conversations");
      state.conversations = await response.json();
      renderHistory();
    } catch (e) {
      showError("Could not load conversations: " + e.message, false);
    }
  }

  async function newConversation() {
    try {
      const response = await api("api/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const conversation = await response.json();
      state.conversations.unshift(conversation);
      state.activeId = conversation.id;
      el.title.textContent = conversation.title;
      renderHistory();
      el.messages.textContent = "";
      el.input.focus();
    } catch (e) {
      showError("Could not start a conversation: " + e.message, false);
    }
  }

  async function openConversation(id) {
    if (state.streaming) return;
    try {
      const response = await api("api/conversations/" + id);
      const conversation = await response.json();
      state.activeId = conversation.id;
      el.title.textContent = conversation.title;
      el.messages.textContent = "";
      if (!conversation.messages.length) {
        el.messages.appendChild(buildEmptyState());
      }
      conversation.messages.forEach(appendMessage);
      renderHistory();
      document.querySelector(".app").classList.remove("sidebar-open");
    } catch (e) {
      showError("Could not open conversation: " + e.message, false);
    }
  }

  async function deleteConversation(id) {
    if (!window.confirm("Delete this conversation and its messages?")) return;
    try {
      await api("api/conversations/" + id, { method: "DELETE" });
      state.conversations = state.conversations.filter(function (c) {
        return c.id !== id;
      });
      if (state.activeId === id) {
        state.activeId = null;
        el.title.textContent = "SALT Chat";
        el.messages.textContent = "";
        el.messages.appendChild(buildEmptyState());
      }
      renderHistory();
    } catch (e) {
      showError("Could not delete conversation: " + e.message, false);
    }
  }

  function buildEmptyState() {
    const node = document.createElement("div");
    node.className = "empty-state";
    node.innerHTML =
      '<div class="empty-mark">S</div>' +
      "<h2>வணக்கம் · Hello</h2>" +
      "<p>Ask SALT anything — in English, தமிழ், or Thanglish.</p>";
    return node;
  }

  function parseSseBlock(block) {
    let event = "message";
    const dataLines = [];
    block.split("\n").forEach(function (line) {
      if (line.indexOf("event:") === 0) {
        event = line.slice(6).trim();
      } else if (line.indexOf("data:") === 0) {
        dataLines.push(line.slice(5).trim());
      }
    });
    if (!dataLines.length) return null;
    try {
      return { event: event, data: JSON.parse(dataLines.join("\n")) };
    } catch (e) {
      return null;
    }
  }

  async function sendMessage(text) {
    if (state.streaming || !text.trim()) return;

    if (!state.activeId) {
      try {
        const response = await api("api/conversations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        const conversation = await response.json();
        state.conversations.unshift(conversation);
        state.activeId = conversation.id;
      } catch (e) {
        showError("Could not start a conversation: " + e.message, false);
        return;
      }
    }

    state.lastUserMessage = text;
    appendMessage({ role: "user", content: text });
    el.input.value = "";
    autoGrow();

    const typing = addRow("assistant");
    const dots = document.createElement("div");
    dots.className = "typing";
    dots.innerHTML = "<i></i><i></i><i></i>";
    typing.bubble.appendChild(dots);
    autoScroll(true);

    setStreaming(true);
    let rendered = "";
    let streamError = null;

    try {
      const response = await fetch("api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: state.activeId,
          message: text,
        }),
      });

      if (!response.ok || !response.body) {
        let detail = "Chat request failed (" + response.status + ")";
        try {
          const body = await response.json();
          if (body && body.detail) detail = String(body.detail);
        } catch (e) { /* ignore */ }
        throw new Error(detail);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      for (;;) {
        const chunk = await reader.read();
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });

        let boundary;
        while ((boundary = buffer.indexOf("\n\n")) !== -1) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const frame = parseSseBlock(block);
          if (!frame) continue;

          if (frame.event === "meta") {
            if (frame.data.title && frame.data.title !== el.title.textContent) {
              el.title.textContent = frame.data.title;
            }
            if (typing.bubble.contains(dots)) dots.remove();
            continue;
          }

          if (frame.event === "delta") {
            if (typing.bubble.contains(dots)) dots.remove();
            rendered += frame.data.text || "";
            typing.bubble.innerHTML =
              renderMarkdown(rendered) +
              '<span class="stream-cursor"></span>';
            autoScroll(false);
            continue;
          }

          if (frame.event === "done") {
            if (frame.data.title) el.title.textContent = frame.data.title;
            break;
          }

          if (frame.event === "error") {
            streamError = frame.data.message || "SALT could not reply.";
            break;
          }
        }
      }

      if (streamError) throw new Error(streamError);

      typing.bubble.innerHTML = renderMarkdown(rendered);
      const meta = document.createElement("div");
      meta.className = "meta-line";
      meta.textContent = "streamed · " + new Date().toLocaleTimeString(
        [], { hour: "2-digit", minute: "2-digit" });
      typing.bubble.appendChild(meta);
      autoScroll(true);
      loadConversations();
    } catch (e) {
      typing.row.remove();
      showError("SALT error: " + e.message, true);
    } finally {
      setStreaming(false);
      refreshHealth();
    }
  }

  /* ---------------------------------------------------------------- input */

  function autoGrow() {
    el.input.style.height = "auto";
    el.input.style.height = Math.min(el.input.scrollHeight, 180) + "px";
  }

  el.input.addEventListener("input", autoGrow);

  el.input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage(el.input.value);
    }
  });

  el.send.addEventListener("click", function () {
    sendMessage(el.input.value);
  });

  el.newChat.addEventListener("click", newConversation);

  el.menuToggle.addEventListener("click", function () {
    document.querySelector(".app").classList.toggle("sidebar-open");
  });

  /* ------------------------------------------------------------ bootstrap */

  refreshHealth();
  window.setInterval(refreshHealth, 60000);
  loadConversations().then(function () {
    if (state.conversations.length) {
      openConversation(state.conversations[0].id);
    }
  });
})();
