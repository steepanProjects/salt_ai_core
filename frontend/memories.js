/* SALT Memory Manager — Phase 2 */
(function () {
  "use strict";

  const CATEGORIES = [
    "all", "identity", "preference", "fact", "routine", "project", "other",
  ];

  let memories = [];
  let activeCategory = "all";
  let editingId = null;

  /* ---------------------------------------------------------------- panel */

  function buildPanel() {
    const existing = document.getElementById("memories-panel");
    if (existing) return;

    const panel = document.createElement("div");
    panel.id = "memories-panel";
    panel.className = "memories-panel hidden";
    panel.innerHTML = `
      <div class="memories-header">
        <h2>🧠 Long-term Memory</h2>
        <button class="close-memories" id="close-memories" type="button">✕</button>
      </div>
      <div class="memories-tools">
        <input type="text" id="memory-search" placeholder="Search memories…" autocomplete="off" />
        <button class="mem-btn danger" id="clear-memories" type="button">Clear all</button>
      </div>
      <div class="memory-cats" id="memory-cats"></div>
      <div class="memories-list" id="memories-list"></div>
      <div class="memories-footer">
        <small>Memories are facts SALT learned from your conversations.
        They are stored locally in /data/salt.db and never sent
        to any external service.</small>
      </div>
    `;
    document.querySelector(".app").appendChild(panel);

    document.getElementById("close-memories").addEventListener("click", closePanel);
    document.getElementById("clear-memories").addEventListener("click", clearAll);
    document.getElementById("memory-search").addEventListener("input", function () {
      searchMemories(this.value);
    });

    renderCategoryTabs();
    document.getElementById("memories-btn").addEventListener("click", openPanel);
  }

  function openPanel() {
    document.getElementById("memories-panel").classList.remove("hidden");
    loadMemories();
  }

  function closePanel() {
    document.getElementById("memories-panel").classList.add("hidden");
    editingId = null;
  }

  /* ---------------------------------------------------------------- tabs */

  function renderCategoryTabs() {
    const container = document.getElementById("memory-cats");
    container.innerHTML = "";
    CATEGORIES.forEach(function (cat) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cat-tab" + (cat === activeCategory ? " active" : "");
      btn.textContent = cat.charAt(0).toUpperCase() + cat.slice(1);
      btn.addEventListener("click", function () {
        activeCategory = cat;
        document.querySelectorAll(".cat-tab").forEach(function (b) {
          b.classList.remove("active");
        });
        btn.classList.add("active");
        loadMemories();
      });
      container.appendChild(btn);
    });
  }

  /* ---------------------------------------------------------------- load */

  async function loadMemories() {
    const list = document.getElementById("memories-list");
    list.innerHTML = '<div class="mem-loading">Loading…</div>';
    try {
      const url = activeCategory === "all"
        ? "api/memories?limit=100"
        : "api/memories?category=" + encodeURIComponent(activeCategory) + "&limit=100";
      const resp = await fetch(url);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      memories = await resp.json();
      renderMemories(memories);
    } catch (e) {
      list.innerHTML = '<div class="mem-error">Could not load memories: ' + escHtml(e.message) + "</div>";
    }
  }

  async function searchMemories(query) {
    if (!query.trim()) { return loadMemories(); }
    const list = document.getElementById("memories-list");
    try {
      const resp = await fetch("api/memories/search?q=" + encodeURIComponent(query) + "&limit=50");
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      memories = await resp.json();
      renderMemories(memories);
    } catch (e) {
      list.innerHTML = '<div class="mem-error">Search failed: ' + escHtml(e.message) + "</div>";
    }
  }

  /* ---------------------------------------------------------------- render */

  function renderMemories(list) {
    const container = document.getElementById("memories-list");
    if (!list.length) {
      container.innerHTML = '<div class="mem-empty">No memories yet. Start chatting — SALT learns from what you tell it.</div>';
      return;
    }
    container.innerHTML = "";
    list.forEach(function (mem) {
      container.appendChild(buildMemoryCard(mem));
    });
  }

  function buildMemoryCard(mem) {
    const card = document.createElement("div");
    card.className = "mem-card";
    card.dataset.id = mem.id;

    const stars = "★".repeat(mem.importance) + "☆".repeat(5 - mem.importance);

    if (editingId === mem.id) {
      card.innerHTML = `
        <div class="mem-edit-row">
          <textarea class="mem-edit-text">${escHtml(mem.content)}</textarea>
        </div>
        <div class="mem-edit-controls">
          <select class="mem-cat-select">
            ${["identity","preference","fact","routine","project","other"].map(function (c) {
              return '<option value="' + c + '"' + (c === mem.category ? " selected" : "") + ">" + c + "</option>";
            }).join("")}
          </select>
          <select class="mem-imp-select">
            ${[1,2,3,4,5].map(function (n) {
              return '<option value="' + n + '"' + (n === mem.importance ? " selected" : "") + ">" + n + " " + "★".repeat(n) + "</option>";
            }).join("")}
          </select>
          <button class="mem-btn save" type="button">Save</button>
          <button class="mem-btn cancel" type="button">Cancel</button>
        </div>
      `;
      card.querySelector(".mem-btn.save").addEventListener("click", function () {
        saveEdit(mem.id, card);
      });
      card.querySelector(".mem-btn.cancel").addEventListener("click", function () {
        editingId = null;
        renderMemories(memories);
      });
    } else {
      card.innerHTML = `
        <div class="mem-content">${escHtml(mem.content)}</div>
        <div class="mem-meta">
          <span class="mem-cat ${mem.category}">${mem.category}</span>
          <span class="mem-stars" title="Importance ${mem.importance}/5">${stars}</span>
          <span class="mem-date">${timeLabel(mem.updated_at)}</span>
          <div class="mem-actions">
            <button class="mem-btn edit" type="button">Edit</button>
            <button class="mem-btn danger delete" type="button">Delete</button>
          </div>
        </div>
      `;
      card.querySelector(".mem-btn.edit").addEventListener("click", function () {
        editingId = mem.id;
        renderMemories(memories);
      });
      card.querySelector(".mem-btn.delete").addEventListener("click", function () {
        deleteMemory(mem.id);
      });
    }
    return card;
  }

  /* ---------------------------------------------------------------- actions */

  async function saveEdit(id, card) {
    const content = card.querySelector(".mem-edit-text").value.trim();
    const category = card.querySelector(".mem-cat-select").value;
    const importance = parseInt(card.querySelector(".mem-imp-select").value, 10);
    if (!content) return;
    try {
      const resp = await fetch("api/memories/" + encodeURIComponent(id), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, category, importance }),
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      editingId = null;
      await loadMemories();
    } catch (e) {
      alert("Could not save: " + e.message);
    }
  }

  async function deleteMemory(id) {
    if (!window.confirm("Delete this memory?")) return;
    try {
      await fetch("api/memories/" + encodeURIComponent(id), { method: "DELETE" });
      await loadMemories();
    } catch (e) {
      alert("Could not delete: " + e.message);
    }
  }

  async function clearAll() {
    if (!window.confirm("Delete ALL memories? This cannot be undone.")) return;
    try {
      const resp = await fetch("api/memories", { method: "DELETE" });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      await loadMemories();
    } catch (e) {
      alert("Could not clear: " + e.message);
    }
  }

  /* ---------------------------------------------------------------- helpers */

  function escHtml(text) {
    const d = document.createElement("div");
    d.textContent = text;
    return d.innerHTML;
  }

  function timeLabel(iso) {
    try {
      return new Date(iso).toLocaleDateString([], {
        month: "short", day: "numeric",
      });
    } catch (e) { return ""; }
  }

  /* ---------------------------------------------------------------- init */

  document.addEventListener("DOMContentLoaded", buildPanel);
})();
