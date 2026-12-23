/* Lokal Toplantı Asistanı — Vanilla JS SPA (CDN'siz) */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const ic = (name, cls = "ic-sm") => `<svg class="ic ${cls}"><use href="#ic-${name}"/></svg>`;

  const AVATAR_GRADIENTS = [
    "linear-gradient(135deg,#3b82f6,#6366f1)",
    "linear-gradient(135deg,#8b5cf6,#ec4899)",
    "linear-gradient(135deg,#06b6d4,#3b82f6)",
    "linear-gradient(135deg,#10b981,#059669)",
    "linear-gradient(135deg,#f59e0b,#ef4444)",
    "linear-gradient(135deg,#6366f1,#14b8a6)",
  ];

  function avatarHtml(name, large = false) {
    const clean = String(name || "?").trim();
    const parts = clean.split(/\s+/).filter(Boolean);
    const initials = ((parts[0]?.[0] || "") + (parts[1]?.[0] || parts[0]?.[1] || "")).toUpperCase() || "?";
    let hash = 0;
    for (let i = 0; i < clean.length; i++) hash = (hash * 31 + clean.charCodeAt(i)) | 0;
    const bg = AVATAR_GRADIENTS[Math.abs(hash) % AVATAR_GRADIENTS.length];
    return `<span class="avatar ${large ? "avatar-lg" : ""}" style="background:${bg}">${esc(initials)}</span>`;
  }

  function emptyStateHtml(iconName, title, subtitle) {
    return `<div class="empty-state">
      <div class="empty-illus">${ic(iconName, "ic-xl")}</div>
      <strong>${esc(title)}</strong>
      ${subtitle ? `<span class="small muted">${esc(subtitle)}</span>` : ""}
    </div>`;
  }

  const state = {
    config: null,
    profiles: {},
    defaultConsent: "",
    models: [],
    devices: { mics: [], loopbacks: [] },
    meetingType: "GENERAL",
    captureMode: "teams_rtt",
    sessionState: "idle",
    report: null,
    reportLoadedForUuid: null,
    selectedTodoIds: new Set(),
    adoOverrideIds: null,
    adoScopeText: "",
    todos: [],
    memoryView: "meetings",
    expandedYears: new Set(),
    expandedMonths: new Set(),
    treeInitialized: false,
    selectedTag: "",
    selectedMeetingId: null,
    selectedPersonaId: null,
    personaTimelineFilter: "all",
    personasCache: [],
    selectedParticipants: new Set(),
    extraParticipants: [],
    detectedSpeakers: [],
    speakerMapping: {},
    glossaryTerms: [],
    editingLlmId: null,
    ws: null,
    pollTimer: null,
    draftSaveTimer: null,
    searchTimer: null,
  };

  // ============================================================ API & Toast
  async function api(url, opts = {}) {
    const init = { method: opts.method || "GET", headers: {} };
    if (opts.body instanceof FormData) {
      init.body = opts.body;
    } else if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    const res = await fetch(url, init);
    if (opts.raw) {
      if (!res.ok) {
        let msg = `Hata (${res.status})`;
        try {
          const j = await res.json();
          if (j.detail) msg = j.detail;
        } catch {}
        throw new Error(msg);
      }
      return res;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `İstek başarısız (${res.status})`);
    return data;
  }

  function toast(msg, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    const icon = kind === "ok" ? "check-circle" : kind === "err" ? "alert" : "sparkles";
    el.innerHTML = `${ic(icon)}<span>${esc(msg)}</span>`;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function copyText(text, btn, doneLabel = "Kopyalandı ✓") {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    if (btn) {
      const prev = btn.innerHTML;
      btn.innerHTML = `${ic("check")} ${esc(doneLabel)}`;
      setTimeout(() => { btn.innerHTML = prev; }, 1600);
    } else {
      toast("Panoya kopyalandı", "ok");
    }
  }

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const h = String(Math.floor(s / 3600)).padStart(2, "0");
    const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
    const r = String(s % 60).padStart(2, "0");
    return `${h}:${m}:${r}`;
  }

  function fmtDate(iso) {
    if (!iso) return "";
    return String(iso).slice(0, 16).replace("T", " ");
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function filenameFromResponse(res, fallback) {
    const cd = res.headers.get("Content-Disposition") || "";
    const m = cd.match(/filename="?([^"]+)"?/i);
    return m ? m[1] : fallback;
  }

  // ============================================================ Navigation
  function initTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
        if (tab === "memory") { loadMemory(); loadTodos(); }
        if (tab === "personas") { loadPersonas(); }
        if (tab === "settings") { loadConfig(); loadDevices(); loadBackups(); }
      });
    });

    document.querySelectorAll("#memoryViewToggle button").forEach((btn) => {
      btn.addEventListener("click", () => setMemoryView(btn.dataset.mview));
    });

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    document.querySelectorAll(".modal-backdrop").forEach((bg) => {
      bg.addEventListener("click", (e) => { if (e.target === bg) bg.classList.remove("open"); });
    });
  }

  function setMemoryView(view) {
    state.memoryView = view === "todos" ? "todos" : "meetings";
    document.querySelectorAll("#memoryViewToggle button").forEach((b) => {
      b.classList.toggle("active", b.dataset.mview === state.memoryView);
    });
    $("memoryMeetingsView").classList.toggle("hidden", state.memoryView !== "meetings");
    $("memoryTodosView").classList.toggle("hidden", state.memoryView !== "todos");
    $("memoryMeetingsBar").classList.toggle("hidden", state.memoryView !== "meetings");
    $("memoryTodosBar").classList.toggle("hidden", state.memoryView !== "todos");
    updateMemoryClearBtn();
    if (state.memoryView === "todos") loadTodos();
    else loadMemory();
  }

  function updateMemoryClearBtn() {
    const hasSearch = Boolean(($("memorySearchInput")?.value || "").trim());
    const hasFilter = hasSearch || Boolean(state.selectedTag)
      || Boolean($("todoOwnerFilter")?.value) || Boolean($("todoAdoFilter")?.value)
      || Boolean($("todoPriorityFilter")?.value);
    $("btnMemoryClear")?.classList.toggle("hidden", !hasFilter);
  }

  function openModal(id) { $(id).classList.add("open"); }
  function closeModal(id) { $(id).classList.remove("open"); }

  function confirmDialog({ title = "Onay", message = "", confirmText = "Onayla", cancelText = "İptal", danger = true } = {}) {
    return new Promise((resolve) => {
      const modal = $("confirmDialogModal");
      const okBtn = $("confirmDialogOk");
      const cancelBtn = $("confirmDialogCancel");
      const iconWrap = $("confirmDialogIcon");
      $("confirmDialogTitle").textContent = title;
      $("confirmDialogMessage").textContent = message;
      okBtn.textContent = confirmText;
      cancelBtn.textContent = cancelText;
      okBtn.className = `btn btn-sm ${danger ? "btn-danger" : "btn-primary"}`;
      iconWrap.className = `section-icon ${danger ? "danger" : ""}`;
      iconWrap.innerHTML = `<svg class="ic"><use href="#ic-${danger ? "alert" : "refresh"}"/></svg>`;

      const done = (val) => {
        modal.classList.remove("open");
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        modal.onclick = null;
        document.removeEventListener("keydown", onKey);
        resolve(val);
      };
      const onKey = (e) => {
        if (e.key === "Escape") done(false);
      };
      okBtn.onclick = () => done(true);
      cancelBtn.onclick = () => done(false);
      modal.onclick = (e) => { if (e.target === modal) done(false); };
      document.addEventListener("keydown", onKey);
      modal.classList.add("open");
      cancelBtn.focus();
    });
  }

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem("ma_theme", t); } catch {}
    const icon = $("themeToggleIcon");
    const label = $("themeToggleLabel");
    if (icon) icon.innerHTML = `<use href="#ic-${t === "dark" ? "sun" : "moon"}"/>`;
    if (label) label.textContent = t === "dark" ? "Açık Mod" : "Koyu Mod";
  }

  // ============================================================ Config & Devices
  async function loadConfig() {
    const data = await api("/api/config");
    state.config = data.config;
    state.profiles = data.profiles || {};
    state.defaultConsent = data.default_consent_text || "";
    state.models = data.models || [];
    applyTheme((state.config.ui && state.config.ui.theme) || "dark");

    // Rıza kartı
    $("consentTextInput").value = (state.config.consent_text || state.defaultConsent).slice(0, 3000);
    autoResizeConsent();

    // Kayıtlı LLM konfigürasyonları
    const list = state.config.llm_configs || [];
    const activeId = state.config.active_llm_id;
    const activeItem = list.find((c) => c.id === activeId) || list[0];
    const headerPill = $("activeLlmHeaderPill");
    if (headerPill && activeItem) {
      headerPill.textContent = `Aktif: ${activeItem.name}`;
    }
    renderLlmConfigsList();

    const ado = state.config.ado || {};
    $("cfgAdoArea").value = ado.area_path || "";
    $("cfgAdoIteration").value = ado.iteration_path || "";
    $("cfgAdoTags").value = ado.default_tags ?? "MeetingAssistant";
    $("cfgAdoIncludeMeetingTags").checked = ado.include_meeting_tags !== false;
    $("cfgAdoIncludeAssigned").checked = !!ado.include_assigned_to;

    const aud = state.config.audio || {};
    const mSel = $("cfgWhisperModel");
    mSel.innerHTML = `<option value="">Otomatik (${esc(state.models[0] || "model yok")})</option>` +
      state.models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    mSel.value = aud.whisper_model || "";
    $("cfgAudioLang").value = aud.language || "tr";
    $("cfgChunkSec").value = aud.chunk_seconds || 45;
    if ($("cfgSttWorkers")) $("cfgSttWorkers").value = String(aud.stt_workers ?? 0);
    if ($("cfgDefaultCaptureMode")) $("cfgDefaultCaptureMode").value = aud.default_capture_mode || "teams_rtt";
    $("cfgSaveTranscript").checked = aud.save_transcript !== false;
    $("cfgEnableDiarization").checked = aud.enable_diarization !== false;
    $("cfgUserName").value = state.config.user_name || "";
    $("reviewSaveTranscript").checked = aud.save_transcript !== false;

    state.glossaryTerms = (state.config.glossary || "")
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter((s, i, arr) => s && arr.findIndex((x) => x.toLowerCase() === s.toLowerCase()) === i);
    renderGlossaryChips();
    setCaptureMode((aud && aud.default_capture_mode) || state.captureMode || "teams_rtt");
    await refreshParticipantsPool();
  }

  const MODE_HINTS = {
    teams_rtt: "Teams toplantısında RTT / Canlı Altyazı açıkken gerçek kişi adı + ekip bilgisi anlık okunur (0 CPU, 0 sn bekleme).",
    teams_hybrid: "Konuşmacı adı Teams'ten alınır, yüksek kaliteli Türkçe metin lokal Whisper + Kurum Sözlüğü ile üretilir.",
    audio_only: "Teams kapalıyken veya yüz yüze toplantılarda: ses RAM'de tutulur, bitince sherpa-onnx konuşmacıları ayırır ve sesi siler.",
  };

  function setCaptureMode(mode) {
    state.captureMode = MODE_HINTS[mode] ? mode : "teams_rtt";
    document.querySelectorAll("#captureModeToggle button").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === state.captureMode);
    });
    const usesTeams = state.captureMode === "teams_rtt" || state.captureMode === "teams_hybrid";
    const usesAudio = state.captureMode === "teams_hybrid" || state.captureMode === "audio_only";
    $("teamsStatusBox").classList.toggle("hidden", !usesTeams);
    $("audioStatusPills").classList.toggle("hidden", !usesAudio);
    if (!usesAudio) {
      $("audioControlsWrap").classList.add("hidden");
      $("btnToggleAudioDevices")?.setAttribute("aria-expanded", "false");
    }
    $("participantsBox").classList.toggle("hidden", state.captureMode !== "audio_only" || state.sessionState === "recording");
    if (usesTeams && state.sessionState === "idle") checkTeamsStatus();
  }

  function setStudioFeedTab(tab) {
    state.studioFeedTab = tab === "paste" ? "paste" : "live";
    document.querySelectorAll("#studioFeedToggle button").forEach((b) => {
      b.classList.toggle("active", b.dataset.feed === state.studioFeedTab);
    });
    const isLiveTab = state.studioFeedTab === "live";
    $("liveSection").classList.toggle("hidden", !isLiveTab);
    $("studioBookmarkBar").classList.toggle("hidden", !isLiveTab);
    $("pasteTranscriptDetails").classList.toggle("hidden", isLiveTab);
  }

  function renderLiveEntries(entries, fallbackText, isActive = false) {
    const box = $("liveTailBox");
    if (!box) return;
    const nearBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 48;
    if (entries && entries.length) {
      const lastIdx = entries.length - 1;
      box.innerHTML = entries.map((e, idx) => {
        const latest = isActive && idx === lastIdx;
        return `
          <div class="live-line ${latest ? "is-latest" : ""}">
            ${e.time ? `<span class="live-line-time">${esc(e.time)}</span>` : ""}
            <div style="flex:1; min-width:0;">
              ${e.speaker ? `<span class="live-line-speaker">${esc(e.speaker)}:</span>` : ""}
              <span class="live-line-text">${esc(e.text)}</span>${latest ? `<span class="live-pulse-dot" title="Canlı akıyor"></span>` : ""}
            </div>
          </div>`;
      }).join("");
      if (nearBottom) box.scrollTop = box.scrollHeight;
    } else if (fallbackText) {
      box.innerHTML = `<div class="live-line"><span class="live-line-text">${esc(fallbackText)}</span></div>`;
    } else {
      box.innerHTML = `<div class="live-line"><span class="live-line-text dim">Konuşma bekleniyor...</span></div>`;
    }
  }

  async function copyRichMinutes(htmlStr, mdStr, btn) {
    try {
      if (navigator.clipboard && window.ClipboardItem && htmlStr) {
        const item = new ClipboardItem({
          "text/html": new Blob([htmlStr], { type: "text/html" }),
          "text/plain": new Blob([mdStr || ""], { type: "text/plain" }),
        });
        await navigator.clipboard.write([item]);
        toast("E-posta / Teams formatında kopyalandı", "ok");
        if (btn) {
          const orig = btn.innerHTML;
          btn.innerHTML = `${ic("check")} Kopyalandı`;
          setTimeout(() => { btn.innerHTML = orig; }, 1400);
        }
        return;
      }
    } catch {}
    copyText(mdStr || "", btn);
  }

  function downloadTextFile(content, filename, mime) {
    downloadBlob(new Blob([content], { type: mime }), filename);
  }

  function isOverdue(dueDate, status) {
    if (!dueDate || status === "CLOSED") return false;
    const today = new Date().toISOString().slice(0, 10);
    return String(dueDate).slice(0, 10) < today;
  }

  function prioPillHtml(prio) {
    const p = prio || "Orta";
    const cls = p === "Yüksek" ? "danger" : (p === "Düşük" ? "" : "warn");
    return `<span class="pill ${cls}">${esc(p)}</span>`;
  }

  async function loadBackups() {
    const box = $("backupsList");
    if (!box) return;
    try {
      const data = await api("/api/backups");
      const list = data.backups || [];
      if (!list.length) {
        box.innerHTML = `<div class="small dim">Henüz yedek alınmadı.</div>`;
        return;
      }
      box.innerHTML = list.map((b) => `
        <div class="editable-row" style="align-items:center; justify-content:space-between;">
          <span class="mono small">${esc(b.filename)}</span>
          <div class="row" style="gap:6px;">
            <span class="small muted">${fmtDate(b.created_at)} · ${b.size_kb} KB</span>
            <button type="button" class="btn btn-xs" data-restore-backup="${esc(b.filename)}" title="Bu yedekten veritabanını geri yükle">${ic("refresh")} Geri Yükle</button>
            <button type="button" class="icon-del" data-del-backup="${esc(b.filename)}" title="Yedeği sil">${ic("trash")}</button>
          </div>
        </div>`).join("");
      box.querySelectorAll("[data-restore-backup]").forEach((btn) => {
        btn.onclick = async () => {
          const fname = btn.dataset.restoreBackup;
          if (!(await confirmDialog({
            title: "Yedekten Geri Yükle",
            message: `"${fname}" yedeğinden geri yüklemek istiyor musunuz?\nMevcut veritabanının güvenlik yedeği önce otomatik alınır.`,
            confirmText: "Geri Yükle",
            danger: false,
          }))) return;
          try {
            await api(`/api/backups/${encodeURIComponent(fname)}/restore`, { method: "POST" });
            toast("Veritabanı yedekten geri yüklendi", "ok");
            loadBackups(); loadMemory(); loadTodos(); loadPersonas();
          } catch (e) { toast(e.message, "err"); }
        };
      });
      box.querySelectorAll("[data-del-backup]").forEach((btn) => {
        btn.onclick = async () => {
          const fname = btn.dataset.delBackup;
          if (!(await confirmDialog({
            title: "Yedeği Sil",
            message: `"${fname}" yedek dosyasını kalıcı olarak silmek istiyor musunuz?`,
            confirmText: "Sil",
          }))) return;
          try {
            await api(`/api/backups/${encodeURIComponent(fname)}`, { method: "DELETE" });
            toast("Yedek silindi", "ok");
            loadBackups();
          } catch (e) { toast(e.message, "err"); }
        };
      });
    } catch {}
  }

  const LIVE_IDLE_HTML = `
    <div class="live-empty-state">
      <span class="live-empty-icon"><svg class="ic"><use href="#ic-wave"/></svg></span>
      <div>
        <div class="live-empty-title">Kayıt başladığında konuşmacılar ve metinler burada canlı akacak</div>
        <div class="small dim">Kayıt sırasında önemli anları yukarıdaki kutudan veya <code>Ctrl+Shift+B</code> ile işaretleyebilirsiniz.</div>
      </div>
    </div>`;

  async function checkTeamsStatus() {
    const pill = $("teamsStatusBox");
    if (!pill) return;
    const setBadge = (text, tone, tip) => {
      pill.textContent = text;
      pill.classList.remove("ok", "warn");
      if (tone) pill.classList.add(tone);
      pill.title = tip;
    };
    try {
      const s = await api("/api/teams/status");
      if (s.available && s.captions_active) {
        setBadge("Teams Altyazı Aktif", "ok", s.window ? `Aktif pencere: ${s.window}` : "Teams Canlı Altyazı / RTT hazır");
      } else if (s.available) {
        setBadge("Teams Altyazı Bekleniyor", "warn", "Toplantıda Canlı Altyazı / RTT açıldığında otomatik bağlanır");
      } else {
        setBadge("Teams Kapalı", "", "Teams toplantısı açık değilse 'Yalnızca Ses' modunu seçebilirsiniz");
      }
    } catch {
      setBadge("Teams Kontrol Edilemedi", "", "Teams durumu kontrol edilemedi");
    }
  }

  async function refreshParticipantsPool() {
    try {
      const data = await api("/api/personas");
      state.personasCache = data.personas || [];
    } catch {
      state.personasCache = [];
    }
    const dl = $("personaDatalist");
    if (dl) {
      dl.innerHTML = allParticipantCandidates().map((n) => `<option value="${esc(n)}"></option>`).join("");
    }
    renderParticipantsPicker();
  }

  function allParticipantCandidates() {
    const names = [];
    for (const p of state.personasCache) {
      if (p.full_name && !names.includes(p.full_name)) names.push(p.full_name);
    }
    for (const n of state.extraParticipants) {
      if (n && !names.includes(n)) names.push(n);
    }
    return names;
  }

  function renderParticipantsPicker() {
    const box = $("participantsChips");
    if (!box) return;
    const selected = Array.from(state.selectedParticipants);
    const frequent = [...(state.personasCache || [])]
      .sort((a, b) =>
        ((b.note_count || 0) + (b.decision_count || 0) + (b.open_todo_count || 0))
        - ((a.note_count || 0) + (a.decision_count || 0) + (a.open_todo_count || 0))
      )
      .map((p) => p.full_name)
      .filter((n) => n && !state.selectedParticipants.has(n))
      .slice(0, 5);

    const selectedHtml = selected.map((name) =>
      `<span class="chip active">${ic("check")} ${esc(name)} <button type="button" class="chip-del" data-rm-part="${esc(name)}" title="Çıkar">×</button></span>`
    ).join("");
    const quickHtml = frequent.length
      ? `<span class="small dim" style="margin-left:4px;">Sık görüşülenler:</span>` +
        frequent.map((name) =>
          `<span class="chip clickable" data-quick-part="${esc(name)}" title="Toplantıya ekle">${ic("plus")} ${esc(name)}</span>`
        ).join("")
      : "";

    box.innerHTML = (selectedHtml || quickHtml)
      ? `${selectedHtml}${quickHtml}`
      : `<span class="small dim">Katılımcı seçilmedi (opsiyonel)</span>`;

    box.querySelectorAll("[data-rm-part]").forEach((btn) => {
      btn.onclick = () => {
        if (state.sessionState === "recording") return;
        state.selectedParticipants.delete(btn.dataset.rmPart);
        renderParticipantsPicker();
      };
    });
    box.querySelectorAll("[data-quick-part]").forEach((el) => {
      el.onclick = () => {
        if (state.sessionState === "recording") return;
        state.selectedParticipants.add(el.dataset.quickPart);
        renderParticipantsPicker();
      };
    });
  }

  async function loadDevices() {
    try {
      const d = await api("/api/audio/devices");
      state.devices = d;
      const micOpts = `<option value="">Windows Varsayılan Mikrofon</option>` +
        (d.mics || []).map((m) => `<option value="${esc(m.name)}">${esc(m.name)}${m.is_default ? " (Varsayılan)" : ""}</option>`).join("");
      const loopOpts = `<option value="">Windows Varsayılan Çıkış</option>` +
        (d.loopbacks || []).map((m) => `<option value="${esc(m.name)}">${esc(m.name)}${m.is_default ? " (Varsayılan)" : ""}</option>`).join("");

      for (const id of ["quickMicSelect", "cfgAudioMic"]) {
        $(id).innerHTML = micOpts;
        $(id).value = (d.selected && d.selected.mic) || "";
      }
      for (const id of ["quickLoopSelect", "cfgAudioLoop"]) {
        $(id).innerHTML = loopOpts;
        $(id).value = (d.selected && d.selected.loopback) || "";
      }
    } catch (e) {
      toast(`Ses cihazları alınamadı: ${e.message}`, "err");
    }
  }

  // ============================================================ WebSocket VU Meter
  function connectWs() {
    if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/audio-levels`);
    state.ws = ws;
    ws.onmessage = (ev) => {
      try {
        const d = JSON.parse(ev.data);
        if (d.event === "shutdown") {
          state.shuttingDown = true;
          try { ws.close(); } catch {}
          window.close();
          // Normal tarayıcı sekmesinde window.close engellenirse temiz kapanış ekranı göster
          setTimeout(() => {
            document.body.innerHTML = `
              <div style="min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;text-align:center;">
                <div class="card" style="max-width:420px;padding:28px;">
                  <div style="font-size:18px;font-weight:700;margin-bottom:8px;">KâTip Kapatıldı</div>
                  <div class="small muted">Arka plan servisi durduruldu. Bu sekmeyi güvenle kapatabilirsiniz.</div>
                </div>
              </div>`;
          }, 200);
          return;
        }
        const micPct = Math.round((d.mic || 0) * 100);
        const loopPct = Math.round((d.loopback || 0) * 100);
        $("vuMicBar").style.width = `${micPct}%`;
        $("vuMicVal").textContent = `${micPct}%`;
        $("vuLoopBar").style.width = `${loopPct}%`;
        $("vuLoopVal").textContent = `${loopPct}%`;
        if ($("vuMicMiniBar")) $("vuMicMiniBar").style.width = `${micPct}%`;
        if ($("vuMicMiniVal")) $("vuMicMiniVal").textContent = `${micPct}%`;
        if ($("vuLoopMiniBar")) $("vuLoopMiniBar").style.width = `${loopPct}%`;
        if ($("vuLoopMiniVal")) $("vuLoopMiniVal").textContent = `${loopPct}%`;
        // Canlı waveform çubuklarını ses seviyesine göre hareketlendir
        const bars = document.querySelectorAll("#waveBars span");
        const energy = Math.max(d.mic || 0, d.loopback || 0);
        const idleHeights = [10, 16, 24, 14, 30, 20, 28, 14, 22, 15, 10];
        bars.forEach((bar, idx) => {
          const factor = Math.sin((Date.now() / 160) + idx * 0.8) * 0.5 + 0.5;
          const h = d.state === "recording"
            ? Math.max(7, Math.round(7 + (energy * 28 + 6) * (0.35 + factor * 0.65)))
            : (idleHeights[idx % idleHeights.length] || 12);
          bar.style.height = `${Math.min(36, h)}px`;
        });
        if (d.state === "recording") {
          $("timerDisplay").textContent = fmtTime(d.elapsed);
          // WebSocket üzerinden anlık canlı transkript güncellemesi (~150-300 ms)
          if (Array.isArray(d.live_entries)) {
            renderLiveEntries(d.live_entries, "", !d.paused);
            if (typeof d.segment_count === "number" && !d.paused && state.captureMode === "teams_rtt") {
              $("recMetaInfo").textContent = `Canlı kayıt sürüyor · Teams satırları: ${d.segment_count}`;
            }
          }
          // Mikrofon mute (sessizlik) tespiti — yalnızca sesli modlarda ve duraklatılmamışken
          const usesAudio = state.captureMode === "teams_hybrid" || state.captureMode === "audio_only";
          if (usesAudio && !d.paused) {
            if ((d.mic || 0) < 0.005) {
              if (!state.micSilentSince) state.micSilentSince = Date.now();
              if (!state.muteAlertDismissed && (Date.now() - state.micSilentSince) >= 25000) {
                $("micMuteAlert")?.classList.remove("hidden");
              }
            } else {
              state.micSilentSince = 0;
              state.muteAlertDismissed = false;
              $("micMuteAlert")?.classList.add("hidden");
            }
          }
        } else {
          state.micSilentSince = 0;
          state.muteAlertDismissed = false;
          $("micMuteAlert")?.classList.add("hidden");
        }
      } catch {}
    };
    ws.onclose = () => {
      state.ws = null;
      if (!state.shuttingDown) setTimeout(connectWs, 2500);
    };
  }

  // ============================================================ Recording & Session Status
  async function pollStatus() {
    try {
      const st = await api("/api/recording/status");
      applyStatus(st);
    } catch {}
  }

  function applyStatus(st) {
    state.sessionState = st.state;
    const dot = $("brandDot");
    dot.classList.toggle("rec", st.state === "recording");

    // Draft recovery banner
    const banner = $("draftRecoveryBanner");
    if (st.state === "idle" && st.pending_draft) {
      const d = st.pending_draft;
      $("draftRecoveryInfo").textContent =
        `${fmtDate(d.started_at)} · ${d.segment_count} metin parçası${d.has_report ? " · İnceleme raporu hazır" : ""}`;
      banner.classList.remove("hidden");
    } else {
      banner.classList.add("hidden");
    }

    // Paneller
    const isIdle = st.state === "idle";
    const isRec = st.state === "recording";
    const isProc = st.state === "transcribing" || st.state === "analyzing";
    const isReview = st.state === "review";

    $("recordingCard").classList.toggle("hidden", isProc || isReview);
    $("processingCard").classList.toggle("hidden", !isProc);
    $("reviewSection").classList.toggle("hidden", !isReview);

    if (isIdle || isRec) {
      if (isRec && st.capture_mode && st.capture_mode !== state.captureMode) {
        setCaptureMode(st.capture_mode);
      }
      const usesAudio = state.captureMode === "teams_hybrid" || state.captureMode === "audio_only";
      const isPaused = isRec && Boolean(st.paused);
      state.isPaused = isPaused;
      $("studioHero").classList.toggle("is-recording", isRec && !isPaused);
      $("studioHero").classList.toggle("is-paused", isPaused);
      $("captureModeToggle")?.classList.toggle("is-locked", isRec);
      $("btnStartRec").classList.toggle("hidden", !isIdle);
      $("btnPauseRec").classList.toggle("hidden", !isRec);
      $("btnStopRec").classList.toggle("hidden", !isRec);
      $("btnReconnectAudio").classList.toggle("hidden", !(isRec && usesAudio));
      if (isRec) {
        $("pauseRecLabel").textContent = isPaused ? "Devam Et" : "Duraklat";
        $("pauseRecIcon").innerHTML = `<use href="#ic-${isPaused ? "play" : "pause"}"/>`;
      }
      $("btnFeedTabPaste").disabled = isRec;
      $("bookmarkNoteInput").disabled = !isRec;
      $("btnAddBookmark").disabled = !isRec;
      $("quickMicSelect").disabled = isRec;
      $("quickLoopSelect").disabled = isRec;
      $("participantsBox").classList.toggle("hidden", isRec || state.captureMode !== "audio_only");
      if (isIdle) {
        $("timerDisplay").textContent = "00:00:00";
        $("recMetaInfo").textContent = "Kayıt için hazır";
        $("liveTailBox").classList.remove("is-live-tall");
        $("liveTailBox").innerHTML = LIVE_IDLE_HTML;
        $("bookmarksList").innerHTML = "";
        $("recWarnings").classList.add("hidden");
      }
      if (isRec) {
        if (state.studioFeedTab !== "live") setStudioFeedTab("live");
        $("liveTailBox").classList.add("is-live-tall");
        $("timerDisplay").textContent = fmtTime(st.elapsed);
        $("recMetaInfo").textContent = isPaused
          ? "Kayıt duraklatıldı — devam etmek için 'Devam Et'e tıklayın"
          : (st.capture_mode === "teams_rtt"
              ? `Canlı kayıt sürüyor · Teams satırları: ${st.segment_count}`
              : `Canlı kayıt sürüyor · İşlenen parça: ${st.segment_count} · Kuyrukta: ${st.pending_chunks}`);
        renderLiveEntries(st.live_entries || [], st.live_tail || (st.capture_mode === "teams_rtt"
          ? "Teams RTT / Canlı Altyazı metni bekleniyor..."
          : "Konuşma bekleniyor..."), !isPaused);
        renderBookmarks(st.bookmarks || []);
        const w = $("recWarnings");
        if (st.warnings && st.warnings.length) {
          w.textContent = st.warnings.join(" | ");
          w.classList.remove("hidden");
        } else {
          w.classList.add("hidden");
        }
      }
    }

    if (isProc) {
      const isTrans = st.state === "transcribing";
      const rem = Number(st.pending_chunks || 0);
      const tot = Number(st.pending_total || 0);
      $("processingTitle").textContent = isTrans
        ? (tot > 0 ? `Kalan ses parçaları metne çevriliyor (${rem} / ${tot})` : "Kalan ses parçaları metne çevriliyor...")
        : "LLM yapısal analiz raporu hazırlıyor...";
      const done = tot > 0 ? Math.max(0, tot - rem) : 0;
      const pct = tot > 0 ? Math.min(100, Math.round((done / tot) * 100)) : 0;
      $("processingSub").textContent = isTrans && tot > 0
        ? `${st.progress || "Paralel Whisper işliyor"} · %${pct} tamamlandı (${done}/${tot}).`
        : (st.progress || "Lütfen pencereyi kapatmayın.");
      const pWrap = $("processingProgressWrap");
      const pBar = $("processingProgressBar");
      if (pWrap && pBar) {
        pWrap.classList.toggle("hidden", !(isTrans && tot > 0));
        pBar.style.width = `${pct}%`;
      }
      const skipBtn = $("btnSkipSttToRtt");
      if (skipBtn) {
        skipBtn.classList.toggle("hidden", !st.can_skip_to_rtt);
        if (st.can_skip_to_rtt) skipBtn.disabled = false;
      }
    }

    if (isReview) {
      if (st.error) {
        $("reviewErrorBanner").classList.remove("hidden");
        $("reviewErrorMsg").textContent = st.error;
      } else {
        $("reviewErrorBanner").classList.add("hidden");
      }
      if (state.reportLoadedForUuid !== st.meeting_uuid || !state.report) {
        state.reportLoadedForUuid = st.meeting_uuid;
        state.report = JSON.parse(JSON.stringify(st.report || {}));
        state.report.meeting_type = st.meeting_type || "GENERAL";
        state.detectedSpeakers = st.detected_speakers || [];
        state.speakerMapping = st.speaker_mapping || {};
        renderReviewReport(st.transcript || "");
      }
    } else {
      state.reportLoadedForUuid = null;
      state.report = null;
    }
  }

  function renderBookmarks(list) {
    $("bookmarksList").innerHTML = list.map((b) =>
      `<span class="chip">${ic("bookmark")} ${fmtTime(b.offset_seconds)} ${esc(b.note || "")}</span>`
    ).join("");
  }

  // ============================================================ Review Report (Human-in-the-Loop)
  function scheduleDraftSave() {
    clearTimeout(state.draftSaveTimer);
    state.draftSaveTimer = setTimeout(() => {
      if (state.sessionState === "review" && state.report) {
        api("/api/meetings/draft/report", { method: "PUT", body: { report: state.report } }).catch(() => {});
      }
    }, 600);
  }

  function renderRichSummaryHtml(text) {
    const lines = String(text || "").split(/\r?\n/);
    const out = [];
    let inUl = false;
    for (const raw of lines) {
      const line = raw.trim();
      if (!line) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        continue;
      }
      if (line.startsWith("### ") || line.startsWith("## ")) {
        if (inUl) { out.push("</ul>"); inUl = false; }
        out.push(`<h4>${esc(line.replace(/^#+\s*/, ""))}</h4>`);
      } else if (line.startsWith("- ") || line.startsWith("* ")) {
        if (!inUl) { out.push("<ul>"); inUl = true; }
        out.push(`<li>${esc(line.slice(2).trim())}</li>`);
      } else {
        if (inUl) { out.push("</ul>"); inUl = false; }
        out.push(`<p>${esc(line)}</p>`);
      }
    }
    if (inUl) out.push("</ul>");
    return `<div class="summary-rich">${out.join("")}</div>`;
  }

  function renderReviewReport(transcript) {
    const r = state.report;
    $("reviewTitleInput").value = r.title || "";
    $("reviewSummaryInput").value = r.summary || "";
    $("reviewTranscriptBox").textContent = transcript || "(Transkript boş)";
    const curType = r.meeting_type === "DAILY" ? "DAILY" : "GENERAL";
    $("reviewTypeToggle")?.querySelectorAll("button").forEach((b) => {
      b.classList.toggle("active", b.dataset.rtype === curType);
    });
    $("btnReviewReanalyzeType")?.classList.add("hidden");
    renderReviewDailyLogs();
    renderReviewTags();
    renderReviewDecisions();
    renderReviewOpenIssues();
    renderReviewReferences();
    renderReviewTodos();
    renderSpeakerMappingBar();
  }

  function renderReviewDailyLogs() {
    const wrap = $("reviewDailyWrap");
    const box = $("reviewDailyList");
    if (!wrap || !box) return;
    const list = state.report.daily_logs || (state.report.daily_logs = []);
    const show = state.report.meeting_type === "DAILY" || list.length > 0;
    wrap.classList.toggle("hidden", !show);
    if (!show) return;
    if (!list.length) {
      box.innerHTML = `<div class="small dim">Daily kişi kaydı yok. "+ Kişi Ekle" ile ekleyebilirsiniz.</div>`;
      return;
    }
    box.innerHTML = list.map((dl, i) => `
      <div class="editable-row">
        <div class="fields" style="grid-template-columns: 1fr 1.4fr 1.4fr 1.2fr 1fr;">
          <input type="text" list="personaDatalist" data-k="person_name" data-i="${i}" value="${esc(dl.person_name)}" placeholder="Ekip üyesi *" />
          <input type="text" data-k="completed_work" data-i="${i}" value="${esc(dl.completed_work)}" placeholder="Tamamlanan iş" />
          <input type="text" data-k="new_or_ongoing_work" data-i="${i}" value="${esc(dl.new_or_ongoing_work)}" placeholder="Devam eden iş" />
          <input type="text" data-k="planned_work" data-i="${i}" value="${esc(dl.planned_work)}" placeholder="Planlanan iş" />
          <input type="text" data-k="blockers" data-i="${i}" value="${esc(dl.blockers)}" placeholder="Bloker (varsa)" />
        </div>
        <button class="icon-del" data-del="${i}" title="Sil">${ic("x")}</button>
      </div>`).join("");
    box.querySelectorAll("input").forEach((inp) => {
      inp.oninput = () => { list[+inp.dataset.i][inp.dataset.k] = inp.value; scheduleDraftSave(); };
    });
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = () => { list.splice(+b.dataset.del, 1); renderReviewDailyLogs(); scheduleDraftSave(); };
    });
  }

  function renderReviewOpenIssues() {
    const list = state.report.open_issues || (state.report.open_issues = []);
    const box = $("reviewOpenIssuesList");
    if (!box) return;
    if (!list.length) { box.innerHTML = `<div class="small dim">Açık kalan konu yok.</div>`; return; }
    box.innerHTML = list.map((oi, i) => `
      <div class="editable-row">
        <div class="fields">
          <input type="text" data-k="issue_text" data-i="${i}" value="${esc(oi.issue_text)}" placeholder="Açık kalan konu veya risk..." />
          <input type="text" class="small muted" data-k="owner_or_waiting_on" data-i="${i}" value="${esc(oi.owner_or_waiting_on)}" placeholder="Kimden / hangi ekipten bekleniyor (opsiyonel)" />
        </div>
        <button class="icon-del" data-del="${i}" title="Sil">${ic("x")}</button>
      </div>`).join("");
    box.querySelectorAll("input").forEach((inp) => {
      inp.oninput = () => { list[+inp.dataset.i][inp.dataset.k] = inp.value; scheduleDraftSave(); };
    });
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = () => { list.splice(+b.dataset.del, 1); renderReviewOpenIssues(); scheduleDraftSave(); };
    });
  }

  function renderSpeakerMappingBar() {
    const card = $("speakerMappingCard");
    const rows = $("speakerMappingRows");
    const dl = $("personaDatalist");
    if (!card || !rows) return;
    const labels = Array.from(new Set([...(state.detectedSpeakers || []), ...Object.keys(state.speakerMapping || {})]));
    if (!labels.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const options = allParticipantCandidates();
    dl.innerHTML = options.map((n) => `<option value="${esc(n)}"></option>`).join("");
    rows.innerHTML = labels.map((lbl) => `
      <label class="field">
        <span>${esc(lbl)} →</span>
        <input type="text" list="personaDatalist" data-map-spk="${esc(lbl)}" value="${esc(state.speakerMapping[lbl] || "")}" placeholder="Kişi adı seçin veya yazın" />
      </label>`).join("");
  }

  function renderReviewTags() {
    const tags = state.report.tags || [];
    $("reviewTagsChips").innerHTML = tags.map((t, i) =>
      `<span class="chip">#${esc(t)} <button class="chip-del" data-del-tag="${i}" title="Sil">×</button></span>`
    ).join("");
    $("reviewTagsChips").querySelectorAll("[data-del-tag]").forEach((b) => {
      b.onclick = () => { state.report.tags.splice(+b.dataset.delTag, 1); renderReviewTags(); scheduleDraftSave(); };
    });
  }

  function renderReviewDecisions() {
    const list = state.report.decisions || (state.report.decisions = []);
    const box = $("reviewDecisionsList");
    if (!list.length) { box.innerHTML = `<div class="small dim">Karar yok.</div>`; return; }
    box.innerHTML = list.map((d, i) => `
      <div class="editable-row">
        <div class="fields">
          <input type="text" data-k="decision_text" data-i="${i}" value="${esc(d.decision_text)}" placeholder="Alınan karar..." />
          <input type="text" class="small muted" data-k="related_person" data-i="${i}" value="${esc(d.related_person)}" placeholder="İlgili kişi (opsiyonel)" />
        </div>
        <button class="icon-del" data-del="${i}" title="Sil">${ic("x")}</button>
      </div>`).join("");
    box.querySelectorAll("input").forEach((inp) => {
      inp.oninput = () => { list[+inp.dataset.i][inp.dataset.k] = inp.value; scheduleDraftSave(); };
    });
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = () => { list.splice(+b.dataset.del, 1); renderReviewDecisions(); scheduleDraftSave(); };
    });
  }

  function renderReviewReferences() {
    const list = state.report.references || (state.report.references = []);
    const box = $("reviewReferencesList");
    if (!list.length) { box.innerHTML = `<div class="small dim">Referans yok.</div>`; return; }
    box.innerHTML = list.map((ref, i) => `
      <div class="editable-row">
        <div class="fields"><input type="text" data-i="${i}" value="${esc(ref)}" placeholder="Sistem, doküman, ekip..." /></div>
        <button class="icon-del" data-del="${i}" title="Sil">${ic("x")}</button>
      </div>`).join("");
    box.querySelectorAll("input").forEach((inp) => {
      inp.oninput = () => { list[+inp.dataset.i] = inp.value; scheduleDraftSave(); };
    });
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = () => { list.splice(+b.dataset.del, 1); renderReviewReferences(); scheduleDraftSave(); };
    });
  }

  function renderReviewTodos() {
    const list = state.report.todos || (state.report.todos = []);
    const box = $("reviewTodosList");
    if (!list.length) { box.innerHTML = `<div class="small dim">Aksiyon yok.</div>`; return; }
    box.innerHTML = list.map((t, i) => `
      <div class="editable-row">
        <div class="fields" style="grid-template-columns: 2fr 2fr 1.1fr 96px 132px;">
          <input type="text" data-k="title" data-i="${i}" value="${esc(t.title)}" placeholder="Aksiyon başlığı" />
          <input type="text" data-k="context" data-i="${i}" value="${esc(t.context)}" placeholder="Bağlam" />
          <input type="text" list="personaDatalist" data-k="owner_name" data-i="${i}" value="${esc(t.owner_name)}" placeholder="Sorumlu" />
          <select class="prio-select" data-k="priority" data-i="${i}" title="Öncelik">
            <option value="Yüksek" ${t.priority === "Yüksek" ? "selected" : ""}>Yüksek</option>
            <option value="Orta" ${(!t.priority || t.priority === "Orta") ? "selected" : ""}>Orta</option>
            <option value="Düşük" ${t.priority === "Düşük" ? "selected" : ""}>Düşük</option>
          </select>
          <input type="date" class="due-input" data-k="due_date" data-i="${i}" value="${esc(t.due_date || "")}" title="Termin tarihi" />
        </div>
        <button class="icon-del" data-del="${i}" title="Sil">${ic("x")}</button>
      </div>`).join("");
    box.querySelectorAll("input, select").forEach((inp) => {
      inp.oninput = inp.onchange = () => { list[+inp.dataset.i][inp.dataset.k] = inp.value; scheduleDraftSave(); };
    });
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = () => { list.splice(+b.dataset.del, 1); renderReviewTodos(); scheduleDraftSave(); };
    });
  }

  async function refreshTodosAndActiveMeeting() {
    const tasks = [loadTodos(), loadMemory()];
    if (state.selectedMeetingId) tasks.push(loadMeetingDetail(state.selectedMeetingId));
    await Promise.all(tasks);
  }

  function renderTodoCardList(box, items, opts = {}) {
    const { showCheckbox = false, showMeetingLink = false, cardBg = "", emptyHtml = "" } = opts;
    if (!items.length) {
      box.innerHTML = emptyHtml || `<div class="small dim">Aksiyon bulunamadı.</div>`;
      return;
    }
    box.innerHTML = items.map((t) => {
      const overdue = isOverdue(t.due_date, t.status);
      return `
        <div class="todo-item ${t.status === "CLOSED" ? "closed" : ""}" data-todo-card="${t.id}" ${cardBg ? `style="background:${cardBg};"` : ""}>
          <div class="todo-row-main">
            ${showCheckbox ? `<input type="checkbox" class="todo-chk" data-id="${t.id}" />` : ""}
            <input type="text" class="todo-inline-title" data-f="title" value="${esc(t.title)}" placeholder="Aksiyon başlığı *" title="${esc(t.context || "Başlığı düzenlemek için tıklayın")}" />
            <input type="text" list="personaDatalist" class="owner-input" data-f="owner_name" value="${esc(t.owner_name || "")}" placeholder="Sorumlu..." title="Atanan kişi" />
            <select class="prio-select" data-f="priority" title="Öncelik">
              <option value="Yüksek" ${t.priority === "Yüksek" ? "selected" : ""}>Yüksek</option>
              <option value="Orta" ${(!t.priority || t.priority === "Orta") ? "selected" : ""}>Orta</option>
              <option value="Düşük" ${t.priority === "Düşük" ? "selected" : ""}>Düşük</option>
            </select>
            <input type="date" class="due-input" data-f="due_date" value="${esc(t.due_date || "")}" title="Termin tarihi" />
            ${overdue ? `<span class="pill danger" title="Termin tarihi geçti">Gecikmiş</span>` : ""}
            ${t.ado_exported_at ? `<span class="pill ok" title="ADO CSV dışa aktarıldı: ${esc(fmtDate(t.ado_exported_at))}">${ic("check")} CSV</span>` : ""}
            <button type="button" class="btn btn-xs btn-ghost" data-toggle-ctx="${t.id}" title="İçerik açıklamasını göster / düzenle">${ic("doc")}</button>
            <button type="button" class="btn btn-xs btn-primary" data-save-todo="${t.id}" title="Değişiklikleri kaydet">${ic("save")} Kaydet</button>
            <button type="button" class="btn btn-xs ${t.status === "OPEN" ? "btn-success" : ""}" data-toggle-todo="${t.id}" data-next="${t.status === "OPEN" ? "CLOSED" : "OPEN"}">
              ${ic(t.status === "OPEN" ? "check" : "refresh")} ${t.status === "OPEN" ? "Kapat" : "Aç"}
            </button>
            <button type="button" class="icon-del" data-del-todo="${t.id}" title="Sil">${ic("trash")}</button>
          </div>
          <div class="todo-ctx-drawer hidden" data-ctx-box="${t.id}">
            <input type="text" class="todo-inline-ctx" style="flex:1;" data-f="context" value="${esc(t.context || "")}" placeholder="İçerik / bağlam açıklaması ekle..." />
            ${showMeetingLink && t.meeting_id && t.meeting_title
              ? `<a class="meeting-link" data-jump-meeting="${t.meeting_id}" title="Toplantı detayına git">${ic("doc")} ${esc(t.meeting_title)} →</a>`
              : ""}
          </div>
        </div>`;
    }).join("");

    if (showCheckbox) {
      box.querySelectorAll(".todo-chk").forEach((c) => {
        c.onchange = () => {
          if (c.checked) state.selectedTodoIds.add(+c.dataset.id);
          else state.selectedTodoIds.delete(+c.dataset.id);
        };
      });
    }

    const saveRow = async (card) => {
      const tid = +card.dataset.todoCard;
      const title = card.querySelector('[data-f="title"]').value.trim();
      if (!title) return toast("Aksiyon başlığı boş olamaz", "err");
      try {
        await api(`/api/todos/${tid}`, {
          method: "PATCH",
          body: {
            title,
            context: card.querySelector('[data-f="context"]').value.trim(),
            owner_name: card.querySelector('[data-f="owner_name"]').value.trim(),
            priority: card.querySelector('[data-f="priority"]').value,
            due_date: card.querySelector('[data-f="due_date"]').value,
          },
        });
        card.classList.remove("is-dirty");
        toast("Aksiyon kaydedildi", "ok");
        await refreshTodosAndActiveMeeting();
      } catch (e) { toast(e.message, "err"); }
    };

    box.querySelectorAll("[data-todo-card]").forEach((card) => {
      card.querySelectorAll("[data-f]").forEach((el) => {
        const markDirty = () => card.classList.add("is-dirty");
        el.oninput = markDirty;
        el.onchange = markDirty;
        if (el.tagName === "INPUT" && el.type === "text") {
          el.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); saveRow(card); } };
        }
      });
    });

    box.querySelectorAll("[data-toggle-ctx]").forEach((b) => {
      b.onclick = () => {
        const drawer = box.querySelector(`[data-ctx-box="${b.dataset.toggleCtx}"]`);
        if (drawer) {
          const hidden = drawer.classList.toggle("hidden");
          if (!hidden) drawer.querySelector("input")?.focus();
        }
      };
    });
    box.querySelectorAll("[data-save-todo]").forEach((b) => {
      b.onclick = () => {
        const card = b.closest("[data-todo-card]");
        if (card) saveRow(card);
      };
    });
    box.querySelectorAll("[data-toggle-todo]").forEach((b) => {
      b.onclick = async () => {
        await api(`/api/todos/${b.dataset.toggleTodo}`, { method: "PATCH", body: { status: b.dataset.next } });
        refreshTodosAndActiveMeeting();
      };
    });
    box.querySelectorAll("[data-del-todo]").forEach((b) => {
      b.onclick = async () => {
        if (!(await confirmDialog({
          title: "Aksiyonu Sil",
          message: "Bu aksiyonu kalıcı olarak silmek istiyor musunuz?",
          confirmText: "Sil",
        }))) return;
        await api(`/api/todos/${b.dataset.delTodo}`, { method: "DELETE" });
        refreshTodosAndActiveMeeting();
      };
    });
    if (showMeetingLink) {
      box.querySelectorAll("[data-jump-meeting]").forEach((el) => {
        el.onclick = () => jumpToMeeting(+el.dataset.jumpMeeting);
      });
    }
  }

  // ============================================================ Todos & ADO CSV
  async function loadTodos() {
    const params = new URLSearchParams();
    const status = $("todoStatusFilter").value;
    const owner = $("todoOwnerFilter")?.value || "";
    const adoState = $("todoAdoFilter")?.value || "";
    const priority = $("todoPriorityFilter")?.value || "";
    const q = ($("memorySearchInput")?.value || "").trim();
    if (status) params.set("status", status);
    if (owner) params.set("owner", owner);
    if (adoState) params.set("ado_state", adoState);
    if (priority) params.set("priority", priority);
    if (q) params.set("q", q);

    const [data] = await Promise.all([
      api(`/api/todos?${params.toString()}`),
      refreshParticipantsPool(),
    ]);
    state.todos = data.todos || [];
    const facets = data.facets || {};
    $("statOpenTodos").textContent = facets.open ?? 0;
    $("statClosedTodos").textContent = facets.closed ?? 0;
    $("statExportedTodos").textContent = facets.exported ?? 0;

    // Üst sekme rozeti: arama/filtre aktifse eşleşen sayıyı, değilse toplam açık sayıyı göster
    const navBadge = $("navOpenTodosBadge");
    if (navBadge) navBadge.textContent = String((q || owner || adoState) ? state.todos.length : (facets.open ?? 0));

    // Sorumlu filtresi seçeneklerini canlı doldur (seçili değeri koruyarak)
    const ownerSel = $("todoOwnerFilter");
    if (ownerSel) {
      const prevOwner = ownerSel.value;
      const ownerOpts = (facets.owners || []).map((o) =>
        `<option value="${esc(o.name)}">${esc(o.name)} (${o.count})</option>`
      ).join("");
      ownerSel.innerHTML =
        `<option value="">Sorumlu: Tümü</option>` +
        `<option value="__unassigned__">Atanmamış (${facets.unassigned ?? 0})</option>` +
        ownerOpts;
      ownerSel.value = prevOwner;
    }

    updateMemoryClearBtn();
    state.selectedTodoIds.clear();
    $("todoSelectAll").checked = false;
    $("todoCountLabel").textContent = q
      ? `"${q}" için ${state.todos.length} aksiyon`
      : `${state.todos.length} aksiyon`;
    const box = $("todosList");
    const emptyMsg = q
      ? emptyStateHtml("search", "Eşleşen aksiyon yok", `"${q}" ve seçili filtreler için aksiyon bulunamadı.`)
      : emptyStateHtml("inbox", "Aksiyon bulunamadı", "Toplantı analizlerinden veya manuel eklediğiniz aksiyonlar burada listelenir.");
    renderTodoCardList(box, state.todos, { showCheckbox: true, showMeetingLink: true, emptyHtml: emptyMsg });
  }

  function adoModalPayload() {
    const ids = state.adoOverrideIds ? state.adoOverrideIds : Array.from(state.selectedTodoIds);
    return {
      ids,
      status: ids.length ? null : ($("todoStatusFilter").value || "OPEN"),
      area_path: $("adoAreaInput").value,
      iteration_path: $("adoIterationInput").value,
      default_tags: $("adoTagsInput").value,
      include_meeting_tags: $("adoIncludeMeetingTags").checked,
      include_assigned_to: $("adoIncludeAssigned").checked,
      only_not_exported: $("adoOnlyNotExported").checked,
      close_after_export: $("adoCloseAfterExport").checked,
      remember: $("adoRemember").checked,
    };
  }

  async function refreshAdoPreview() {
    const box = $("adoPreviewBox");
    try {
      const p = await api("/api/todos/ado-preview", { method: "POST", body: adoModalPayload() });
      if (!p.ok) {
        box.innerHTML = `<div class="small" style="color:#ff7b72;">${esc(p.error)} (${p.count} kayıt bulundu)</div>`;
        return;
      }
      if (!p.count) {
        box.innerHTML = `<div class="small muted">Bu seçimde dışa aktarılacak aksiyon yok.</div>`;
        return;
      }
      const rows = (p.sample || []).map((s) =>
        `<div class="small">• <strong>${esc(s.title)}</strong> <span class="dim">[${esc(s.tags)}]</span></div>`
      ).join("");
      box.innerHTML = `
        <div class="small" style="color:#56d364; margin-bottom:6px;">
          ✓ <strong>${p.count}</strong> adet <strong>${esc(p.work_item_type)}</strong> hazır
          · Area: <span class="mono">${esc(p.area_path)}</span> · Iteration: <span class="mono">${esc(p.iteration_path)}</span>
        </div>
        ${rows}
        ${p.count > 5 ? `<div class="small dim mt-8">... ve ${p.count - 5} kayıt daha</div>` : ""}`;
    } catch (e) {
      box.innerHTML = `<div class="small" style="color:#ff7b72;">${esc(e.message)}</div>`;
    }
  }

  function openAdoModal(overrideIds = null, scopeLabel = "") {
    state.adoOverrideIds = Array.isArray(overrideIds) && overrideIds.length ? overrideIds : null;
    const ado = (state.config && state.config.ado) || {};
    $("adoAreaInput").value = ado.area_path || "";
    $("adoIterationInput").value = ado.iteration_path || "";
    $("adoTagsInput").value = ado.default_tags ?? "MeetingAssistant";
    $("adoIncludeMeetingTags").checked = ado.include_meeting_tags !== false;
    $("adoIncludeAssigned").checked = !!ado.include_assigned_to;
    $("adoCloseAfterExport").checked = !!ado.close_after_export;
    if (state.adoOverrideIds) {
      $("adoScopeInfo").textContent = scopeLabel || `${state.adoOverrideIds.length} aksiyon (seçili toplantı)`;
    } else {
      const n = state.selectedTodoIds.size;
      $("adoScopeInfo").textContent = n ? `${n} seçili aksiyon` : "Filtredeki aksiyonlar (varsayılan: Açık)";
    }
    openModal("adoModal");
    refreshAdoPreview();
  }

  // ============================================================ Memory, Tree & Parquet
  async function loadMemory() {
    const params = new URLSearchParams();
    if ($("memorySearchInput").value.trim()) params.set("q", $("memorySearchInput").value.trim());
    if (state.selectedTag) params.set("tag", state.selectedTag);
    params.set("include_archived", $("memoryShowArchived").checked ? "true" : "false");

    const treeData = await api(`/api/meetings/tree?${params.toString()}`);

    // YIL / AY ağacı
    const panel = $("meetingTreePanel");
    const tree = treeData.tree || [];
    const totalCount = tree.reduce((acc, y) => acc + (y.count || 0), 0);
    const navM = $("navMeetingsCount");
    if (navM) navM.textContent = String(totalCount);
    const qVal = $("memorySearchInput").value.trim();
    const hasFilter = Boolean(qVal || state.selectedTag);
    updateMemoryClearBtn();
    const infoEl = $("memoryResultInfo");
    if (infoEl) {
      if (qVal) infoEl.textContent = `"${qVal}" için ${totalCount} toplantı bulundu`;
      else if (hasFilter) infoEl.textContent = `Filtre sonucu: ${totalCount} toplantı`;
      else infoEl.textContent = `Toplam ${totalCount} toplantı`;
    }
    if (!tree.length) {
      panel.innerHTML = qVal
        ? emptyStateHtml("search", "Eşleşen toplantı yok", `"${qVal}" araması için sonuç bulunamadı.`)
        : emptyStateHtml("folder", "Kayıtlı toplantı yok", "Toplantı kaydedin veya Parquet içe aktarın.");
      return;
    }

    // İlk açılışta yalnızca en güncel yıl ve en güncel ay açık gelir; arama/filtrede hepsi açılır
    if (!state.treeInitialized && tree.length) {
      state.treeInitialized = true;
      state.expandedYears.add(tree[0].year);
      if (tree[0].months && tree[0].months.length) {
        state.expandedMonths.add(tree[0].months[0].year_month);
      }
    }

    const forceExpand = Boolean(qVal || state.selectedTag);
    panel.innerHTML = tree.map((y) => {
      const yOpen = forceExpand || state.expandedYears.has(y.year);
      return `
      <div class="tree-year">
        <div class="tree-year-hdr" data-toggle-year="${esc(y.year)}">
          <span class="row" style="gap:6px;">
            <span class="small muted">${yOpen ? "▾" : "▸"}</span>
            ${ic("folder")} ${esc(y.year)} <span class="small muted">(${y.count})</span>
          </span>
          <button class="btn btn-xs btn-ghost" data-export-year="${esc(y.year)}" title="Bu yılı Parquet olarak arşivle">${ic("download")}</button>
        </div>
        ${yOpen ? y.months.map((m) => {
          const mOpen = forceExpand || state.expandedMonths.has(m.year_month);
          return `
          <div class="tree-month">
            <div class="tree-month-hdr" data-toggle-month="${esc(m.year_month)}">
              <span class="row" style="gap:6px;">
                <span class="small muted">${mOpen ? "▾" : "▸"}</span>
                ${ic("calendar")} ${esc(m.label)} (${m.meetings.length})
              </span>
              <button class="btn btn-xs btn-ghost" data-export-month="${esc(m.year_month)}" title="Bu ayı Parquet olarak arşivle">${ic("download")}</button>
            </div>
            ${mOpen ? m.meetings.map((mt) => `
              <div class="tree-meeting ${state.selectedMeetingId === mt.id ? "active" : ""}" data-mid="${mt.id}">
                <div class="row-between" style="gap:6px; flex-wrap:nowrap; align-items:flex-start;">
                  <div class="tree-meeting-title">${esc(mt.title)}</div>
                  ${mt.open_todo_count > 0 ? `<span class="pill warn" style="flex-shrink:0;" title="${mt.open_todo_count} açık aksiyon">${mt.open_todo_count} açık</span>` : ""}
                </div>
                ${mt.is_archived ? `<div class="row mt-8" style="gap:4px;"><span class="pill">Arşiv</span></div>` : ""}
              </div>`).join("") : ""}
          </div>`;
        }).join("") : ""}
      </div>`;
    }).join("");

    panel.querySelectorAll("[data-toggle-year]").forEach((el) => {
      el.onclick = () => {
        const y = el.dataset.toggleYear;
        if (state.expandedYears.has(y)) state.expandedYears.delete(y);
        else state.expandedYears.add(y);
        loadMemory();
      };
    });
    panel.querySelectorAll("[data-toggle-month]").forEach((el) => {
      el.onclick = () => {
        const ym = el.dataset.toggleMonth;
        if (state.expandedMonths.has(ym)) state.expandedMonths.delete(ym);
        else state.expandedMonths.add(ym);
        loadMemory();
      };
    });
    panel.querySelectorAll("[data-mid]").forEach((el) => {
      el.onclick = () => loadMeetingDetail(+el.dataset.mid);
    });
    panel.querySelectorAll("[data-export-year]").forEach((b) => {
      b.onclick = (e) => { e.stopPropagation(); openParquetExportModal("year", b.dataset.exportYear); };
    });
    panel.querySelectorAll("[data-export-month]").forEach((b) => {
      b.onclick = (e) => { e.stopPropagation(); openParquetExportModal("month", b.dataset.exportMonth); };
    });
  }

  async function loadMeetingDetail(mid) {
    state.selectedMeetingId = mid;
    document.querySelectorAll(".tree-meeting").forEach((el) => el.classList.toggle("active", +el.dataset.mid === mid));
    const [m] = await Promise.all([api(`/api/meetings/${mid}`), refreshParticipantsPool()]);
    const mtodos = m.todos || [];
    const openIds = mtodos.filter((t) => t.status === "OPEN").map((t) => t.id);
    const panel = $("meetingDetailPanel");
    panel.innerHTML = `
      <div class="card">
        <div class="row-between mb-12">
          <div>
            <h3 style="margin:0 0 4px;">${esc(m.title)}</h3>
            <div class="small muted">
              ${fmtDate(m.created_at)}
              ${m.meeting_type === "DAILY" ? ` · <span class="pill accent">Daily</span>` : ""}
              ${m.duration_seconds ? ` · Süre: ${fmtTime(m.duration_seconds)}` : ""}
              ${m.is_archived ? ` · <span class="pill warn">Arşivlendi</span>` : ""}
            </div>
          </div>
          <div class="row">
            <button class="btn btn-sm" id="btnDetailEditMeeting" title="Toplantı başlığını, etiketlerini ve özetini düzenle">${ic("edit")} Düzenle</button>
            <button class="btn btn-sm" id="btnDetailCopyMd" title="Outlook ve Teams'e yapıştırılabilir tutanak kopyala">${ic("copy")} E-posta / Teams</button>
            <button class="btn btn-xs" id="btnDetailDlMd" title="Markdown (.md) indir">${ic("download")} .md</button>
            <button class="btn btn-xs" id="btnDetailDlHtml" title="HTML (.html) indir">${ic("download")} .html</button>
            <button class="btn btn-sm btn-primary" id="btnDetailExportPq">${ic("download")} Parquet</button>
            <button class="btn btn-sm btn-danger" id="btnDetailDelete">${ic("trash")} Sil</button>
          </div>
        </div>
        <div class="card hidden mb-12" id="detailEditMeetingForm" style="background:var(--bg-input); padding:14px;">
          <div class="grid-2 mb-8">
            <label class="field">Toplantı Başlığı * <input type="text" id="detailEditTitle" value="${esc(m.title)}" /></label>
            <label class="field">Etiketler (virgülle) <input type="text" id="detailEditTags" value="${esc((m.tags || []).join(", "))}" /></label>
          </div>
          <label class="field mb-8">Genel Bakış &amp; Konuşulan Konular
            <textarea id="detailEditSummary" rows="6">${esc(m.summary || "")}</textarea>
          </label>
          <div class="row">
            <button class="btn btn-primary btn-sm" id="btnDetailSaveMeeting">${ic("save")} Değişiklikleri Kaydet</button>
            <button class="btn btn-ghost btn-sm" id="btnDetailCancelMeeting">İptal</button>
          </div>
        </div>
        ${(m.tags || []).length ? `<div class="chips mb-12">${m.tags.map((t) => `<span class="chip">#${esc(t)}</span>`).join("")}</div>` : ""}
        ${(m.daily_logs || []).length ? `
          <div class="mb-12">
            <div class="small muted mb-8" style="font-weight:600;">${ic("users")} Ekip Daily Durumu</div>
            ${m.daily_logs.map((dl) => `
              <div class="daily-card">
                <strong>${esc(dl.person_name)}</strong>
                <div class="daily-cols-4">
                  <div class="daily-col done"><div class="small dim mb-8">Tamamlanan</div>${esc(dl.completed_work || "—")}</div>
                  <div class="daily-col"><div class="small dim mb-8">Devam Eden</div>${esc(dl.new_or_ongoing_work || "—")}</div>
                  <div class="daily-col"><div class="small dim mb-8">Planlanan</div>${esc(dl.planned_work || "—")}</div>
                  ${dl.blockers ? `<div class="daily-col blocker"><div class="small mb-8" style="color:var(--danger); font-weight:600;">Bloker / Engel</div>${esc(dl.blockers)}</div>` : ""}
                </div>
              </div>`).join("")}
          </div>` : ""}
        ${m.summary ? `<div class="mb-12"><div class="small muted mb-8" style="font-weight:600;">Genel Bakış &amp; Konuşulan Konular</div>${renderRichSummaryHtml(m.summary)}</div>` : ""}
        ${(m.decisions || []).length ? `
          <div class="mb-12"><div class="small muted mb-8" style="font-weight:600;">Alınan Kararlar</div>
            <ul style="margin:0; padding-left:18px;">${m.decisions.map((d) => `<li>${esc(d.decision_text)}${d.related_person ? ` <span class="muted">(${esc(d.related_person)})</span>` : ""}</li>`).join("")}</ul>
          </div>` : ""}
        ${(m.open_issues || []).length ? `
          <div class="mb-12"><div class="small muted mb-8" style="font-weight:600; color:var(--warn);">Açık Kalan Konular &amp; Riskler</div>
            <ul style="margin:0; padding-left:18px;">${m.open_issues.map((oi) => `<li>${esc(oi.issue_text)}${oi.owner_or_waiting_on ? ` <span class="muted">(${esc(oi.owner_or_waiting_on)})</span>` : ""}</li>`).join("")}</ul>
          </div>` : ""}
        ${(m.references || []).length ? `
          <div class="mb-12"><div class="small muted mb-8" style="font-weight:600;">Referanslar</div>
            <div class="chips">${m.references.map((r) => `<span class="pill">${esc(r)}</span>`).join("")}</div>
          </div>` : ""}

        <!-- Etkileşimli Toplantı Aksiyonları (Seçenek 1) -->
        <div class="card mb-12" style="background:var(--bg-input); padding:14px 16px;">
          <div class="row-between mb-12">
            <strong class="small row" style="gap:6px;">
              ${ic("bolt")} Bu Toplantının Aksiyonları (${mtodos.length})
              ${openIds.length ? `<span class="pill warn">${openIds.length} açık</span>` : ""}
            </strong>
            <div class="row">
              <button class="btn btn-xs" id="btnDetailNewTodoToggle">${ic("plus")} Aksiyon Ekle</button>
              <button class="btn btn-xs btn-primary" id="btnDetailAdoCsv" ${mtodos.length ? "" : "disabled"}>
                ${ic("download")} Bu Toplantı için ADO CSV
              </button>
            </div>
          </div>

          <div class="hidden mb-12" id="detailNewTodoForm">
            <div class="grid-3 mb-8">
              <input type="text" id="detailTodoTitle" placeholder="Aksiyon başlığı *" />
              <input type="text" id="detailTodoOwner" list="personaDatalist" placeholder="Sorumlu kişi" />
              <input type="text" id="detailTodoContext" placeholder="Kısa bağlam" />
            </div>
            <div class="grid-3 mb-8">
              <select id="detailTodoPriority">
                <option value="Yüksek">Öncelik: Yüksek</option>
                <option value="Orta" selected>Öncelik: Orta</option>
                <option value="Düşük">Öncelik: Düşük</option>
              </select>
              <input type="date" id="detailTodoDueDate" title="Termin tarihi" />
              <div class="row">
                <button class="btn btn-primary btn-xs" id="btnDetailCreateTodo">${ic("check")} Ekle</button>
                <button class="btn btn-ghost btn-xs" id="btnDetailCancelTodo">İptal</button>
              </div>
            </div>
          </div>

          <div id="detailTodosBox"></div>
        </div>

        ${(m.persona_notes || []).length ? `
          <div class="mb-12"><div class="small muted mb-8">Persona İş Notları</div>
            <ul style="margin:0; padding-left:18px;">${m.persona_notes.map((n) => `<li><strong>${esc(n.person_name)}:</strong> ${esc(n.note_text)}</li>`).join("")}</ul>
          </div>` : ""}
        ${(m.bookmarks || []).length ? `
          <div class="mb-12"><div class="small muted mb-8">İşaretler (Bookmark)</div>
            <div class="chips">${m.bookmarks.map((b) => `<span class="chip">★ ${fmtTime(b.offset_seconds)} ${esc(b.note || "")}</span>`).join("")}</div>
          </div>` : ""}
        ${m.transcript ? `<details class="subtle-accordion"><summary>${ic("doc")} Ham Transkript</summary><div class="live-box mt-8" style="max-height:280px;">${esc(m.transcript)}</div></details>` : ""}
      </div>`;

    const refreshAll = async () => { await loadMeetingDetail(mid); loadMemory(); loadTodos(); };

    $("btnDetailEditMeeting").onclick = () => $("detailEditMeetingForm").classList.toggle("hidden");
    $("btnDetailCancelMeeting").onclick = () => $("detailEditMeetingForm").classList.add("hidden");
    $("btnDetailSaveMeeting").onclick = async () => {
      const title = $("detailEditTitle").value.trim();
      if (!title) return toast("Başlık boş olamaz", "err");
      const tags = $("detailEditTags").value.split(",").map((s) => s.trim()).filter(Boolean);
      await api(`/api/meetings/${mid}`, {
        method: "PATCH",
        body: { title, tags, summary: $("detailEditSummary").value },
      });
      toast("Toplantı güncellendi", "ok");
      refreshAll();
    };

    $("btnDetailCopyMd").onclick = async () => {
      const res = await api(`/api/meetings/${mid}/markdown`);
      copyRichMinutes(res.html, res.markdown, $("btnDetailCopyMd"));
    };
    $("btnDetailDlMd").onclick = async () => {
      const res = await api(`/api/meetings/${mid}/markdown`);
      const slug = (m.title || "toplanti").replace(/[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+/g, "_").slice(0, 60);
      downloadTextFile(res.markdown, `${slug}.md`, "text/markdown;charset=utf-8");
    };
    $("btnDetailDlHtml").onclick = async () => {
      const res = await api(`/api/meetings/${mid}/markdown`);
      const slug = (m.title || "toplanti").replace(/[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+/g, "_").slice(0, 60);
      const doc = `<!DOCTYPE html><html lang="tr"><head><meta charset="UTF-8"><title>${esc(m.title)}</title></head><body style="padding:24px;background:#ffffff;">${res.html}</body></html>`;
      downloadTextFile(doc, `${slug}.html`, "text/html;charset=utf-8");
    };
    $("btnDetailExportPq").onclick = () => openParquetExportModal("meeting", String(mid));
    $("btnDetailDelete").onclick = async () => {
      if (!(await confirmDialog({
        title: "Toplantıyı Sil",
        message: "Bu toplantıyı ve bağlı karar/aksiyon kayıtlarını kalıcı olarak silmek istiyor musunuz?",
        confirmText: "Kalıcı Olarak Sil",
      }))) return;
      await api(`/api/meetings/${mid}`, { method: "DELETE" });
      state.selectedMeetingId = null;
      panel.innerHTML = emptyStateHtml("folder", "Toplantı silindi", "Soldaki ağaçtan başka bir toplantı seçebilirsiniz.");
      loadMemory();
      loadTodos();
      toast("Toplantı silindi", "ok");
    };

    $("btnDetailNewTodoToggle").onclick = () => $("detailNewTodoForm").classList.toggle("hidden");
    $("btnDetailCancelTodo").onclick = () => $("detailNewTodoForm").classList.add("hidden");
    $("btnDetailCreateTodo").onclick = async () => {
      const title = $("detailTodoTitle").value.trim();
      if (!title) return toast("Aksiyon başlığı gerekli", "err");
      await api("/api/todos", {
        method: "POST",
        body: {
          meeting_id: mid,
          title,
          owner_name: $("detailTodoOwner").value,
          context: $("detailTodoContext").value,
          priority: $("detailTodoPriority").value,
          due_date: $("detailTodoDueDate").value,
        },
      });
      toast("Aksiyon eklendi", "ok");
      refreshAll();
    };
    $("btnDetailAdoCsv").onclick = () => {
      const ids = openIds.length ? openIds : mtodos.map((t) => t.id);
      openAdoModal(ids, `${m.title} (${ids.length} aksiyon)`);
    };

    renderTodoCardList($("detailTodosBox"), mtodos, {
      showCheckbox: false,
      showMeetingLink: false,
      cardBg: "var(--bg-card)",
      emptyHtml: `<div class="small dim">Bu toplantıya bağlı aksiyon yok.</div>`,
    });
  }

  function openParquetExportModal(scope = "all", param = "") {
    $("pqScope").value = scope;
    $("pqParamInput").value = param;
    updatePqParamVisibility();
    openModal("parquetExportModal");
  }

  function updatePqParamVisibility() {
    const sc = $("pqScope").value;
    $("pqParamWrap").classList.toggle("hidden", sc === "all" || sc === "meeting");
    $("pqParamInput").placeholder = sc === "year" ? "2026" : "2026-12";
  }

  // ============================================================ Personas
  async function loadPersonas() {
    const data = await api("/api/personas");
    state.personasCache = data.personas || [];
    const dl = $("personaDatalist");
    if (dl) {
      dl.innerHTML = allParticipantCandidates().map((n) => `<option value="${esc(n)}"></option>`).join("");
    }
    renderPersonasList();
  }

  function renderPersonasList() {
    const box = $("personasList");
    const q = ($("personaSearchInput")?.value || "").trim().toLowerCase();
    const list = (state.personasCache || []).filter((p) => {
      if (!q) return true;
      const hay = `${p.full_name || ""} ${p.role_or_team || ""} ${p.email || ""} ${p.aliases || ""}`.toLowerCase();
      return hay.includes(q);
    });
    if (state.personaSort === "open") {
      list.sort((a, b) => (b.open_todo_count || 0) - (a.open_todo_count || 0) || a.full_name.localeCompare(b.full_name, "tr"));
    } else {
      list.sort((a, b) => a.full_name.localeCompare(b.full_name, "tr"));
    }
    const cnt = $("personasCountLabel");
    if (cnt) cnt.textContent = `${list.length}`;
    if (!list.length) {
      box.innerHTML = q
        ? emptyStateHtml("search", "Eşleşen kişi yok", `"${q}" için sonuç bulunamadı.`)
        : emptyStateHtml("users", "Henüz kişi yok", "Toplantılardan otomatik oluşur veya + Kişi / Toplu ile ekleyin.");
      return;
    }
    box.innerHTML = list.map((p) => `
      <div class="tree-meeting ${state.selectedPersonaId === p.id ? "active" : ""}" style="margin-left:0;" data-pid="${p.id}">
        <div class="row" style="flex-wrap:nowrap; align-items:center;">
          ${avatarHtml(p.full_name)}
          <div style="min-width:0; flex:1;">
            <div class="row-between" style="gap:4px; flex-wrap:nowrap;">
              <div class="tree-meeting-title" style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(p.full_name)}</div>
              ${p.open_todo_count > 0 ? `<span class="pill warn" title="${p.open_todo_count} açık aksiyon">${p.open_todo_count} açık</span>` : ""}
            </div>
            <div class="small dim" style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${esc(p.role_or_team || "Rol belirtilmemiş")} · ${p.note_count} not · ${p.decision_count} karar</div>
          </div>
        </div>
      </div>`).join("");
    box.querySelectorAll("[data-pid]").forEach((el) => {
      el.onclick = () => { state.personaTimelineFilter = "all"; loadPersonaDetail(+el.dataset.pid); };
    });
  }

  function jumpToMeeting(mid) {
    const memTab = document.querySelector(".tab-btn[data-tab='memory']");
    if (memTab && !memTab.classList.contains("active")) memTab.click();
    setMemoryView("meetings");
    loadMeetingDetail(mid);
  }

  const TR_MONTH_NAMES = [
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
  ];

  async function loadPersonaDetail(pid) {
    state.selectedPersonaId = pid;
    document.querySelectorAll("[data-pid]").forEach((el) => el.classList.toggle("active", +el.dataset.pid === pid));
    const p = await api(`/api/personas/${pid}`);
    const kindLabels = { note: "Manuel Not", manual_note: "Manuel Not", decision: "Karar", todo: "Aksiyon", daily: "Daily", open_issue: "Açık Konu" };
    const tl = p.timeline || [];
    const openTodos = tl.filter((i) => i.kind === "todo" && i.status === "OPEN");
    const counts = {
      all: tl.length,
      todo: tl.filter((i) => i.kind === "todo").length,
      decision: tl.filter((i) => i.kind === "decision").length,
      daily: tl.filter((i) => i.kind === "daily").length,
      note: tl.filter((i) => i.kind === "note" || i.kind === "manual_note").length,
    };
    const aliases = (p.aliases || "").split(",").map((s) => s.trim()).filter(Boolean);
    const panel = $("personaDetailPanel");
    panel.innerHTML = `
      <div class="card">
        <div class="row-between mb-12" style="align-items:flex-start;">
          <div class="row" style="align-items:flex-start;">
            ${avatarHtml(p.full_name, true)}
            <div>
              <h3 style="margin:0 0 4px;">${esc(p.full_name)}</h3>
              <div class="small muted">${esc(p.role_or_team || "Rol / Ekip belirtilmemiş")}</div>
              <div class="row mt-8" style="gap:8px;">
                ${p.email ? `<span class="pill accent">${ic("mail")} ${esc(p.email)}</span>` : ""}
                ${aliases.map((a) => `<span class="pill">aka: ${esc(a)}</span>`).join("")}
              </div>
            </div>
          </div>
          <div class="row">
            <button class="btn btn-sm" id="btnEditPersonaToggle">${ic("edit")} Düzenle</button>
            <button class="btn btn-sm" id="btnOpenMergePersona" title="Mükerrer kişi kartını başka bir kişiyle birleştir">${ic("merge")} Birleştir</button>
            <button class="btn btn-sm btn-danger" id="btnDeletePersona">${ic("trash")} Sil</button>
          </div>
        </div>

        <!-- Inline Profil Düzenleme Formu -->
        <div class="card hidden mb-12" id="personaEditForm" style="background:var(--bg-input); padding:14px;">
          <div class="grid-2 mb-8">
            <label class="field">Ad Soyad * <input type="text" id="editPersonaName" value="${esc(p.full_name)}" /></label>
            <label class="field">Rol / Ekip <input type="text" id="editPersonaRole" value="${esc(p.role_or_team || "")}" placeholder="Örn: Veri Mimarı" /></label>
          </div>
          <div class="grid-2 mb-12">
            <label class="field">E-posta (opsiyonel) <input type="text" id="editPersonaEmail" value="${esc(p.email || "")}" placeholder="ad.soyad@kurum.com" /></label>
            <label class="field">Takma Adlar (virgülle ayrılmış) <input type="text" id="editPersonaAliases" value="${esc(p.aliases || "")}" placeholder="Örn: Ayşe, Ayşe Hanım" /></label>
          </div>
          <div class="row">
            <button class="btn btn-primary btn-sm" id="btnSavePersonaEdit">${ic("save")} Değişiklikleri Kaydet</button>
            <button class="btn btn-ghost btn-sm" id="btnCancelPersonaEdit">İptal</button>
            <span class="small dim">Ad değişirse tüm geçmiş karar, aksiyon ve daily kayıtları da güncellenir.</span>
          </div>
        </div>

        <!-- En Üstte: Açık Aksiyonlar Özeti (Toplantı Öncesi Hızlı Bakış) -->
        ${openTodos.length ? `
          <div class="persona-open-box">
            <div class="row-between">
              <strong class="small row" style="gap:6px;">
                ${ic("bolt")} Açık Aksiyonlar (${openTodos.length})
              </strong>
              <span class="small dim">Tek tıkla kapatabilir veya ilgili toplantıya gidebilirsiniz</span>
            </div>
            ${openTodos.map((t) => {
              const overdue = isOverdue(t.due_date, "OPEN");
              return `
                <div class="persona-open-row">
                  <div class="row" style="gap:6px; flex:1; min-width:200px;">
                    <span style="font-weight:600; font-size:13px;">${esc(t.text)}</span>
                    ${prioPillHtml(t.priority)}
                    ${t.due_date ? `<span class="pill ${overdue ? "danger" : ""}">${ic("calendar")} ${esc(t.due_date)}${overdue ? " · Gecikmiş" : ""}</span>` : ""}
                    ${t.meeting_id && t.meeting_title ? `<a class="meeting-link" data-jump-meeting="${t.meeting_id}">${esc(t.meeting_title)} →</a>` : ""}
                  </div>
                  <button type="button" class="btn btn-xs btn-success" data-p-close-todo="${t.id}">${ic("check")} Kapat</button>
                </div>`;
            }).join("")}
          </div>` : ""}

        <!-- Hızlı Manuel İş Notu -->
        <div class="row mb-12">
          <input type="text" id="personaNewNoteInput" placeholder="Manuel iş notu ekle (Enter ile kaydeder)..." style="flex:1;" />
          <button class="btn btn-primary btn-sm" id="btnAddPersonaManualNote">${ic("plus")} Not Ekle</button>
        </div>

        <!-- Güncel 5 Filtre Çipi + Kişi İçi Hızlı Arama -->
        <div class="row-between mb-12" style="gap:10px;">
          <div class="chips" id="personaTlFilters">
            ${[
              ["all", `Tümü (${counts.all})`],
              ["todo", `Aksiyonlar (${counts.todo})`],
              ["decision", `Kararlar (${counts.decision})`],
              ["daily", `Daily (${counts.daily})`],
              ["note", `Manuel Notlar (${counts.note})`],
            ].map(([k, lbl]) => `<span class="chip clickable ${state.personaTimelineFilter === k ? "active" : ""}" data-tl-filter="${k}">${lbl}</span>`).join("")}
          </div>
          <div class="search-input-wrap" style="max-width:250px; min-width:170px;">
            <svg class="ic ic-sm muted search-input-icon"><use href="#ic-search"/></svg>
            <input type="search" id="personaTlSearch" placeholder="Bu kişinin geçmişinde ara..." style="padding:6px 10px 6px 32px; font-size:12px;" />
          </div>
        </div>

        <!-- Açılır-Kapanır YIL > AY Zaman Tüneli -->
        <div id="personaTimelineContainer"></div>
      </div>`;

    const renderPersonaTimeline = () => {
      const container = $("personaTimelineContainer");
      const q = ($("personaTlSearch")?.value || "").trim().toLowerCase();
      const filtered = tl.filter((i) => {
        if (state.personaTimelineFilter === "note" && i.kind !== "note" && i.kind !== "manual_note") return false;
        if (state.personaTimelineFilter !== "all" && state.personaTimelineFilter !== "note" && i.kind !== state.personaTimelineFilter) return false;
        if (!q) return true;
        const blob = [i.text, i.context, i.meeting_title, i.completed_work, i.new_or_ongoing_work, i.planned_work, i.blockers]
          .filter(Boolean).join(" ").toLowerCase();
        return blob.includes(q);
      });

      if (!filtered.length) {
        container.innerHTML = emptyStateHtml("doc", "Bu filtrede kayıt yok", "Diğer filtreleri seçebilir, aramayı temizleyebilir veya yeni iş notu ekleyebilirsiniz.");
        return;
      }

      // YIL > AY > GÜN 3 derinlikli hiyerarşide grupla
      const yearsMap = new Map();
      for (const item of filtered) {
        const dt = String(item.created_at || "");
        const year = /^\d{4}/.test(dt) ? dt.slice(0, 4) : "Diğer";
        const ym = /^\d{4}-\d{2}/.test(dt) ? dt.slice(0, 7) : `${year}-00`;
        const ymd = /^\d{4}-\d{2}-\d{2}/.test(dt) ? dt.slice(0, 10) : `${ym}-00`;
        if (!yearsMap.has(year)) yearsMap.set(year, new Map());
        const mMap = yearsMap.get(year);
        if (!mMap.has(ym)) mMap.set(ym, new Map());
        const dMap = mMap.get(ym);
        if (!dMap.has(ymd)) dMap.set(ymd, []);
        dMap.get(ymd).push(item);
      }

      const sortedYears = Array.from(yearsMap.keys()).sort((a, b) => b.localeCompare(a));
      const expandAll = Boolean(q) || state.personaTimelineFilter !== "all";
      let firstMonthRendered = false;
      let firstDayRendered = false;

      container.innerHTML = sortedYears.map((year, yIdx) => {
        const mMap = yearsMap.get(year);
        const sortedMonths = Array.from(mMap.keys()).sort((a, b) => b.localeCompare(a));
        const yearTotal = sortedMonths.reduce(
          (acc, ym) => acc + Array.from(mMap.get(ym).values()).reduce((s, arr) => s + arr.length, 0),
          0,
        );
        const yearOpen = expandAll || yIdx === 0;
        return `
          <details class="persona-year-group" ${yearOpen ? "open" : ""}>
            <summary>
              <span class="row" style="gap:6px;">${ic("calendar")} ${esc(year)}</span>
              <span class="pill">${yearTotal} kayıt</span>
            </summary>
            ${sortedMonths.map((ym) => {
              const dMap = mMap.get(ym);
              const sortedDays = Array.from(dMap.keys()).sort((a, b) => b.localeCompare(a));
              const monthTotal = sortedDays.reduce((s, d) => s + dMap.get(d).length, 0);
              const mNum = parseInt(ym.slice(5, 7), 10);
              const mLabel = (mNum >= 1 && mNum <= 12) ? `${TR_MONTH_NAMES[mNum - 1]} ${year}` : "Diğer";
              const monthOpen = expandAll || !firstMonthRendered;
              firstMonthRendered = true;
              return `
                <details class="persona-month-group" ${monthOpen ? "open" : ""}>
                  <summary>
                    <span>${esc(mLabel)}</span>
                    <span class="pill">${monthTotal}</span>
                  </summary>
                  ${sortedDays.map((ymd) => {
                    const items = dMap.get(ymd);
                    const dNum = parseInt(ymd.slice(8, 10), 10);
                    const dLabel = (mNum >= 1 && mNum <= 12 && dNum >= 1 && dNum <= 31)
                      ? `${dNum} ${TR_MONTH_NAMES[mNum - 1]} ${year}`
                      : "Tarihsiz";
                    const dayOpen = expandAll || !firstDayRendered;
                    firstDayRendered = true;
                    return `
                      <details class="persona-day-group" ${dayOpen ? "open" : ""}>
                        <summary>
                          <span class="row" style="gap:6px;"><span class="day-dot"></span>${esc(dLabel)}</span>
                          <span class="pill">${items.length}</span>
                        </summary>
                        <div class="persona-day-body">
                          ${items.map((item) => `
                            <div class="timeline-item kind-${esc(item.kind)}">
                              <div class="row-between">
                                <div class="row" style="gap:6px;">
                                  <span class="pill accent">${kindLabels[item.kind] || item.kind}</span>
                                  ${item.kind === "todo" ? `<span class="pill ${item.status === "OPEN" ? "warn" : "ok"}">${item.status === "OPEN" ? "Açık" : "Kapatıldı"}</span>` : ""}
                                  ${item.kind === "todo" && item.priority ? prioPillHtml(item.priority) : ""}
                                  ${item.kind === "todo" && item.due_date ? `<span class="pill ${isOverdue(item.due_date, item.status) ? "danger" : ""}">${ic("calendar")} ${esc(item.due_date)}</span>` : ""}
                                  <span class="small dim">${fmtDate(item.created_at)}</span>
                                  ${item.meeting_id && item.meeting_title
                                    ? `<a class="meeting-link" data-jump-meeting="${item.meeting_id}" title="Toplantı detayına git">· ${esc(item.meeting_title)} →</a>`
                                    : ""}
                                </div>
                                ${item.kind === "manual_note" || item.kind === "note" ? `<button class="icon-del" data-del-pnote="${item.id}" title="Notu sil">${ic("trash")}</button>` : ""}
                              </div>
                              <div class="mt-8">
                                ${item.kind === "daily"
                                  ? `<div class="small">
                                       ${item.completed_work ? `<div><strong>Tamamlanan:</strong> ${esc(item.completed_work)}</div>` : ""}
                                       ${item.new_or_ongoing_work ? `<div><strong>Devam Eden:</strong> ${esc(item.new_or_ongoing_work)}</div>` : ""}
                                       ${item.planned_work ? `<div><strong>Planlanan:</strong> ${esc(item.planned_work)}</div>` : ""}
                                       ${item.blockers ? `<div style="color:var(--danger);"><strong>Bloker:</strong> ${esc(item.blockers)}</div>` : ""}
                                     </div>`
                                  : `<div>${esc(item.text || "")}</div>${item.context ? `<div class="small muted">${esc(item.context)}</div>` : ""}`}
                              </div>
                            </div>`).join("")}
                        </div>
                      </details>`;
                  }).join("")}
                </details>`;
            }).join("")}
          </details>`;
      }).join("");

      container.querySelectorAll("[data-jump-meeting]").forEach((el) => {
        el.onclick = () => jumpToMeeting(+el.dataset.jumpMeeting);
      });
      container.querySelectorAll("[data-del-pnote]").forEach((b) => {
        b.onclick = async () => {
          await api(`/api/persona-notes/${b.dataset.delPnote}`, { method: "DELETE" });
          loadPersonaDetail(pid);
          loadPersonas();
        };
      });
    };

    renderPersonaTimeline();

    $("btnEditPersonaToggle").onclick = () => $("personaEditForm").classList.toggle("hidden");
    $("btnCancelPersonaEdit").onclick = () => $("personaEditForm").classList.add("hidden");
    $("btnSavePersonaEdit").onclick = async () => {
      try {
        await api(`/api/personas/${pid}`, {
          method: "PATCH",
          body: {
            full_name: $("editPersonaName").value.trim(),
            role_or_team: $("editPersonaRole").value.trim(),
            email: $("editPersonaEmail").value.trim(),
            aliases: $("editPersonaAliases").value.trim(),
          },
        });
        toast("Kişi bilgileri güncellendi", "ok");
        await loadPersonas();
        loadPersonaDetail(pid);
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnOpenMergePersona").onclick = () => {
      const others = (state.personasCache || []).filter((x) => x.id !== pid);
      if (!others.length) return toast("Birleştirilecek başka kişi kartı yok.", "err");
      $("mergeSourceInfo").innerHTML = `<strong>${esc(p.full_name)}</strong> kartındaki tüm kayıtlar seçeceğiniz hedef kişiye taşınacak ve bu kart kaldırılacak.`;
      $("mergeTargetSelect").innerHTML = others.map((o) =>
        `<option value="${o.id}">${esc(o.full_name)}${o.role_or_team ? " — " + esc(o.role_or_team) : ""}</option>`
      ).join("");
      openModal("personaMergeModal");
    };

    const addNote = async () => {
      const txt = $("personaNewNoteInput").value.trim();
      if (!txt) return;
      await api(`/api/personas/${pid}/notes`, { method: "POST", body: { note_text: txt } });
      loadPersonaDetail(pid);
      loadPersonas();
      toast("Not eklendi", "ok");
    };
    $("btnAddPersonaManualNote").onclick = addNote;
    $("personaNewNoteInput").onkeydown = (e) => { if (e.key === "Enter") addNote(); };

    $("btnDeletePersona").onclick = async () => {
      if (!(await confirmDialog({
        title: "Kişi Kartını Sil",
        message: `"${p.full_name}" kişi kartını ve manuel notlarını silmek istiyor musunuz?`,
        confirmText: "Sil",
      }))) return;
      await api(`/api/personas/${pid}`, { method: "DELETE" });
      state.selectedPersonaId = null;
      panel.innerHTML = emptyStateHtml("users", "Kişi silindi", "Soldan başka bir kişi seçebilirsiniz.");
      loadPersonas();
    };

    panel.querySelectorAll("[data-p-close-todo]").forEach((b) => {
      b.onclick = async () => {
        await api(`/api/todos/${b.dataset.pCloseTodo}`, { method: "PATCH", body: { status: "CLOSED" } });
        toast("Aksiyon kapatıldı", "ok");
        loadPersonaDetail(pid);
        loadPersonas();
        loadTodos();
      };
    });
    panel.querySelectorAll("[data-jump-meeting]").forEach((el) => {
      el.onclick = () => jumpToMeeting(+el.dataset.jumpMeeting);
    });
    panel.querySelectorAll("[data-tl-filter]").forEach((el) => {
      el.onclick = () => {
        state.personaTimelineFilter = el.dataset.tlFilter;
        panel.querySelectorAll("[data-tl-filter]").forEach((c) => c.classList.toggle("active", c === el));
        renderPersonaTimeline();
      };
    });
    $("personaTlSearch").oninput = renderPersonaTimeline;
  }

  function openLlmModal(item) {
    const isNew = !item;
    state.editingLlmId = isNew ? null : item.id;
    $("llmEditorTitle").textContent = isNew ? "Yeni LLM Konfigürasyonu" : `Düzenle: ${item.name}`;
    const isActive = !isNew && state.config && item.id === state.config.active_llm_id;
    $("llmEditorBadge").textContent = isActive ? "Bu konfigürasyon şu an aktif." : "";
    $("cfgLlmName").value = isNew ? "" : (item.name || "");
    $("cfgLlmProfile").value = isNew ? "ollama" : (item.profile || "ollama");
    $("cfgLlmBaseUrl").value = isNew ? "" : (item.base_url || "");
    $("cfgLlmModel").value = isNew ? "" : (item.model || "");
    $("cfgLlmApiKey").value = "";
    $("cfgClearApiKey").checked = false;
    $("cfgApiKeyHint").textContent = (!isNew && item.api_key_set)
      ? `Kayıtlı anahtar: ${item.api_key_hint}`
      : "API anahtarı ayarlı değil";
    $("cfgLlmTemp").value = isNew ? 0.2 : (item.temperature ?? 0.2);
    $("cfgLlmJsonMode").checked = isNew ? true : (item.use_json_mode !== false);
    $("llmTestResult").textContent = "";
    openModal("llmConfigModal");
    setTimeout(() => $("cfgLlmName").focus(), 40);
  }

  function renderLlmConfigsList() {
    const box = $("llmConfigsList");
    if (!box || !state.config) return;
    const list = state.config.llm_configs || [];
    const activeId = state.config.active_llm_id;
    box.innerHTML = list.map((c) => {
      const isActive = c.id === activeId;
      return `
      <div class="todo-item" style="align-items:center; ${isActive ? "border-color:rgba(34,197,94,0.38);" : ""}">
        <div class="todo-body">
          <div class="row" style="gap:7px;">
            <span class="todo-title">${esc(c.name)}</span>
            ${isActive ? `<span class="pill ok">${ic("check")} Aktif</span>` : ""}
            ${c.api_key_set ? `<span class="pill">Key ✓</span>` : ""}
          </div>
          <div class="small dim mt-8 mono" style="word-break:break-all;">
            ${esc(c.base_url || "(URL yok)")} · <strong>${esc(c.model || "(model yok)")}</strong> · temp ${c.temperature ?? 0.2}
          </div>
        </div>
        <div class="row" style="flex-shrink:0;">
          ${!isActive ? `<button type="button" class="btn btn-xs btn-success" data-llm-activate="${esc(c.id)}">${ic("check")} Aktif Yap</button>` : ""}
          <button type="button" class="btn btn-xs" data-llm-test="${esc(c.id)}">${ic("bolt")} Test Et</button>
          <button type="button" class="btn btn-xs" data-llm-edit="${esc(c.id)}">${ic("edit")} Düzenle</button>
          <button type="button" class="icon-del" data-llm-del="${esc(c.id)}" ${list.length <= 1 ? "disabled" : ""} title="Sil">${ic("trash")}</button>
        </div>
      </div>`;
    }).join("");

    box.querySelectorAll("[data-llm-activate]").forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/config/llm-configs/${encodeURIComponent(b.dataset.llmActivate)}/activate`, { method: "POST" });
          await loadConfig();
          toast("Aktif LLM konfigürasyonu değiştirildi", "ok");
        } catch (e) { toast(e.message, "err"); }
      };
    });
    box.querySelectorAll("[data-llm-edit]").forEach((b) => {
      b.onclick = () => {
        const item = (state.config.llm_configs || []).find((x) => x.id === b.dataset.llmEdit);
        if (item) openLlmModal(item);
      };
    });
    box.querySelectorAll("[data-llm-test]").forEach((b) => {
      b.onclick = async () => {
        const prev = b.innerHTML;
        b.disabled = true;
        b.textContent = "Test...";
        try {
          const res = await api("/api/config/test-llm", { method: "POST", body: { config_id: b.dataset.llmTest } });
          if (res.ok) toast(`✓ Bağlantı başarılı (${res.latency_ms} ms) — ${res.model}`, "ok");
          else toast(`Bağlantı başarısız: ${res.error}`, "err");
        } catch (e) {
          toast(`Hata: ${e.message}`, "err");
        } finally {
          b.disabled = false;
          b.innerHTML = prev;
        }
      };
    });
    box.querySelectorAll("[data-llm-del]").forEach((b) => {
      b.onclick = async () => {
        if (!(await confirmDialog({
          title: "LLM Konfigürasyonunu Sil",
          message: "Bu LLM konfigürasyonunu silmek istiyor musunuz?",
          confirmText: "Sil",
        }))) return;
        try {
          await api(`/api/config/llm-configs/${encodeURIComponent(b.dataset.llmDel)}`, { method: "DELETE" });
          if (state.editingLlmId === b.dataset.llmDel) state.editingLlmId = null;
          await loadConfig();
          toast("LLM konfigürasyonu silindi", "ok");
        } catch (e) { toast(e.message, "err"); }
      };
    });
  }

  function autoResizeConsent() {
    const el = $("consentTextInput");
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.max(el.scrollHeight, 64)}px`;
    const cnt = $("consentCharCount");
    if (cnt) cnt.textContent = `${el.value.length} / 3000 karakter`;
  }

  function renderGlossaryChips() {
    const box = $("cfgGlossaryChips");
    if (!box) return;
    if (!state.glossaryTerms.length) {
      box.innerHTML = `<span class="small dim">Henüz terim eklenmedi.</span>`;
      return;
    }
    box.innerHTML = state.glossaryTerms.map((t, i) =>
      `<span class="chip">${esc(t)} <button type="button" class="chip-del" data-del-gloss="${i}" title="Sil">×</button></span>`
    ).join("");
    box.querySelectorAll("[data-del-gloss]").forEach((b) => {
      b.onclick = () => { state.glossaryTerms.splice(+b.dataset.delGloss, 1); renderGlossaryChips(); };
    });
  }

  function addGlossaryFromInput() {
    const inp = $("cfgGlossaryInput");
    if (!inp) return;
    const raw = inp.value;
    const parts = raw.split(/[\n,;]/).map((s) => s.trim()).filter(Boolean);
    for (const p of parts) {
      if (!state.glossaryTerms.some((x) => x.toLowerCase() === p.toLowerCase())) {
        state.glossaryTerms.push(p);
      }
    }
    inp.value = "";
    renderGlossaryChips();
  }

  // ============================================================ Event Bindings
  function bindEvents() {
    // Tema geçişi (Açık / Koyu)
    $("btnThemeToggle").onclick = async () => {
      const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      applyTheme(next);
      try {
        await api("/api/config", { method: "PUT", body: { ui: { theme: next } } });
        if (state.config) (state.config.ui = state.config.ui || {}).theme = next;
      } catch {}
    };

    // Rıza kartı (doğrudan düzenlenebilir, otomatik dikey genişler ve kaydedilir)
    let consentSaveTimer = null;
    $("consentTextInput").oninput = () => {
      autoResizeConsent();
      clearTimeout(consentSaveTimer);
      consentSaveTimer = setTimeout(async () => {
        const val = $("consentTextInput").value.slice(0, 3000);
        try {
          await api("/api/config", { method: "PUT", body: { consent_text: val } });
          if (state.config) state.config.consent_text = val;
        } catch {}
      }, 600);
    };
    $("btnCopyConsent").onclick = () => copyText($("consentTextInput").value, $("btnCopyConsent"));
    $("btnToggleConsent").onclick = () => {
      const hidden = $("consentBody").classList.toggle("hidden");
      $("btnToggleConsent").textContent = hidden ? "Genişlet" : "Daralt";
      if (!hidden) autoResizeConsent();
    };

    $("btnRefreshDevices").onclick = loadDevices;

    // Kayıt kaynağı (3 mod) seçimi
    $("captureModeToggle").querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        if (state.sessionState === "recording") return;
        setCaptureMode(b.dataset.mode);
      };
    });

    // Stüdyo Alt Paneli (Canlı Akış / Hazır Metin Yapıştır) & Ses Cihazı Aç/Kapa
    $("studioFeedToggle").querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        if (b.disabled) return;
        setStudioFeedTab(b.dataset.feed);
      };
    });
    $("btnToggleAudioDevices").onclick = () => {
      const hidden = $("audioControlsWrap").classList.toggle("hidden");
      $("btnToggleAudioDevices").setAttribute("aria-expanded", String(!hidden));
    };
    const updateAgendaIndicator = () => {
      const hasVal = Boolean(($("preMeetingTitle")?.value || "").trim() || ($("preMeetingAgenda")?.value || "").trim());
      if ($("agendaToggleLabel")) $("agendaToggleLabel").textContent = hasVal ? "Gündem / Başlık •" : "Gündem / Başlık";
    };
    const clearAgendaInputs = () => {
      if ($("preMeetingTitle")) $("preMeetingTitle").value = "";
      if ($("preMeetingAgenda")) $("preMeetingAgenda").value = "";
      updateAgendaIndicator();
    };
    if ($("preMeetingTitle")) $("preMeetingTitle").oninput = updateAgendaIndicator;
    if ($("preMeetingAgenda")) $("preMeetingAgenda").oninput = updateAgendaIndicator;
    $("btnToggleAgenda").onclick = () => {
      const hidden = $("agendaDrawer").classList.toggle("hidden");
      $("btnToggleAgenda").setAttribute("aria-expanded", String(!hidden));
    };
    $("meetingTypeToggle")?.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        if (state.sessionState === "recording") return;
        state.meetingType = b.dataset.mtype === "DAILY" ? "DAILY" : "GENERAL";
        $("meetingTypeToggle").querySelectorAll("button").forEach((x) => {
          x.classList.toggle("active", x.dataset.mtype === state.meetingType);
        });
      };
    });
    $("btnDismissMuteAlert").onclick = () => {
      state.muteAlertDismissed = true;
      $("micMuteAlert").classList.add("hidden");
    };
    const skipSttBtn = $("btnSkipSttToRtt");
    if (skipSttBtn) {
      skipSttBtn.onclick = async () => {
        skipSttBtn.disabled = true;
        try {
          applyStatus(await api("/api/recording/skip-stt", { method: "POST" }));
          toast("Kalan parçalar atlanıyor; eksik kısım Teams RTT'den tamamlanacak.", "info");
        } catch (e) {
          skipSttBtn.disabled = false;
          toast(e.message, "err");
        }
      };
    }

    // Veritabanı anlık yedekleme
    $("btnBackupNow").onclick = async () => {
      try {
        const res = await api("/api/backups/now", { method: "POST" });
        toast(`Yedek alındı: ${res.backup.filename}`, "ok");
        loadBackups();
      } catch (e) { toast(e.message, "err"); }
    };

    // Katılımcı ekleme (otomatik tamamlamalı arama + Enter / Ekle)
    const addParticipantFromInput = () => {
      const inp = $("addParticipantInput");
      const name = (inp.value || "").trim();
      if (!name) return;
      if (!state.extraParticipants.includes(name)) state.extraParticipants.push(name);
      state.selectedParticipants.add(name);
      inp.value = "";
      renderParticipantsPicker();
    };
    $("addParticipantInput").onkeydown = (e) => {
      if (e.key === "Enter") { e.preventDefault(); addParticipantFromInput(); }
    };
    $("addParticipantInput").onchange = () => {
      // Datalist'ten kayıtlı bir kişi seçildiğinde tek tıkla otomatik ekle
      const val = ($("addParticipantInput").value || "").trim();
      if (val && allParticipantCandidates().some((n) => n.toLowerCase() === val.toLowerCase())) {
        addParticipantFromInput();
      }
    };
    $("btnAddParticipant").onclick = addParticipantFromInput;

    // Kayıt kontrol
    $("btnStartRec").onclick = async () => {
      try {
        const expSpk = $("expectedSpeakersSelect").value ? parseInt($("expectedSpeakersSelect").value, 10) : null;
        const st = await api("/api/recording/start", {
          method: "POST",
          body: {
            meeting_type: state.meetingType,
            capture_mode: state.captureMode,
            mic_device: $("quickMicSelect").value,
            loopback_device: $("quickLoopSelect").value,
            participants: state.captureMode === "audio_only" ? Array.from(state.selectedParticipants) : [],
            expected_speakers: state.captureMode === "audio_only" ? expSpk : null,
            pre_title: ($("preMeetingTitle")?.value || "").trim(),
            agenda: ($("preMeetingAgenda")?.value || "").trim(),
          },
        });
        clearAgendaInputs();
        applyStatus(st);
        toast("Kayıt başladı", "ok");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnPauseRec").onclick = async () => {
      try {
        const ep = state.isPaused ? "/api/recording/resume" : "/api/recording/pause";
        const st = await api(ep, { method: "POST" });
        applyStatus(st);
        toast(st.paused ? "Kayıt duraklatıldı" : "Kayıt devam ediyor", "info");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnStopRec").onclick = async () => {
      try {
        const st = await api("/api/recording/stop", { method: "POST" });
        applyStatus(st);
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnReconnectAudio").onclick = async () => {
      try {
        await api("/api/recording/reconnect", { method: "POST" });
        toast("Ses cihazları yeniden bağlandı", "ok");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnAddBookmark").onclick = async () => {
      try {
        const note = $("bookmarkNoteInput").value.trim();
        await api("/api/recording/bookmark", { method: "POST", body: { note } });
        $("bookmarkNoteInput").value = "";
        pollStatus();
        toast("An işaretlendi ★", "ok");
      } catch (e) { toast(e.message, "err"); }
    };
    $("bookmarkNoteInput").onkeydown = (e) => { if (e.key === "Enter") $("btnAddBookmark").click(); };

    // Hazır metin analizi
    $("btnAnalyzeText").onclick = async () => {
      const text = $("pasteTranscriptInput").value.trim();
      if (!text) return toast("Lütfen analiz edilecek metni yapıştırın.", "err");
      try {
        const st = await api("/api/meetings/analyze-text", {
          method: "POST",
          body: {
            text,
            meeting_type: state.meetingType,
            pre_title: ($("preMeetingTitle")?.value || "").trim(),
            agenda: ($("preMeetingAgenda")?.value || "").trim(),
          },
        });
        $("pasteTranscriptInput").value = "";
        clearAgendaInputs();
        applyStatus(st);
      } catch (e) { toast(e.message, "err"); }
    };

    // Taslak kurtarma
    $("btnRecoverDraft").onclick = async () => {
      try { applyStatus(await api("/api/draft/recover", { method: "POST", body: { reanalyze: false } })); }
      catch (e) { toast(e.message, "err"); }
    };
    $("btnReanalyzeDraft").onclick = async () => {
      try { applyStatus(await api("/api/draft/recover", { method: "POST", body: { reanalyze: true } })); }
      catch (e) { toast(e.message, "err"); }
    };
    $("btnDiscardPendingDraft").onclick = async () => {
      if (!(await confirmDialog({
        title: "Taslağı Sil",
        message: "Yarım kalan toplantı taslağı kalıcı olarak silinsin mi?",
        confirmText: "Sil",
      }))) return;
      await api("/api/meetings/draft", { method: "DELETE" });
      pollStatus();
      toast("Taslak silindi", "ok");
    };

    // İnceleme Raporu düzenleme
    $("reviewTitleInput").oninput = () => { if (state.report) { state.report.title = $("reviewTitleInput").value; scheduleDraftSave(); } };
    $("reviewSummaryInput").oninput = () => { if (state.report) { state.report.summary = $("reviewSummaryInput").value; scheduleDraftSave(); } };
    $("reviewAddTagInput").onkeydown = (e) => {
      if (e.key === "Enter" && state.report) {
        const val = e.target.value.trim().replace(/^#+/, "").toLowerCase().replace(/\s+/g, "-");
        if (val && !(state.report.tags || []).includes(val)) {
          (state.report.tags = state.report.tags || []).push(val);
          renderReviewTags();
          scheduleDraftSave();
        }
        e.target.value = "";
      }
    };
    $("btnAddDailyRow").onclick = () => { (state.report.daily_logs = state.report.daily_logs || []).push({ person_name: "", completed_work: "", new_or_ongoing_work: "", planned_work: "", blockers: "" }); renderReviewDailyLogs(); };
    $("btnAddDecision").onclick = () => { (state.report.decisions = state.report.decisions || []).push({ decision_text: "", related_person: "" }); renderReviewDecisions(); };
    $("btnAddOpenIssue").onclick = () => { (state.report.open_issues = state.report.open_issues || []).push({ issue_text: "", owner_or_waiting_on: "" }); renderReviewOpenIssues(); };
    $("btnAddReference").onclick = () => { (state.report.references = state.report.references || []).push(""); renderReviewReferences(); };
    $("btnAddTodo").onclick = () => { (state.report.todos = state.report.todos || []).push({ title: "", context: "", owner_name: "", priority: "Orta", due_date: "" }); renderReviewTodos(); };

    $("reviewTypeToggle")?.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        if (!state.report) return;
        const nextType = b.dataset.rtype === "DAILY" ? "DAILY" : "GENERAL";
        $("reviewTypeToggle").querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
        const changed = nextType !== (state.report.meeting_type || "GENERAL");
        $("btnReviewReanalyzeType")?.classList.toggle("hidden", !changed);
        state.pendingReviewType = nextType;
      };
    });
    $("btnReviewReanalyzeType").onclick = async () => {
      try {
        state.reportLoadedForUuid = null;
        applyStatus(await api("/api/recording/analyze", { method: "POST", body: { meeting_type: state.pendingReviewType || "GENERAL" } }));
        toast("Seçilen şablonla yeniden analiz başlatıldı", "info");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnRetryAnalyze").onclick = async () => {
      try {
        state.reportLoadedForUuid = null;
        applyStatus(await api("/api/recording/analyze", { method: "POST" }));
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnCopyMarkdown").onclick = async () => {
      const res = await api("/api/meetings/format-minutes", { method: "POST", body: state.report || {} });
      copyRichMinutes(res.html, res.markdown, $("btnCopyMarkdown"));
    };
    $("btnDownloadReviewMd").onclick = async () => {
      const res = await api("/api/meetings/format-minutes", { method: "POST", body: state.report || {} });
      const slug = (state.report?.title || "toplanti").replace(/[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+/g, "_").slice(0, 60);
      downloadTextFile(res.markdown, `${slug}.md`, "text/markdown;charset=utf-8");
    };
    $("btnDownloadReviewHtml").onclick = async () => {
      const res = await api("/api/meetings/format-minutes", { method: "POST", body: state.report || {} });
      const slug = (state.report?.title || "toplanti").replace(/[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ_-]+/g, "_").slice(0, 60);
      const doc = `<!DOCTYPE html><html lang="tr"><head><meta charset="UTF-8"><title>${esc(state.report?.title || "Toplantı")}</title></head><body style="padding:24px;background:#ffffff;">${res.html}</body></html>`;
      downloadTextFile(doc, `${slug}.html`, "text/html;charset=utf-8");
    };

    $("btnDiscardReport").onclick = async () => {
      if (!(await confirmDialog({
        title: "İnceleme Raporunu Sil",
        message: "Bu inceleme raporu kaydedilmeden kalıcı olarak silinsin mi?",
        confirmText: "Sil",
      }))) return;
      await api("/api/meetings/draft", { method: "DELETE" });
      pollStatus();
      toast("Rapor silindi", "ok");
    };

    $("btnApplySpeakerMapping").onclick = async () => {
      const mapping = {};
      document.querySelectorAll("[data-map-spk]").forEach((inp) => {
        const val = inp.value.trim();
        if (val) mapping[inp.dataset.mapSpk] = val;
      });
      if (!Object.keys(mapping).length) return toast("En az bir konuşmacı için isim girin.", "err");
      try {
        const st = await api("/api/meetings/draft/remap-speakers", { method: "POST", body: { mapping } });
        state.reportLoadedForUuid = null;
        applyStatus(st);
        toast("Konuşmacı eşleştirmeleri tüm rapora ve transkripte uygulandı", "ok");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnConfirmSave").onclick = async () => {
      try {
        const res = await api("/api/meetings/confirm", {
          method: "POST",
          body: { report: state.report, save_transcript: $("reviewSaveTranscript").checked },
        });
        toast(`Toplantı kaydedildi (#${res.meeting_id})`, "ok");
        pollStatus();
      } catch (e) { toast(e.message, "err"); }
    };

    // Aksiyon Kutusu filtreleri
    $("todoStatusFilter").onchange = loadTodos;
    $("todoOwnerFilter").onchange = loadTodos;
    $("todoAdoFilter").onchange = loadTodos;
    $("todoPriorityFilter").onchange = loadTodos;
    $("todoSelectAll").onchange = () => {
      const checked = $("todoSelectAll").checked;
      state.selectedTodoIds.clear();
      document.querySelectorAll(".todo-chk").forEach((c) => {
        c.checked = checked;
        if (checked) state.selectedTodoIds.add(+c.dataset.id);
      });
    };
    $("btnNewTodoToggle").onclick = () => $("newTodoForm").classList.toggle("hidden");
    $("btnCancelNewTodo").onclick = () => $("newTodoForm").classList.add("hidden");
    $("btnCreateTodo").onclick = async () => {
      const title = $("newTodoTitle").value.trim();
      if (!title) return toast("Başlık gerekli", "err");
      await api("/api/todos", {
        method: "POST",
        body: {
          title,
          owner_name: $("newTodoOwner").value,
          context: $("newTodoContext").value,
          priority: $("newTodoPriority").value,
          due_date: $("newTodoDueDate").value,
        },
      });
      $("newTodoTitle").value = $("newTodoOwner").value = $("newTodoContext").value = $("newTodoDueDate").value = "";
      $("newTodoPriority").value = "Orta";
      $("newTodoForm").classList.add("hidden");
      loadTodos();
      toast("Aksiyon eklendi", "ok");
    };

    // ADO CSV Modal (seçili yoksa mevcut filtrelenmiş aksiyonları aktarır)
    $("btnOpenAdoModal").onclick = () => {
      if (state.selectedTodoIds.size > 0) {
        openAdoModal(Array.from(state.selectedTodoIds), `${state.selectedTodoIds.size} seçili aksiyon`);
      } else {
        const filteredIds = (state.todos || []).map((t) => t.id);
        if (!filteredIds.length) return toast("Bu filtrede dışa aktarılacak aksiyon yok.", "err");
        openAdoModal(filteredIds, `${filteredIds.length} filtrelenmiş aksiyon`);
      }
    };
    $("btnRefreshAdoPreview").onclick = refreshAdoPreview;
    ["adoAreaInput", "adoIterationInput", "adoTagsInput", "adoIncludeMeetingTags", "adoIncludeAssigned", "adoOnlyNotExported"].forEach((id) => {
      $(id).addEventListener("change", refreshAdoPreview);
    });
    $("btnDownloadAdoCsv").onclick = async () => {
      try {
        const res = await api("/api/todos/export-ado-csv", { method: "POST", body: adoModalPayload(), raw: true });
        const blob = await res.blob();
        const count = res.headers.get("X-Exported-Count") || "";
        downloadBlob(blob, filenameFromResponse(res, "ado_pbi_import.csv"));
        closeModal("adoModal");
        toast(`${count} adet PBI CSV olarak indirildi`, "ok");
        await loadConfig();
        await loadTodos();
        if (state.selectedMeetingId && state.memoryView === "meetings") {
          loadMeetingDetail(state.selectedMeetingId);
          loadMemory();
        }
      } catch (e) { toast(e.message, "err"); }
    };

    // Hafıza ortak arama (hem Toplantılar hem Tüm Aksiyonlar birlikte güncellenir)
    const runUnifiedSearch = () => { loadMemory(); loadTodos(); };
    $("memorySearchInput").oninput = () => { clearTimeout(state.searchTimer); state.searchTimer = setTimeout(runUnifiedSearch, 240); };
    $("memorySearchInput").onkeydown = (e) => {
      if (e.key === "Enter") { clearTimeout(state.searchTimer); runUnifiedSearch(); }
      else if (e.key === "Escape") { $("btnMemoryClear").click(); }
    };
    $("btnMemorySearch").onclick = () => { clearTimeout(state.searchTimer); runUnifiedSearch(); };
    $("btnMemoryClear").onclick = () => {
      $("memorySearchInput").value = "";
      state.selectedTag = "";
      if ($("todoOwnerFilter")) $("todoOwnerFilter").value = "";
      if ($("todoAdoFilter")) $("todoAdoFilter").value = "";
      if ($("todoPriorityFilter")) $("todoPriorityFilter").value = "";
      runUnifiedSearch();
    };
    $("memoryShowArchived").onchange = loadMemory;

    $("btnOpenParquetExport").onclick = () => {
      if (state.selectedMeetingId) openParquetExportModal("meeting", String(state.selectedMeetingId));
      else openParquetExportModal("all", "");
    };
    $("pqScope").onchange = updatePqParamVisibility;
    $("btnRunParquetExport").onclick = async () => {
      const scope = $("pqScope").value;
      const body = {
        scope,
        meeting_id: scope === "meeting" ? state.selectedMeetingId : null,
        year_month: scope === "month" ? $("pqParamInput").value.trim() : null,
        year: scope === "year" ? $("pqParamInput").value.trim() : null,
        include_transcript: $("pqIncludeTranscript").checked,
        include_persona_notes: $("pqIncludePersona").checked,
        after: $("pqAfter").value,
      };
      try {
        const res = await api("/api/archive/export", { method: "POST", body, raw: true });
        const blob = await res.blob();
        downloadBlob(blob, filenameFromResponse(res, "toplantilar.parquet"));
        closeModal("parquetExportModal");
        toast(`${res.headers.get("X-Exported-Count") || ""} toplantı Parquet olarak indirildi`, "ok");
        loadMemory();
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnOpenParquetImport").onclick = () => { $("pqImportFile").value = ""; openModal("parquetImportModal"); };
    $("btnRunParquetImport").onclick = async () => {
      const file = $("pqImportFile").files[0];
      if (!file) return toast("Lütfen bir .parquet dosyası seçin.", "err");
      const fd = new FormData();
      fd.append("file", file);
      fd.append("overwrite", $("pqImportOverwrite").checked ? "true" : "false");
      try {
        const r = await api("/api/archive/import", { method: "POST", body: fd });
        closeModal("parquetImportModal");
        toast(`İçe aktarıldı: ${r.imported} yeni, ${r.replaced} güncellendi, ${r.skipped} atlandı`, "ok");
        loadMemory();
        loadPersonas();
      } catch (e) { toast(e.message, "err"); }
    };

    // Personalar
    $("personaSearchInput").oninput = renderPersonasList;
    $("personaSortToggle")?.querySelectorAll("button").forEach((b) => {
      b.onclick = () => {
        state.personaSort = b.dataset.psort;
        $("personaSortToggle").querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
        renderPersonasList();
      };
    });
    $("btnToggleNewPersona").onclick = () => $("newPersonaForm").classList.toggle("hidden");
    $("btnCancelNewPersona").onclick = () => $("newPersonaForm").classList.add("hidden");
    $("btnCreatePersona").onclick = async () => {
      const name = $("newPersonaName").value.trim();
      if (!name) return toast("Ad Soyad gerekli", "err");
      try {
        const res = await api("/api/personas", {
          method: "POST",
          body: {
            full_name: name,
            role_or_team: $("newPersonaRole").value,
            email: $("newPersonaEmail").value,
            aliases: $("newPersonaAliases").value,
          },
        });
        $("newPersonaName").value = $("newPersonaRole").value = $("newPersonaEmail").value = $("newPersonaAliases").value = "";
        $("newPersonaForm").classList.add("hidden");
        await loadPersonas();
        loadPersonaDetail(res.id);
        toast("Kişi oluşturuldu", "ok");
      } catch (e) { toast(e.message, "err"); }
    };
    $("btnOpenBulkPersona").onclick = () => { $("bulkPersonaInput").value = ""; openModal("personaBulkModal"); };
    $("btnRunBulkPersona").onclick = async () => {
      const text = $("bulkPersonaInput").value.trim();
      if (!text) return toast("Lütfen en az bir kişi satırı girin.", "err");
      try {
        const r = await api("/api/personas/bulk", { method: "POST", body: { text } });
        closeModal("personaBulkModal");
        await loadPersonas();
        toast(`${r.created} yeni kişi eklendi, ${r.updated} güncellendi`, "ok");
      } catch (e) { toast(e.message, "err"); }
    };
    $("btnConfirmMergePersona").onclick = async () => {
      const targetId = parseInt($("mergeTargetSelect").value, 10);
      if (!state.selectedPersonaId || !targetId) return;
      try {
        const r = await api(`/api/personas/${state.selectedPersonaId}/merge`, { method: "POST", body: { target_id: targetId } });
        closeModal("personaMergeModal");
        toast(`"${r.merged_from}" → "${r.merged_into}" ile birleştirildi`, "ok");
        await loadPersonas();
        loadPersonaDetail(targetId);
      } catch (e) { toast(e.message, "err"); }
    };

    // Ayarlar
    $("btnToggleAllSettings").onclick = () => {
      const items = Array.from(document.querySelectorAll("#tab-settings details.settings-acc"));
      const shouldOpen = items.some((d) => !d.open);
      items.forEach((d) => { d.open = shouldOpen; });
      $("btnToggleAllSettings").textContent = shouldOpen ? "Tümünü Kapat" : "Tümünü Aç";
    };
    $("btnNewLlmConfig").onclick = () => openLlmModal(null);
    $("cfgLlmProfile").onchange = () => {
      const prof = state.profiles[$("cfgLlmProfile").value];
      if (prof) {
        $("cfgLlmBaseUrl").value = prof.base_url || "";
        if (prof.model) $("cfgLlmModel").value = prof.model;
        if (!$("cfgLlmName").value.trim()) $("cfgLlmName").value = prof.label || "";
      }
    };
    $("btnAddGlossaryTerm").onclick = addGlossaryFromInput;
    $("cfgGlossaryInput").onkeydown = (e) => {
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); addGlossaryFromInput(); }
    };

    function collectLlmEditorPayload() {
      return {
        id: state.editingLlmId || "",
        name: $("cfgLlmName").value.trim(),
        profile: $("cfgLlmProfile").value,
        base_url: $("cfgLlmBaseUrl").value.trim(),
        model: $("cfgLlmModel").value.trim(),
        api_key: $("cfgLlmApiKey").value,
        clear_api_key: $("cfgClearApiKey").checked,
        temperature: parseFloat($("cfgLlmTemp").value || "0.2"),
        use_json_mode: $("cfgLlmJsonMode").checked,
      };
    }

    async function saveLlmConfig(setActive) {
      const entry = collectLlmEditorPayload();
      if (!entry.name) return toast("Konfigürasyon adı gerekli", "err");
      if (!entry.base_url) return toast("Base URL gerekli", "err");
      try {
        const res = await api("/api/config/llm-configs", { method: "POST", body: { config: entry, set_active: setActive } });
        state.editingLlmId = res.saved_id;
        closeModal("llmConfigModal");
        await loadConfig();
        toast(setActive ? `"${entry.name}" kaydedildi ve aktif yapıldı` : `"${entry.name}" kaydedildi`, "ok");
      } catch (e) { toast(e.message, "err"); }
    }

    $("btnSaveLlmConfig").onclick = () => saveLlmConfig(false);
    $("btnSaveActiveLlmConfig").onclick = () => saveLlmConfig(true);

    function collectSettingsPayload() {
      return {
        ado: {
          area_path: $("cfgAdoArea").value.trim(),
          iteration_path: $("cfgAdoIteration").value.trim(),
          default_tags: $("cfgAdoTags").value.trim(),
          include_meeting_tags: $("cfgAdoIncludeMeetingTags").checked,
          include_assigned_to: $("cfgAdoIncludeAssigned").checked,
        },
        audio: {
          mic_device: $("cfgAudioMic").value,
          loopback_device: $("cfgAudioLoop").value,
          whisper_model: $("cfgWhisperModel").value,
          language: $("cfgAudioLang").value,
          chunk_seconds: parseInt($("cfgChunkSec").value || "45", 10),
          stt_workers: parseInt($("cfgSttWorkers")?.value || "0", 10),
          default_capture_mode: $("cfgDefaultCaptureMode")?.value || "teams_rtt",
          save_transcript: $("cfgSaveTranscript").checked,
          enable_diarization: $("cfgEnableDiarization").checked,
        },
        user_name: $("cfgUserName").value.trim(),
        glossary: state.glossaryTerms.join(", "),
      };
    }

    $("btnSaveSettings").onclick = async () => {
      try {
        await api("/api/config", { method: "PUT", body: collectSettingsPayload() });
        await loadConfig();
        toast("Ayarlar kaydedildi", "ok");
      } catch (e) { toast(e.message, "err"); }
    };

    $("btnTestLlm").onclick = async () => {
      const out = $("llmTestResult");
      out.textContent = "LLM bağlantısı test ediliyor...";
      out.style.color = "var(--text-muted)";
      try {
        const res = await api("/api/config/test-llm", {
          method: "POST",
          body: { config_id: state.editingLlmId || null, llm: collectLlmEditorPayload() },
        });
        if (res.ok) {
          out.textContent = `✓ Bağlantı başarılı (${res.latency_ms} ms) — Model: ${res.model} — Yanıt: "${res.reply}"`;
          out.style.color = "#4ade80";
        } else {
          out.textContent = `✕ Bağlantı başarısız: ${res.error}`;
          out.style.color = "#fb7185";
        }
      } catch (e) {
        out.textContent = `✕ Hata: ${e.message}`;
        out.style.color = "#fb7185";
      }
    };

    $("btnFactoryReset").onclick = async () => {
      const confirmText = $("resetConfirmInput").value.trim();
      if (confirmText !== "SIFIRLA") return toast("Onaylamak için kutuya SIFIRLA yazın.", "err");
      try {
        await api("/api/system/factory-reset", { method: "POST", body: { confirm: confirmText, mode: $("resetMode").value } });
        $("resetConfirmInput").value = "";
        state.selectedMeetingId = null;
        state.selectedPersonaId = null;
        toast("Sıfırlama tamamlandı", "ok");
        await loadConfig();
        await pollStatus();
      } catch (e) { toast(e.message, "err"); }
    };
  }

  // ============================================================ Init
  async function boot() {
    try { applyTheme(localStorage.getItem("ma_theme") || "dark"); } catch {}
    initTabs();
    bindEvents();
    await Promise.all([loadConfig(), loadDevices(), pollStatus()]);
    connectWs();
    state.pollTimer = setInterval(pollStatus, 1800);
    setInterval(() => {
      if (state.sessionState === "idle" && (state.captureMode === "teams_rtt" || state.captureMode === "teams_hybrid") && !document.hidden) {
        checkTeamsStatus();
      }
    }, 5000);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
