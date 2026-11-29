/* Raspberry Notes — Frontend Application (Vanilla JS, Zero Build) */
(function () {
  "use strict";

  const DEFAULT_CATEGORIES = [
    { name: "All", icon: "✨" },
    { name: "Personal", icon: "🌸" },
    { name: "To-Do", icon: "💖" },
    { name: "Ideas", icon: "💡" },
    { name: "Diary", icon: "📖" },
    { name: "Shopping", icon: "🍓" }
  ];

  const state = {
    notes: [],
    activeCategory: "All",
    searchQuery: "",
    theme: "strawberry",
    editing: null, // draft object when editor modal is open
    editingPin: null, // verified PIN for currently open locked note
    pendingUnlockNoteId: null
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  // API client
  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // Toast helper
  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  // Escape HTML safely
  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Render mascots
  function initMascots() {
    $("brandMascot").innerHTML = window.KAWAII_STICKERS.raspberry.svg;
    $("emptyMascot").innerHTML = window.KAWAII_STICKERS.bunny.svg;
  }

  // Theme management
  function applyTheme(themeName) {
    state.theme = themeName || "strawberry";
    document.documentElement.setAttribute("data-theme", state.theme);
    document.querySelectorAll(".theme-option").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.themeChoice === state.theme);
    });
  }

  async function saveTheme(themeName) {
    applyTheme(themeName);
    $("themeMenu").classList.add("hidden");
    $("themeToggleBtn").setAttribute("aria-expanded", "false");
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ theme: themeName })
      });
      showToast("Theme updated ✨");
    } catch {
      showToast("Couldn't save theme");
    }
  }

  // Load notes & settings
  async function loadInitial() {
    try {
      const [settingsRes, notesRes] = await Promise.all([
        api("/api/settings"),
        api("/api/notes")
      ]);
      applyTheme(settingsRes.settings?.theme || "strawberry");
      state.notes = notesRes.notes || [];
      renderCategories();
      renderBoard();
    } catch (err) {
      showToast("Could not connect to Raspberry Notes backend");
      console.error(err);
    }
  }

  async function fetchNotes() {
    const params = new URLSearchParams();
    if (state.activeCategory && state.activeCategory !== "All") {
      params.set("category", state.activeCategory);
    }
    if (state.searchQuery.trim()) {
      params.set("q", state.searchQuery.trim());
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    const res = await api(`/api/notes${qs}`);
    state.notes = res.notes || [];
    renderBoard();
  }

  async function refreshAllCountsAndBoard() {
    const allRes = await api("/api/notes");
    const allNotes = allRes.notes || [];
    renderCategories(allNotes);

    if (state.activeCategory === "All" && !state.searchQuery.trim()) {
      state.notes = allNotes;
      renderBoard();
    } else {
      await fetchNotes();
    }
  }

  // Category bar
  function renderCategories(sourceNotes) {
    const list = sourceNotes || state.notes;
    const counts = { All: list.length };
    list.forEach((n) => {
      counts[n.category] = (counts[n.category] || 0) + 1;
    });

    const knownNames = new Set(DEFAULT_CATEGORIES.map((c) => c.name));
    const extras = Object.keys(counts)
      .filter((name) => !knownNames.has(name))
      .map((name) => ({ name, icon: "🏷️" }));

    const allCats = [...DEFAULT_CATEGORIES, ...extras];
    const bar = $("categoryBar");
    bar.innerHTML = allCats
      .map((c) => {
        const count = counts[c.name] || 0;
        const active = state.activeCategory === c.name ? "active" : "";
        return `<button type="button" class="cat-pill ${active}" data-cat="${esc(c.name)}">
          <span>${c.icon}</span>
          <span>${esc(c.name)}</span>
          <span class="cat-count">${count}</span>
        </button>`;
      })
      .join("");

    bar.querySelectorAll(".cat-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeCategory = btn.dataset.cat;
        bar.querySelectorAll(".cat-pill").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        fetchNotes();
      });
    });
  }

  // Render notes board
  function renderBoard() {
    const grid = $("notesGrid");
    const empty = $("emptyState");
    const status = $("boardStatus");

    const count = state.notes.length;
    if (state.searchQuery.trim()) {
      status.textContent = `Showing ${count} note${count === 1 ? "" : "s"} matching "${state.searchQuery.trim()}"`;
    } else if (state.activeCategory !== "All") {
      status.textContent = `${state.activeCategory} • ${count} cute note${count === 1 ? "" : "s"}`;
    } else {
      status.textContent = count > 0 ? `${count} cute note${count === 1 ? "" : "s"} on your Pi board` : "";
    }

    if (count === 0) {
      grid.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }

    empty.classList.add("hidden");
    grid.innerHTML = state.notes.map(buildCardHTML).join("");

    // Attach card events
    grid.querySelectorAll(".note-card").forEach((cardEl) => {
      const id = Number(cardEl.dataset.id);
      cardEl.addEventListener("click", (e) => {
        if (e.target.closest(".card-pin-btn") || e.target.closest(".check-bullet-btn")) {
          return;
        }
        openNoteById(id);
      });

      const pinBtn = cardEl.querySelector(".card-pin-btn");
      if (pinBtn) {
        pinBtn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const note = state.notes.find((n) => n.id === id);
          if (!note) return;
          try {
            await api(`/api/notes/${id}`, {
              method: "PUT",
              body: JSON.stringify({ pinned: !note.pinned })
            });
            showToast(note.pinned ? "Unpinned note" : "Pinned to top 📌");
            await refreshAllCountsAndBoard();
          } catch (err) {
            showToast(err.message);
          }
        });
      }

      // Inline checklist toggling right on the card!
      cardEl.querySelectorAll(".check-bullet-btn").forEach((btn) => {
        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const note = state.notes.find((n) => n.id === id);
          if (!note || note.locked) return;
          const itemIdx = Number(btn.dataset.idx);
          const updatedList = (note.checklist || []).map((item, idx) =>
            idx === itemIdx ? { ...item, done: !item.done } : item
          );
          note.checklist = updatedList;
          renderBoard();
          try {
            await api(`/api/notes/${id}`, {
              method: "PUT",
              body: JSON.stringify({ checklist: updatedList })
            });
          } catch (err) {
            showToast("Failed to save checklist");
            fetchNotes();
          }
        });
      });
    });
  }

  function buildCardHTML(note) {
    const paperClasses = [
      "note-card",
      "note-paper",
      `color-${note.color || "pink"}`,
      `pattern-${note.pattern || "plain"}`,
      `frame-${note.frame || "tape"}`,
      `font-${note.font || "rounded"}`
    ].join(" ");

    let bodyHTML = "";
    if (note.locked) {
      bodyHTML = `
        <div class="locked-banner">
          <div class="lock-big">🔒</div>
          <span>Shh... Secret Note</span>
          <span>Tap to enter PIN</span>
        </div>`;
    } else if (note.note_type === "checklist") {
      const bullet = window.BULLET_ICONS[note.bullet_style] || window.BULLET_ICONS.heart;
      const items = (note.checklist || []).slice(0, 7);
      const listHTML = items
        .map(
          (item, idx) => `
          <li class="card-check-item">
            <button type="button" class="check-bullet-btn" data-idx="${idx}" aria-label="Toggle item">
              ${item.done ? bullet.done : bullet.open}
            </button>
            <span class="check-text ${item.done ? "done" : ""}">${esc(item.text)}</span>
          </li>`
        )
        .join("");
      const extraCount = (note.checklist || []).length - items.length;
      bodyHTML = `<ul class="card-checklist">${listHTML || '<li class="card-check-item" style="opacity:.6">Empty checklist...</li>'}</ul>` +
        (extraCount > 0 ? `<div style="font-size:.78rem;opacity:.65;margin-top:4px;">+${extraCount} more items</div>` : "");
    } else {
      bodyHTML = `<div class="card-body">${esc(note.content || "")}</div>`;
    }

    const doodleHTML =
      !note.locked && note.doodle
        ? `<img class="card-doodle-thumb" src="${note.doodle}" alt="Doodle" loading="lazy" />`
        : "";

    const stickersHTML = (note.stickers || [])
      .slice(0, 4)
      .map((s) => {
        const def = window.KAWAII_STICKERS[s];
        return def ? `<span class="card-sticker-icon" title="${esc(def.label)}">${def.svg}</span>` : "";
      })
      .join("");

    const reminderTag = note.reminder
      ? `<span class="card-tag">⏰ ${esc(note.reminder)}</span>`
      : "";

    return `
      <article class="${paperClasses}" data-id="${note.id}" tabindex="0">
        <div class="washi-tape" aria-hidden="true"></div>
        <div class="ribbon-badge" aria-hidden="true">🎀</div>
        <div class="card-header">
          <h3 class="card-title">${esc(note.title || "Untitled Note")}</h3>
          <button type="button" class="card-pin-btn ${note.pinned ? "pinned" : ""}" title="${note.pinned ? "Unpin" : "Pin to top"}">📌</button>
        </div>
        ${bodyHTML}
        ${doodleHTML}
        <div class="card-footer">
          <div class="card-tags">
            <span class="card-tag">${esc(note.category || "Personal")}</span>
            ${reminderTag}
          </div>
          <div class="card-stickers">${stickersHTML}</div>
        </div>
      </article>`;
  }

  // =========================================================================
  // Note Editor Modal & Live Preview
  // =========================================================================
  function openNewNote(noteType = "note") {
    state.editingPin = null;
    state.editing = {
      id: null,
      title: "",
      content: "",
      note_type: noteType,
      checklist: noteType === "checklist" ? [{ id: "c1", text: "", done: false }] : [],
      category: state.activeCategory !== "All" ? state.activeCategory : (noteType === "checklist" ? "To-Do" : "Personal"),
      color: noteType === "checklist" ? "mint" : "pink",
      pattern: noteType === "checklist" ? "lines" : "dots",
      frame: "tape",
      font: "rounded",
      bullet_style: "heart",
      stickers: [noteType === "checklist" ? "star" : "raspberry"],
      doodle: null,
      pinned: false,
      reminder: "",
      locked: false,
      pendingPin: ""
    };
    openEditorModal();
  }

  function openNoteById(id) {
    const note = state.notes.find((n) => n.id === id);
    if (!note) return;
    if (note.locked) {
      openPinModal(id, note.title || "Secret Note");
      return;
    }
    state.editingPin = null;
    state.editing = {
      ...note,
      checklist: (note.checklist || []).map((i) => ({ ...i })),
      stickers: [...(note.stickers || [])],
      reminder: note.reminder || "",
      pendingPin: ""
    };
    openEditorModal();
  }

  function openEditorModal() {
    const d = state.editing;
    $("editorTitleInput").value = d.title || "";
    $("editorContentInput").value = d.content || "";
    $("editorCategorySelect").value = d.category || "Personal";
    $("editorReminderInput").value = d.reminder || "";
    $("editorPinInput").value = "";
    $("editorStatusMsg").textContent = d.id ? "Editing note ✨" : "New cute note ✨";
    $("editorDeleteBtn").classList.toggle("hidden", !d.id);

    // Reset to Paper tab
    switchStudioTab("paper");
    clearDoodleCanvas();
    syncEditorVisuals();
    renderEditorChecklist();
    renderStickerPicker();

    $("editorModal").classList.remove("hidden");
    setTimeout(() => $("editorTitleInput").focus(), 40);
  }

  function closeEditorModal() {
    $("editorModal").classList.add("hidden");
    state.editing = null;
    state.editingPin = null;
  }

  function syncEditorVisuals() {
    const d = state.editing;
    if (!d) return;

    const sheet = $("editorSheet");
    sheet.className = [
      "editor-sheet",
      "note-paper",
      `color-${d.color}`,
      `pattern-${d.pattern}`,
      `frame-${d.frame}`,
      `font-${d.font}`
    ].join(" ");

    // Mode tabs
    $("modeNoteBtn").classList.toggle("active", d.note_type === "note");
    $("modeChecklistBtn").classList.toggle("active", d.note_type === "checklist");
    $("noteContentWrap").classList.toggle("hidden", d.note_type !== "note");
    $("checklistWrap").classList.toggle("hidden", d.note_type !== "checklist");

    // Pin button
    $("editorPinBtn").classList.toggle("active", !!d.pinned);

    // Meta chips
    $("editorCategoryChip").textContent = `🏷️ ${d.category}`;
    const remChip = $("editorReminderChip");
    if (d.reminder) {
      remChip.textContent = `⏰ ${d.reminder}`;
      remChip.classList.remove("hidden");
    } else {
      remChip.classList.add("hidden");
    }
    $("editorLockedChip").classList.toggle("hidden", !d.locked);

    // Lock panel UI
    $("lockPanelDesc").textContent = d.locked
      ? "This note is locked with a PIN. Tap below to remove the lock."
      : "Protect private diary notes with a secret 4+ digit PIN.";
    $("toggleLockBtn").textContent = d.locked ? "🔓 Remove Lock" : "🔒 Lock Note";

    // Doodle preview
    const doodleWrap = $("doodlePreviewWrap");
    if (d.doodle) {
      $("doodlePreviewImg").src = d.doodle;
      doodleWrap.classList.remove("hidden");
    } else {
      doodleWrap.classList.add("hidden");
    }

    // Stickers row
    const sRow = $("editorStickersDisplay");
    sRow.innerHTML = (d.stickers || [])
      .map((s) => {
        const def = window.KAWAII_STICKERS[s];
        return def
          ? `<span class="editor-sticker-badge" data-remove-sticker="${esc(s)}" title="Click to remove ${esc(def.label)}">${def.svg}</span>`
          : "";
      })
      .join("");
    sRow.querySelectorAll("[data-remove-sticker]").forEach((el) => {
      el.addEventListener("click", () => {
        const key = el.dataset.removeSticker;
        d.stickers = d.stickers.filter((x) => x !== key);
        syncEditorVisuals();
        renderStickerPicker();
      });
    });

    // Active studio chips
    document.querySelectorAll("#colorChoices .color-dot").forEach((b) =>
      b.classList.toggle("active", b.dataset.color === d.color)
    );
    document.querySelectorAll("#patternChoices .mini-chip").forEach((b) =>
      b.classList.toggle("active", b.dataset.pattern === d.pattern)
    );
    document.querySelectorAll("#frameChoices .mini-chip").forEach((b) =>
      b.classList.toggle("active", b.dataset.frame === d.frame)
    );
    document.querySelectorAll("#fontChoices .mini-chip").forEach((b) =>
      b.classList.toggle("active", b.dataset.font === d.font)
    );
    document.querySelectorAll("#bulletChoices .mini-chip").forEach((b) =>
      b.classList.toggle("active", b.dataset.bullet === d.bullet_style)
    );
  }

  function renderEditorChecklist() {
    const d = state.editing;
    if (!d) return;
    const ul = $("checklistItems");
    const bullet = window.BULLET_ICONS[d.bullet_style] || window.BULLET_ICONS.heart;

    ul.innerHTML = (d.checklist || [])
      .map(
        (item, idx) => `
        <li class="checklist-row" data-idx="${idx}">
          <button type="button" class="check-bullet-btn" data-toggle-idx="${idx}">
            ${item.done ? bullet.done : bullet.open}
          </button>
          <input type="text" class="${item.done ? "done" : ""}" value="${esc(item.text)}" data-edit-idx="${idx}" placeholder="Task item..." />
          <button type="button" class="checklist-del-btn" data-del-idx="${idx}" title="Remove">✕</button>
        </li>`
      )
      .join("");

    ul.querySelectorAll("[data-toggle-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.toggleIdx);
        d.checklist[idx].done = !d.checklist[idx].done;
        renderEditorChecklist();
      });
    });

    ul.querySelectorAll("[data-edit-idx]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.editIdx);
        d.checklist[idx].text = inp.value;
      });
    });

    ul.querySelectorAll("[data-del-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.delIdx);
        d.checklist.splice(idx, 1);
        renderEditorChecklist();
      });
    });
  }

  function addChecklistItemFromInput() {
    const inp = $("newChecklistInput");
    const text = inp.value.trim();
    if (!text || !state.editing) return;
    state.editing.checklist.push({
      id: `c-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      text,
      done: false
    });
    inp.value = "";
    renderEditorChecklist();
    inp.focus();
  }

  function renderStickerPicker() {
    const d = state.editing;
    if (!d) return;
    const grid = $("stickerPickerGrid");
    grid.innerHTML = Object.entries(window.KAWAII_STICKERS)
      .map(([key, info]) => {
        const active = (d.stickers || []).includes(key) ? "active" : "";
        return `<button type="button" class="sticker-choice ${active}" data-sticker="${key}" title="${esc(info.label)}">
          ${info.svg}
        </button>`;
      })
      .join("");

    grid.querySelectorAll(".sticker-choice").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.sticker;
        if (d.stickers.includes(key)) {
          d.stickers = d.stickers.filter((x) => x !== key);
        } else {
          if (d.stickers.length >= 4) {
            showToast("Up to 4 stickers per note ✨");
            return;
          }
          d.stickers.push(key);
        }
        syncEditorVisuals();
        renderStickerPicker();
      });
    });
  }

  function switchStudioTab(panelName) {
    document.querySelectorAll(".studio-tab").forEach((t) =>
      t.classList.toggle("active", t.dataset.panel === panelName)
    );
    document.querySelectorAll(".studio-panel").forEach((p) =>
      p.classList.toggle("hidden", p.id !== `panel-${panelName}`)
    );
  }

  async function saveCurrentNote() {
    const d = state.editing;
    if (!d) return;

    d.title = $("editorTitleInput").value.trim();
    d.content = $("editorContentInput").value;
    d.category = $("editorCategorySelect").value || "Personal";
    d.reminder = $("editorReminderInput").value || null;

    // Clean empty checklist rows
    const cleanedChecklist = (d.checklist || []).filter((i) => i.text && i.text.trim());

    if (!d.title && !d.content.trim() && cleanedChecklist.length === 0 && !d.doodle) {
      showToast("Write something cute first!");
      return;
    }

    const payload = {
      title: d.title || (d.note_type === "checklist" ? "Cute Checklist" : "Sweet Note"),
      content: d.content,
      note_type: d.note_type,
      checklist: cleanedChecklist,
      category: d.category,
      color: d.color,
      pattern: d.pattern,
      frame: d.frame,
      font: d.font,
      bullet_style: d.bullet_style,
      stickers: d.stickers,
      doodle: d.doodle,
      pinned: d.pinned,
      reminder: d.reminder,
      locked: d.locked
    };

    if (d.pendingPin) {
      payload.pin = d.pendingPin;
      payload.new_pin = d.pendingPin;
    }
    if (state.editingPin) {
      payload.current_pin = state.editingPin;
    }

    try {
      if (d.id) {
        await api(`/api/notes/${d.id}`, {
          method: "PUT",
          body: JSON.stringify(payload)
        });
        showToast("Note saved ✨");
      } else {
        await api("/api/notes", {
          method: "POST",
          body: JSON.stringify(payload)
        });
        showToast("Cute note created! 🍓");
      }
      closeEditorModal();
      await refreshAllCountsAndBoard();
    } catch (err) {
      showToast(err.message || "Could not save note");
    }
  }

  async function deleteCurrentNote() {
    const d = state.editing;
    if (!d || !d.id) return;
    if (!confirm("Delete this cute note forever?")) return;

    const headers = {};
    if (state.editingPin) {
      headers["X-Note-Pin"] = state.editingPin;
    }
    try {
      await api(`/api/notes/${d.id}`, { method: "DELETE", headers });
      showToast("Note deleted");
      closeEditorModal();
      await refreshAllCountsAndBoard();
    } catch (err) {
      showToast(err.message || "Could not delete note");
    }
  }

  // =========================================================================
  // PIN Unlock Modal
  // =========================================================================
  function openPinModal(noteId, title) {
    state.pendingUnlockNoteId = noteId;
    $("pinModalTitle").textContent = title || "Secret Note";
    $("pinUnlockInput").value = "";
    $("pinErrorMsg").classList.add("hidden");
    $("pinModal").classList.remove("hidden");
    setTimeout(() => $("pinUnlockInput").focus(), 40);
  }

  function closePinModal() {
    $("pinModal").classList.add("hidden");
    state.pendingUnlockNoteId = null;
  }

  async function submitPinUnlock() {
    const id = state.pendingUnlockNoteId;
    const pin = $("pinUnlockInput").value.trim();
    if (!id || !pin) return;
    try {
      const res = await api(`/api/notes/${id}/unlock`, {
        method: "POST",
        body: JSON.stringify({ pin })
      });
      closePinModal();
      state.editingPin = pin;
      const note = res.note;
      state.editing = {
        ...note,
        checklist: (note.checklist || []).map((i) => ({ ...i })),
        stickers: [...(note.stickers || [])],
        reminder: note.reminder || "",
        pendingPin: ""
      };
      openEditorModal();
    } catch {
      $("pinErrorMsg").classList.remove("hidden");
      $("pinUnlockInput").select();
    }
  }

  // =========================================================================
  // Lightweight HTML5 Doodle Pad
  // =========================================================================
  let doodleInk = "#5a3b47";
  let drawing = false;
  let doodleHasStroke = false;

  function initDoodlePad() {
    const canvas = $("doodleCanvas");
    const ctx = canvas.getContext("2d");
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = 3.5;

    function getPos(e) {
      const rect = canvas.getBoundingClientRect();
      const clientX = e.touches ? e.touches[0].clientX : e.clientX;
      const clientY = e.touches ? e.touches[0].clientY : e.clientY;
      return {
        x: ((clientX - rect.left) / rect.width) * canvas.width,
        y: ((clientY - rect.top) / rect.height) * canvas.height
      };
    }

    function startDraw(e) {
      e.preventDefault();
      drawing = true;
      doodleHasStroke = true;
      const pos = getPos(e);
      ctx.beginPath();
      ctx.strokeStyle = doodleInk;
      ctx.moveTo(pos.x, pos.y);
    }

    function moveDraw(e) {
      if (!drawing) return;
      e.preventDefault();
      const pos = getPos(e);
      ctx.lineTo(pos.x, pos.y);
      ctx.stroke();
    }

    function endDraw() {
      drawing = false;
    }

    canvas.addEventListener("mousedown", startDraw);
    canvas.addEventListener("mousemove", moveDraw);
    window.addEventListener("mouseup", endDraw);
    canvas.addEventListener("touchstart", startDraw, { passive: false });
    canvas.addEventListener("touchmove", moveDraw, { passive: false });
    canvas.addEventListener("touchend", endDraw);

    document.querySelectorAll("#doodleColors .ink-dot").forEach((btn) => {
      btn.addEventListener("click", () => {
        doodleInk = btn.dataset.ink;
        document.querySelectorAll("#doodleColors .ink-dot").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
      });
    });

    $("doodleClearBtn").addEventListener("click", clearDoodleCanvas);
    $("doodleApplyBtn").addEventListener("click", () => {
      if (!state.editing) return;
      if (!doodleHasStroke) {
        showToast("Draw a tiny doodle first! 🖌️");
        return;
      }
      state.editing.doodle = canvas.toDataURL("image/png");
      syncEditorVisuals();
      showToast("Doodle attached! ✨");
    });

    $("removeDoodleBtn").addEventListener("click", () => {
      if (!state.editing) return;
      state.editing.doodle = null;
      syncEditorVisuals();
    });
  }

  function clearDoodleCanvas() {
    const canvas = $("doodleCanvas");
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    doodleHasStroke = false;
  }

  // =========================================================================
  // Wire up UI Events
  // =========================================================================
  function bindEvents() {
    // Brand reset
    $("brandHome").addEventListener("click", () => {
      state.activeCategory = "All";
      state.searchQuery = "";
      $("searchInput").value = "";
      $("clearSearchBtn").classList.add("hidden");
      refreshAllCountsAndBoard();
    });

    // Search with tiny debounce
    let searchTimer = null;
    $("searchInput").addEventListener("input", (e) => {
      state.searchQuery = e.target.value;
      $("clearSearchBtn").classList.toggle("hidden", !state.searchQuery);
      clearTimeout(searchTimer);
      searchTimer = setTimeout(fetchNotes, 180);
    });

    $("clearSearchBtn").addEventListener("click", () => {
      state.searchQuery = "";
      $("searchInput").value = "";
      $("clearSearchBtn").classList.add("hidden");
      fetchNotes();
    });

    // Theme menu
    $("themeToggleBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = $("themeMenu");
      const open = menu.classList.toggle("hidden");
      $("themeToggleBtn").setAttribute("aria-expanded", String(!open));
    });

    document.querySelectorAll(".theme-option").forEach((btn) => {
      btn.addEventListener("click", () => saveTheme(btn.dataset.themeChoice));
    });

    document.addEventListener("click", (e) => {
      if (!e.target.closest(".theme-picker-wrap")) {
        $("themeMenu").classList.add("hidden");
        $("themeToggleBtn").setAttribute("aria-expanded", "false");
      }
    });

    // Create buttons
    $("fabNote").addEventListener("click", () => openNewNote("note"));
    $("fabChecklist").addEventListener("click", () => openNewNote("checklist"));
    $("emptyCreateBtn").addEventListener("click", () => openNewNote("note"));

    // Editor controls
    $("editorCloseBtn").addEventListener("click", closeEditorModal);
    $("editorSaveBtn").addEventListener("click", saveCurrentNote);
    $("editorDeleteBtn").addEventListener("click", deleteCurrentNote);

    $("editorModal").addEventListener("click", (e) => {
      if (e.target === $("editorModal")) closeEditorModal();
    });

    $("editorPinBtn").addEventListener("click", () => {
      if (!state.editing) return;
      state.editing.pinned = !state.editing.pinned;
      syncEditorVisuals();
    });

    // Mode switch
    $("modeNoteBtn").addEventListener("click", () => {
      if (!state.editing) return;
      state.editing.note_type = "note";
      syncEditorVisuals();
    });

    $("modeChecklistBtn").addEventListener("click", () => {
      if (!state.editing) return;
      state.editing.note_type = "checklist";
      if (!state.editing.checklist.length && $("editorContentInput").value.trim()) {
        // Convert lines into checklist items!
        state.editing.checklist = $("editorContentInput").value
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean)
          .map((text, idx) => ({ id: `conv-${idx}`, text, done: false }));
      }
      syncEditorVisuals();
      renderEditorChecklist();
    });

    // Checklist add
    $("addChecklistBtn").addEventListener("click", addChecklistItemFromInput);
    $("newChecklistInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        addChecklistItemFromInput();
      }
    });

    // Studio tabs
    document.querySelectorAll(".studio-tab").forEach((tab) => {
      tab.addEventListener("click", () => switchStudioTab(tab.dataset.panel));
    });

    // Paper color / pattern / frame / font / bullet pickers
    document.querySelectorAll("#colorChoices .color-dot").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.editing) return;
        state.editing.color = btn.dataset.color;
        syncEditorVisuals();
      });
    });

    document.querySelectorAll("#patternChoices .mini-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.editing) return;
        state.editing.pattern = btn.dataset.pattern;
        syncEditorVisuals();
      });
    });

    document.querySelectorAll("#frameChoices .mini-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.editing) return;
        state.editing.frame = btn.dataset.frame;
        syncEditorVisuals();
      });
    });

    document.querySelectorAll("#fontChoices .mini-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.editing) return;
        state.editing.font = btn.dataset.font;
        syncEditorVisuals();
      });
    });

    document.querySelectorAll("#bulletChoices .mini-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!state.editing) return;
        state.editing.bullet_style = btn.dataset.bullet;
        syncEditorVisuals();
        renderEditorChecklist();
      });
    });

    $("editorCategorySelect").addEventListener("change", (e) => {
      if (!state.editing) return;
      state.editing.category = e.target.value;
      syncEditorVisuals();
    });

    $("editorReminderInput").addEventListener("change", (e) => {
      if (!state.editing) return;
      state.editing.reminder = e.target.value;
      syncEditorVisuals();
    });

    // Lock toggle
    $("toggleLockBtn").addEventListener("click", () => {
      const d = state.editing;
      if (!d) return;
      if (d.locked) {
        d.locked = false;
        d.pendingPin = "";
        showToast("Lock will be removed on Save 🔓");
        syncEditorVisuals();
      } else {
        const pin = $("editorPinInput").value.trim();
        if (pin.length < 4) {
          showToast("Please enter at least 4 digits for your PIN");
          $("editorPinInput").focus();
          return;
        }
        d.locked = true;
        d.pendingPin = pin;
        $("editorPinInput").value = "";
        showToast("PIN set! Save note to lock 🔒");
        syncEditorVisuals();
      }
    });

    // PIN unlock modal
    $("pinCancelBtn").addEventListener("click", closePinModal);
    $("pinConfirmBtn").addEventListener("click", submitPinUnlock);
    $("pinUnlockInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") submitPinUnlock();
    });
    $("pinModal").addEventListener("click", (e) => {
      if (e.target === $("pinModal")) closePinModal();
    });

    // Escape key closes modals
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (!$("pinModal").classList.contains("hidden")) closePinModal();
        else if (!$("editorModal").classList.contains("hidden")) closeEditorModal();
      }
    });
  }

  // Boot
  initMascots();
  initDoodlePad();
  bindEvents();
  loadInitial();
})();
