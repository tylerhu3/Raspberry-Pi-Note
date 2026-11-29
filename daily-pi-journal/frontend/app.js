/* Daily Pi Journal — Deep Guided Daily Journal Frontend (Vanilla JS) */

(() => {
  "use strict";

  const DEEP_PROMPTS = [
    "When did I feel most like myself today?",
    "What quiet truth have I been avoiding lately?",
    "What gave me energy today, and what quietly drained it?",
    "What would a kinder, wiser version of me say about today?",
    "Where did I act out of habit instead of intention today?",
    "What small moment today deserves to be remembered a year from now?",
    "What am I still holding onto that I am ready to soften or release?",
    "Who made my day a little lighter, and have I told them?",
    "What did today teach me about what I actually value?",
    "Where did I show up with courage, even if nobody else saw it?",
    "If I could replay one hour of today, what would I do differently?",
    "What felt unfinished today, and can I let it rest until tomorrow?",
    "What boundary protected my peace today — or needed to?",
    "How am I different today than I was six months ago?",
    "What is one honest compliment I can give myself tonight?",
    "What am I quietly looking forward to in the days ahead?",
  ];

  const state = {
    view: "write",
    selectedDate: localTodayISO(),
    currentEntry: null,
    unlockedPin: null,
    selectedMood: "grounded",
    selectedFulfillment: 3,
    deepPrompt: DEEP_PROMPTS[0],
    questions: [],
    entryDatesSet: new Set(),
    archiveEntries: [],
    archiveMood: "all",
    archiveQuery: "",
    pendingUnlockEntryId: null,
    theme: "banyan",
    dirty: false,
    autoSaveTimer: null,
    isSaving: false,
  };

  const $ = (id) => document.getElementById(id);

  // --- Date & Greeting Helpers ---
  function localTodayISO() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function parseLocalISO(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
  }

  function formatISO(dt) {
    const y = dt.getFullYear();
    const m = String(dt.getMonth() + 1).padStart(2, "0");
    const d = String(dt.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function shiftDateISO(iso, deltaDays) {
    const dt = parseLocalISO(iso);
    dt.setDate(dt.getDate() + deltaDays);
    return formatISO(dt);
  }

  function formatFullDate(iso) {
    const dt = parseLocalISO(iso);
    const formatted = dt.toLocaleDateString(undefined, {
      weekday: "long",
      month: "long",
      day: "numeric",
      year: "numeric",
    });
    return iso === localTodayISO() ? `Today · ${formatted}` : formatted;
  }

  function timeOfDayGreeting() {
    const hour = new Date().getHours();
    if (hour >= 5 && hour < 12) return "Good morning";
    if (hour >= 12 && hour < 17) return "Good afternoon";
    if (hour >= 17 && hour < 22) return "Good evening";
    return "Quiet late night";
  }

  function formatClockTime() {
    return new Date().toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function capitalize(str) {
    if (!str) return "";
    return str.charAt(0).toUpperCase() + str.slice(1);
  }

  function autoResize(el) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.max(el.scrollHeight, 92)}px`;
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2500);
  }

  async function api(path, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    if (opts.body && typeof opts.body !== "string") {
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.error || `Request failed (${resp.status})`);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  // --- Theme ---
  function applyTheme(theme) {
    state.theme = theme || "banyan";
    document.documentElement.setAttribute("data-theme", state.theme);
    document.querySelectorAll(".theme-option").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.themeChoice === state.theme);
    });
  }

  async function saveTheme(theme) {
    applyTheme(theme);
    try {
      await api("/api/settings", { method: "PUT", body: { theme } });
    } catch {
      // Non-fatal
    }
  }

  // --- View Switching ---
  function setView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.view === viewName);
    });
    $("view-write").classList.toggle("hidden", viewName !== "write");
    $("view-archive").classList.toggle("hidden", viewName !== "archive");
    $("view-questions").classList.toggle("hidden", viewName !== "questions");

    if (viewName === "archive") {
      loadStats();
      loadArchive();
    } else if (viewName === "questions") {
      renderManageQuestions();
    }
  }

  // --- Week Strip ---
  function getWeekDates(anchorISO) {
    const dt = parseLocalISO(anchorISO);
    const dayOfWeek = dt.getDay(); // 0 = Sun
    const mondayOffset = dayOfWeek === 0 ? -6 : 1 - dayOfWeek;
    dt.setDate(dt.getDate() + mondayOffset);
    const days = [];
    for (let i = 0; i < 7; i += 1) {
      const d = new Date(dt);
      d.setDate(dt.getDate() + i);
      days.push(d);
    }
    return days;
  }

  async function refreshWeekStrip() {
    const weekDates = getWeekDates(state.selectedDate);
    const startISO = formatISO(weekDates[0]);
    const endISO = formatISO(weekDates[6]);
    try {
      const { dates } = await api(`/api/entries/dates?start=${startISO}&end=${endISO}`);
      state.entryDatesSet = new Set(dates);
    } catch {
      // Keep existing set on error
    }

    const today = localTodayISO();
    const strip = $("weekStrip");
    strip.innerHTML = "";

    weekDates.forEach((dt) => {
      const iso = formatISO(dt);
      const dow = dt.toLocaleDateString(undefined, { weekday: "short" });
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "week-day-btn";
      if (iso === state.selectedDate) btn.classList.add("selected");
      if (iso === today) btn.classList.add("is-today");
      if (state.entryDatesSet.has(iso)) btn.classList.add("has-entry");
      btn.innerHTML = `
        <span class="week-dow">${escapeHtml(dow)}</span>
        <span class="week-num">${dt.getDate()}</span>
        <span class="week-dot" aria-hidden="true"></span>
      `;
      btn.title = formatFullDate(iso);
      btn.addEventListener("click", () => loadEntryForDate(iso));
      strip.appendChild(btn);
    });
  }

  // --- Deep Questions Grid ---
  async function loadQuestions() {
    const { questions } = await api("/api/questions");
    state.questions = questions;
    renderWriteQuestionCards();
    renderManageQuestions();
  }

  function renderWriteQuestionCards(existingResponses = null) {
    const grid = $("questionsGrid");
    // Preserve current typed values if re-rendering without explicit responses
    const currentVals = existingResponses || collectResponsesFromDOM();
    grid.innerHTML = "";

    const activeQuestions = state.questions.filter((q) => q.active);
    activeQuestions.forEach((q) => {
      const card = document.createElement("article");
      card.className = `question-card tone-${q.tone}`;

      const val = currentVals[q.q_key] || "";
      card.innerHTML = `
        <h2 class="question-prompt">${escapeHtml(q.prompt)}</h2>
        ${q.hint ? `<p class="question-hint">${escapeHtml(q.hint)}</p>` : ""}
        <textarea
          class="card-textarea question-answer-input${q.tone === "sage" ? " on-sage" : ""}"
          data-qkey="${escapeHtml(q.q_key)}"
          rows="3"
          placeholder="Write your reflection..."
        ></textarea>
      `;

      const textarea = card.querySelector("textarea");
      textarea.value = val;
      textarea.addEventListener("input", () => {
        autoResize(textarea);
        handleUserEdit();
      });

      grid.appendChild(card);
      requestAnimationFrame(() => autoResize(textarea));
    });
  }

  function collectResponsesFromDOM() {
    const out = {};
    document.querySelectorAll(".question-answer-input").forEach((el) => {
      const key = el.dataset.qkey;
      if (key) out[key] = el.value;
    });
    return out;
  }

  // --- Live Counters & Auto-Save ---
  function updateLiveMetrics() {
    const responses = collectResponsesFromDOM();
    const activeCount = state.questions.filter((q) => q.active).length + 1; // +1 for Deep Question
    let reflected = Object.values(responses).filter((v) => v.trim().length > 0).length;
    if ($("deepAnswerInput").value.trim().length > 0) reflected += 1;
    $("progressPill").textContent = `${reflected} of ${activeCount} reflected`;

    const parts = [
      $("entryTitleInput").value,
      $("deepAnswerInput").value,
      $("freewriteInput").value,
      ...Object.values(responses),
    ];
    const words = parts
      .join(" ")
      .trim()
      .split(/\s+/)
      .filter(Boolean).length;
    $("wordCounter").textContent = `${words} ${words === 1 ? "word" : "words"}`;
  }

  function setSaveStatus(text, saving = false) {
    const el = $("saveStatus");
    el.textContent = text;
    el.classList.toggle("saving", saving);
  }

  function handleUserEdit() {
    state.dirty = true;
    updateLiveMetrics();
    setSaveStatus("Unsaved");

    clearTimeout(state.autoSaveTimer);
    state.autoSaveTimer = setTimeout(() => {
      // Do not auto-save if user just enabled lock and hasn't entered a 4+ char PIN yet
      const wantLock = $("lockEntryCheckbox").checked;
      const pinVal = $("entryPinInput").value.trim();
      const needsNewPin = wantLock && (!state.currentEntry || !state.currentEntry.locked) && pinVal.length < 4;
      if (!needsNewPin && hasAnyContent()) {
        saveCurrentEntry({ silent: true });
      }
    }, 1400);
  }

  function hasAnyContent() {
    const responses = collectResponsesFromDOM();
    return Boolean(
      $("entryTitleInput").value.trim() ||
      $("deepAnswerInput").value.trim() ||
      $("freewriteInput").value.trim() ||
      Object.values(responses).some((v) => v.trim())
    );
  }

  // --- Mood & Fulfillment ---
  function setSelectedMood(mood) {
    state.selectedMood = mood || "grounded";
    document.querySelectorAll("#moodSelector .mood-pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mood === state.selectedMood);
    });
  }

  function setSelectedFulfillment(rating) {
    state.selectedFulfillment = Math.max(1, Math.min(5, Number(rating) || 3));
    document.querySelectorAll("#fulfillmentSelector .dot-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.rating) === state.selectedFulfillment);
    });
  }

  function pickDeepPromptForDate(iso) {
    let hash = 0;
    for (let i = 0; i < iso.length; i += 1) {
      hash = (hash * 31 + iso.charCodeAt(i)) % DEEP_PROMPTS.length;
    }
    return DEEP_PROMPTS[hash];
  }

  // --- Load & Populate Entry ---
  function populateComposer(entry) {
    const isLocked = entry && entry.locked && !state.unlockedPin;
    $("lockedBanner").classList.toggle("hidden", !isLocked);
    $("entryForm").classList.toggle("hidden", isLocked);
    if (isLocked) return;

    if (!entry) {
      state.deepPrompt = pickDeepPromptForDate(state.selectedDate);
      $("deepPromptText").textContent = state.deepPrompt;
      $("entryTitleInput").value = "";
      $("deepAnswerInput").value = "";
      $("freewriteInput").value = "";
      $("tagsInput").value = "";
      renderWriteQuestionCards({});
      setSelectedMood("grounded");
      setSelectedFulfillment(3);
      $("lockEntryCheckbox").checked = false;
      $("entryPinInput").value = "";
      $("entryPinInput").classList.add("hidden");
      $("deleteEntryBtn").classList.add("hidden");
      setSaveStatus("New page");
    } else {
      state.deepPrompt = entry.deep_prompt || pickDeepPromptForDate(entry.entry_date);
      $("deepPromptText").textContent = state.deepPrompt;
      $("entryTitleInput").value = entry.title || "";
      $("deepAnswerInput").value = entry.deep_answer || "";
      $("freewriteInput").value = entry.freewrite || "";
      $("tagsInput").value = (entry.tags || []).join(", ");
      renderWriteQuestionCards(entry.responses || {});
      setSelectedMood(entry.mood || "grounded");
      setSelectedFulfillment(entry.fulfillment || 3);
      $("lockEntryCheckbox").checked = Boolean(entry.locked);
      $("entryPinInput").value = "";
      $("entryPinInput").classList.toggle("hidden", !entry.locked);
      $("deleteEntryBtn").classList.remove("hidden");
      setSaveStatus("Saved");
    }

    autoResize($("deepAnswerInput"));
    autoResize($("freewriteInput"));
    state.dirty = false;
    updateLiveMetrics();
  }

  async function loadEntryForDate(iso) {
    clearTimeout(state.autoSaveTimer);
    state.selectedDate = iso;
    state.unlockedPin = null;
    $("entryDateInput").value = iso;
    $("formattedDateLabel").textContent = formatFullDate(iso);
    const isToday = iso === localTodayISO();
    $("jumpTodayBtn").classList.toggle("hidden", isToday);
    $("greetingLine").textContent = isToday
      ? `${timeOfDayGreeting()} · Today's Journal`
      : "Revisiting a Past Day";
    $("dayScriptHeading").textContent = isToday
      ? parseLocalISO(iso).toLocaleDateString(undefined, { weekday: "long" })
      : parseLocalISO(iso).toLocaleDateString(undefined, { month: "long", day: "numeric" });

    refreshWeekStrip();

    try {
      const { entry } = await api(`/api/entries/date/${iso}`);
      state.currentEntry = entry;
      populateComposer(entry);
    } catch (err) {
      if (err.status === 404) {
        state.currentEntry = null;
        populateComposer(null);
      } else {
        showToast(err.message);
      }
    }
  }

  async function saveCurrentEntry({ silent = false } = {}) {
    if (state.isSaving) return;
    clearTimeout(state.autoSaveTimer);

    const wantLocked = $("lockEntryCheckbox").checked;
    const pinVal = $("entryPinInput").value.trim();

    if (wantLocked && (!state.currentEntry || !state.currentEntry.locked) && pinVal.length < 4) {
      if (!silent) {
        showToast("Please enter a PIN of at least 4 characters.");
        $("entryPinInput").focus();
      }
      return;
    }

    const tags = $("tagsInput")
      .value.split(",")
      .map((t) => t.trim())
      .filter(Boolean);

    const payload = {
      entry_date: state.selectedDate,
      title: $("entryTitleInput").value.trim(),
      mood: state.selectedMood,
      fulfillment: state.selectedFulfillment,
      responses: collectResponsesFromDOM(),
      deep_prompt: state.deepPrompt,
      deep_answer: $("deepAnswerInput").value,
      freewrite: $("freewriteInput").value,
      tags,
      locked: wantLocked,
    };

    if (state.unlockedPin) {
      payload.current_pin = state.unlockedPin;
    }
    if (pinVal) {
      payload.pin = pinVal;
      payload.new_pin = pinVal;
    }

    state.isSaving = true;
    setSaveStatus("Saving…", true);
    try {
      let data;
      if (state.currentEntry) {
        data = await api(`/api/entries/${state.currentEntry.id}`, {
          method: "PUT",
          body: payload,
        });
      } else {
        data = await api("/api/entries", {
          method: "POST",
          body: payload,
        });
      }
      state.currentEntry = data.entry;
      if (wantLocked && pinVal) {
        state.unlockedPin = pinVal;
      } else if (!wantLocked) {
        state.unlockedPin = null;
      }
      $("deleteEntryBtn").classList.remove("hidden");
      state.dirty = false;
      setSaveStatus(`Saved at ${formatClockTime()}`);
      refreshWeekStrip();
      if (!silent) {
        showToast("Journal page saved.");
      }
    } catch (err) {
      setSaveStatus("Save failed");
      if (!silent) showToast(err.message);
    } finally {
      state.isSaving = false;
    }
  }

  async function handleDeleteEntry() {
    if (!state.currentEntry) return;
    if (!window.confirm("Delete this day's journal page permanently?")) return;
    try {
      const headers = {};
      if (state.unlockedPin) headers["X-Entry-Pin"] = state.unlockedPin;
      await api(`/api/entries/${state.currentEntry.id}`, {
        method: "DELETE",
        headers,
      });
      state.currentEntry = null;
      state.unlockedPin = null;
      populateComposer(null);
      refreshWeekStrip();
      showToast("Journal page deleted.");
    } catch (err) {
      showToast(err.message);
    }
  }

  // --- PIN Modal ---
  function openPinModal(entryId) {
    state.pendingUnlockEntryId = entryId;
    $("pinModalInput").value = "";
    $("pinModalError").classList.add("hidden");
    $("pinModal").classList.remove("hidden");
    setTimeout(() => $("pinModalInput").focus(), 30);
  }

  function closePinModal() {
    state.pendingUnlockEntryId = null;
    $("pinModal").classList.add("hidden");
  }

  async function handlePinUnlock(ev) {
    ev.preventDefault();
    const pin = $("pinModalInput").value.trim();
    if (!pin || !state.pendingUnlockEntryId) return;

    try {
      const { entry } = await api(`/api/entries/${state.pendingUnlockEntryId}/unlock`, {
        method: "POST",
        body: { pin },
      });
      state.unlockedPin = pin;
      state.currentEntry = entry;
      state.selectedDate = entry.entry_date;
      $("entryDateInput").value = entry.entry_date;
      $("formattedDateLabel").textContent = formatFullDate(entry.entry_date);
      closePinModal();
      setView("write");
      populateComposer(entry);
      refreshWeekStrip();
      showToast("Page unlocked.");
    } catch (err) {
      $("pinModalError").textContent = err.message || "Incorrect PIN";
      $("pinModalError").classList.remove("hidden");
    }
  }

  // --- Archive & Stats ---
  async function loadStats() {
    try {
      const { stats } = await api("/api/stats");
      $("statStreak").textContent = stats.current_streak;
      $("statEntries").textContent = stats.total_entries;
      $("statWords").textContent = stats.total_words.toLocaleString();
      $("statFulfillment").textContent =
        stats.total_entries > 0 ? `${stats.avg_fulfillment}/5` : "—";
    } catch {
      // Ignore
    }
  }

  async function loadArchive() {
    const params = new URLSearchParams();
    if (state.archiveMood && state.archiveMood !== "all") {
      params.set("mood", state.archiveMood);
    }
    if (state.archiveQuery.trim()) {
      params.set("q", state.archiveQuery.trim());
    }
    const qs = params.toString() ? `?${params.toString()}` : "";
    try {
      const { entries } = await api(`/api/entries${qs}`);
      state.archiveEntries = entries;
      renderArchive();
    } catch (err) {
      showToast(err.message);
    }
  }

  function extractPreviewText(entry) {
    if (entry.locked) return "Locked private reflection — tap to unlock with PIN.";
    const answers = Object.values(entry.responses || {}).filter((v) => v && v.trim());
    if (answers.length) return answers[0];
    if (entry.deep_answer && entry.deep_answer.trim()) return entry.deep_answer;
    if (entry.freewrite && entry.freewrite.trim()) return entry.freewrite;
    return "No reflection text recorded yet.";
  }

  function renderArchive() {
    const grid = $("archiveGrid");
    const empty = $("archiveEmpty");
    grid.innerHTML = "";

    if (!state.archiveEntries.length) {
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");

    state.archiveEntries.forEach((entry, index) => {
      // Alternating checkerboard Linen & Sage rhythm
      const rowIdx = Math.floor(index / 2);
      const colIdx = index % 2;
      const tone = (rowIdx + colIdx) % 2 === 0 ? "linen" : "sage";

      const card = document.createElement("article");
      card.className = `archive-card tone-${tone}`;

      const heading = entry.title || formatFullDate(entry.entry_date);
      const preview = extractPreviewText(entry);
      const tagsHtml = (entry.tags || [])
        .map((t) => `<span class="tag-chip">#${escapeHtml(t)}</span>`)
        .join("");

      card.innerHTML = `
        <div class="archive-card-top">
          <span>${escapeHtml(entry.entry_date)}</span>
          <span>${entry.locked ? "Locked · " : ""}${escapeHtml(capitalize(entry.mood))} · ${entry.fulfillment}/5</span>
        </div>
        <h3 class="archive-card-title">${escapeHtml(heading)}</h3>
        <p class="archive-card-excerpt">${escapeHtml(preview)}</p>
        ${tagsHtml ? `<div class="archive-card-tags">${tagsHtml}</div>` : ""}
      `;

      card.addEventListener("click", () => {
        if (entry.locked) {
          openPinModal(entry.id);
        } else {
          setView("write");
          loadEntryForDate(entry.entry_date);
        }
      });

      grid.appendChild(card);
    });
  }

  async function handleRevisitMemory() {
    try {
      const { entry } = await api(`/api/entries/random?exclude=${state.selectedDate}`);
      setView("write");
      loadEntryForDate(entry.entry_date);
      showToast(`Revisiting ${entry.entry_date}`);
    } catch {
      showToast("No other unlocked pages to revisit yet.");
    }
  }

  // --- Questions Manager ---
  function renderManageQuestions() {
    const grid = $("manageQuestionsGrid");
    grid.innerHTML = "";

    state.questions.forEach((q) => {
      const card = document.createElement("article");
      card.className = `manage-q-card tone-${q.tone}${q.active ? "" : " paused"}`;
      card.innerHTML = `
        <h3 class="manage-q-title">${escapeHtml(q.prompt)}</h3>
        ${q.hint ? `<p class="manage-q-hint">${escapeHtml(q.hint)}</p>` : ""}
        <div class="manage-q-actions">
          <button type="button" class="mini-action" data-qact="toggle">${q.active ? "Active" : "Paused"}</button>
          <button type="button" class="mini-action" data-qact="tone">Flip Tone</button>
          <button type="button" class="mini-action" data-qact="delete">Remove</button>
        </div>
      `;

      card.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-qact]");
        if (!btn) return;
        const act = btn.dataset.qact;
        try {
          if (act === "toggle") {
            await api(`/api/questions/${q.id}`, {
              method: "PUT",
              body: { active: !q.active },
            });
          } else if (act === "tone") {
            await api(`/api/questions/${q.id}`, {
              method: "PUT",
              body: { tone: q.tone === "linen" ? "sage" : "linen" },
            });
          } else if (act === "delete") {
            if (!window.confirm("Remove this question from your daily template?")) return;
            await api(`/api/questions/${q.id}`, { method: "DELETE" });
          }
          await loadQuestions();
          if (state.currentEntry) {
            renderWriteQuestionCards(state.currentEntry.responses || {});
          }
        } catch (err) {
          showToast(err.message);
        }
      });

      grid.appendChild(card);
    });
  }

  async function handleAddQuestion(ev) {
    ev.preventDefault();
    const prompt = $("newQuestionPrompt").value.trim();
    const hint = $("newQuestionHint").value.trim();
    const tone = $("newQuestionTone").value;
    if (!prompt) return;

    try {
      await api("/api/questions", {
        method: "POST",
        body: tone ? { prompt, hint, tone } : { prompt, hint },
      });
      $("newQuestionPrompt").value = "";
      $("newQuestionHint").value = "";
      $("newQuestionTone").value = "";
      await loadQuestions();
      showToast("Question added to your daily journal.");
    } catch (err) {
      showToast(err.message);
    }
  }

  // --- Events ---
  function bindEvents() {
    $("brandHome").addEventListener("click", () => {
      setView("write");
      loadEntryForDate(localTodayISO());
    });

    document.querySelectorAll(".nav-tab").forEach((tab) => {
      tab.addEventListener("click", () => setView(tab.dataset.view));
    });

    // Theme dropdown
    $("themeBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      const hidden = $("themeMenu").classList.toggle("hidden");
      $("themeBtn").setAttribute("aria-expanded", String(!hidden));
    });
    document.querySelectorAll(".theme-option").forEach((btn) => {
      btn.addEventListener("click", () => {
        saveTheme(btn.dataset.themeChoice);
        $("themeMenu").classList.add("hidden");
        $("themeBtn").setAttribute("aria-expanded", "false");
      });
    });
    document.addEventListener("click", () => {
      $("themeMenu").classList.add("hidden");
      $("themeBtn").setAttribute("aria-expanded", "false");
    });

    // Date navigation
    $("prevDayBtn").addEventListener("click", () => {
      loadEntryForDate(shiftDateISO(state.selectedDate, -1));
    });
    $("nextDayBtn").addEventListener("click", () => {
      loadEntryForDate(shiftDateISO(state.selectedDate, 1));
    });
    $("entryDateInput").addEventListener("change", (e) => {
      if (e.target.value) loadEntryForDate(e.target.value);
    });
    $("jumpTodayBtn").addEventListener("click", () => {
      loadEntryForDate(localTodayISO());
    });

    // Mood & fulfillment
    document.querySelectorAll("#moodSelector .mood-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        setSelectedMood(btn.dataset.mood);
        handleUserEdit();
      });
    });
    document.querySelectorAll("#fulfillmentSelector .dot-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        setSelectedFulfillment(btn.dataset.rating);
        handleUserEdit();
      });
    });

    // Shuffle deep question
    $("shuffleDeepBtn").addEventListener("click", () => {
      const idx = DEEP_PROMPTS.indexOf(state.deepPrompt);
      state.deepPrompt = DEEP_PROMPTS[(idx + 1) % DEEP_PROMPTS.length];
      $("deepPromptText").textContent = state.deepPrompt;
      handleUserEdit();
    });

    // Text inputs -> live metrics + auto-save
    [$("entryTitleInput"), $("tagsInput")].forEach((el) => {
      el.addEventListener("input", handleUserEdit);
    });
    [$("deepAnswerInput"), $("freewriteInput")].forEach((el) => {
      el.addEventListener("input", () => {
        autoResize(el);
        handleUserEdit();
      });
    });

    // PIN lock toggle
    $("lockEntryCheckbox").addEventListener("change", (e) => {
      $("entryPinInput").classList.toggle("hidden", !e.target.checked);
    });

    // Save / Delete / Unlock
    $("entryForm").addEventListener("submit", (e) => {
      e.preventDefault();
      saveCurrentEntry({ silent: false });
    });
    $("deleteEntryBtn").addEventListener("click", handleDeleteEntry);
    $("unlockCurrentBtn").addEventListener("click", () => {
      if (state.currentEntry) openPinModal(state.currentEntry.id);
    });

    // Cmd/Ctrl+S shortcut
    document.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s" && state.view === "write") {
        e.preventDefault();
        saveCurrentEntry({ silent: false });
      }
    });

    // PIN Modal
    $("pinUnlockForm").addEventListener("submit", handlePinUnlock);
    $("pinModalCancel").addEventListener("click", closePinModal);
    $("pinModal").addEventListener("click", (e) => {
      if (e.target === $("pinModal")) closePinModal();
    });

    // Archive filters & memory revisit
    let searchTimer = null;
    $("archiveSearchInput").addEventListener("input", (e) => {
      state.archiveQuery = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(loadArchive, 180);
    });
    document.querySelectorAll("#archiveMoodFilters .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.archiveMood = btn.dataset.moodFilter;
        document.querySelectorAll("#archiveMoodFilters .filter-pill").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        loadArchive();
      });
    });
    $("revisitMemoryBtn").addEventListener("click", handleRevisitMemory);
    $("emptyWriteBtn").addEventListener("click", () => {
      setView("write");
      loadEntryForDate(localTodayISO());
    });

    // Questions manager
    $("addQuestionForm").addEventListener("submit", handleAddQuestion);
  }

  // --- Init ---
  async function init() {
    bindEvents();
    try {
      const { settings } = await api("/api/settings");
      applyTheme(settings.theme || "banyan");
      if (settings.journal_title) {
        $("journalBrandTitle").textContent = settings.journal_title;
      }
    } catch {
      applyTheme("banyan");
    }
    await loadQuestions();
    await loadEntryForDate(localTodayISO());
  }

  document.addEventListener("DOMContentLoaded", init);
})();
