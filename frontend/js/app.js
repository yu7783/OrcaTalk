/**
 * Main OrcaTalk client: WebSocket real-time hub, discrete bubble renderer,
 * read receipts, typing animation, and quick debug controls.
 */
(() => {
  const state = {
    activeCharacter: null,
    characters: [],
    messages: [],
    settings: {},
    schedules: {},
    lore: [],
    status: {},
    debugLogs: [],
    ws: null,
    wsConnected: false,
    reconnectAttempts: 0,
    charFilter: "all",
    searchQuery: "",
  };

  const dom = {
    sidebar: document.getElementById("char-sidebar"),
    sidebarBackdrop: document.getElementById("sidebar-backdrop"),
    charList: document.getElementById("character-list"),
    charSearch: document.getElementById("char-search"),
    charFilterBar: document.getElementById("char-filter-bar"),
    headerAvatar: document.getElementById("header-avatar"),
    headerName: document.getElementById("header-char-name"),
    headerSubtitle: document.getElementById("header-char-subtitle"),
    wsDot: document.getElementById("ws-status-dot"),
    levelBadge: document.getElementById("level-badge"),
    btnDebugToggle: document.getElementById("btn-debug-toggle"),
    btnSoundToggle: document.getElementById("btn-sound-toggle"),
    quickDebugBar: document.getElementById("quick-debug-bar"),
    debugBarStatus: document.getElementById("debug-bar-status"),
    chatScroll: document.getElementById("chat-scroll"),
    chatMessages: document.getElementById("chat-messages"),
    typingRow: document.getElementById("typing-row"),
    typingAvatar: document.getElementById("typing-avatar"),
    input: document.getElementById("message-input"),
    btnSend: document.getElementById("btn-send"),
    settingsModal: document.getElementById("settings-modal"),
    toastContainer: document.getElementById("toast-container"),
  };

  function showToast(msg) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    dom.toastContainer.appendChild(el);
    setTimeout(() => el.remove(), 2600);
  }

  async function api(url, options = {}) {
    const resp = await window.OrcaAuth.fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    if (!resp.ok) {
      const body = await resp.text();
      let detail = body;
      try {
        const parsed = JSON.parse(body).detail;
        if (parsed) detail = typeof parsed === "string" ? parsed : "入力内容を確認してください";
      } catch (_) {}
      const err = new Error(detail || `HTTP ${resp.status}`);
      err.status = resp.status;
      throw err;
    }
    return resp.json();
  }

  function applyAvatar(el, char) {
    if (!char) return;
    el.innerHTML = "";
    if (char.avatar_image) {
      const img = document.createElement("img");
      img.src = char.avatar_image;
      img.alt = char.name;
      el.appendChild(img);
    } else {
      el.style.background = char.avatar_color || "#2391a6";
      el.textContent = char.avatar_text || (char.name ? char.name[0] : "?");
    }
  }

  function formatTime(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr.slice(11, 16);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  function formatDateLabel(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return isoStr.slice(0, 10);
    const days = ["日", "月", "火", "水", "木", "金", "土"];
    return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 (${days[d.getDay()]})`;
  }

  function scrollToBottom() {
    requestAnimationFrame(() => {
      dom.chatScroll.scrollTop = dom.chatScroll.scrollHeight;
    });
  }

  function renderHeader() {
    const c = state.activeCharacter;
    if (!c) return;
    applyAvatar(dom.headerAvatar, c);
    applyAvatar(dom.typingAvatar, c);
    dom.headerName.textContent = c.name;
    dom.headerSubtitle.textContent = c.subtitle || c.current_mood || "オンライン";
    renderStatusUI();
  }

  function renderStatusUI() {
    const st = state.status || {};
    const sched = st.schedule || {};
    const level = sched.level || "Medium";

    dom.levelBadge.textContent = `${level} (${sched.time_str || "--:--"})`;
    dom.levelBadge.className = `level-badge level-${level.toLowerCase()}`;

    const isDebug = Boolean(state.settings?.debug_fast_mode);
    dom.btnDebugToggle.classList.toggle("active", isDebug);
    dom.quickDebugBar.classList.toggle("hidden", !isDebug);

    if (isDebug) {
      dom.debugBarStatus.textContent =
        `⚡ 高速モードON | 判定:${sched.slot_label || "-"} (${level}) | クールダウン残:${st.cooldown_remaining_minutes ?? 0}分 | 未返信:${st.proactive_unanswered_count ?? 0}`;
    }
  }

  function renderCharacterList() {
    dom.charList.innerHTML = "";
    const q = (state.searchQuery || "").trim().toLowerCase();
    state.characters.forEach((c) => {
      if (state.charFilter === "solo" && c.is_group) return;
      if (state.charFilter === "group" && !c.is_group) return;

      const lastMsg = c.last_message || {};
      const previewText = c.is_typing
        ? "入力中..."
        : lastMsg.content
        ? (lastMsg.sender_name ? `${lastMsg.sender_name}: ${lastMsg.content}` : lastMsg.content)
        : (c.subtitle || c.relationship_stage || "");

      if (q && !c.name.toLowerCase().includes(q) && !previewText.toLowerCase().includes(q)) {
        return;
      }

      const item = document.createElement("div");
      item.className = `char-item ${c.id === state.activeCharacter?.id ? "active" : ""}`;

      const av = document.createElement("div");
      av.className = "avatar-circle small";
      applyAvatar(av, c);

      const meta = document.createElement("div");
      meta.className = "char-item-meta";

      const top = document.createElement("div");
      top.className = "char-item-top";
      const nm = document.createElement("div");
      nm.className = "char-item-name";
      nm.textContent = c.name;
      top.appendChild(nm);

      if (c.is_group) {
        const gp = document.createElement("span");
        gp.className = "char-group-pill";
        gp.textContent = `${(c.member_ids || []).length}人`;
        top.appendChild(gp);
      }

      const ts = formatTime(lastMsg.created_at || "");
      if (ts) {
        const timeEl = document.createElement("span");
        timeEl.className = "char-item-time";
        timeEl.textContent = ts;
        top.appendChild(timeEl);
      }

      const bottom = document.createElement("div");
      bottom.className = "char-item-bottom";
      const sub = document.createElement("div");
      sub.className = "char-item-sub";
      sub.textContent = previewText.replace(/\n/g, " ");
      if (c.is_typing) {
        sub.style.color = "var(--accent-dark)";
        sub.style.fontWeight = "700";
      }
      bottom.appendChild(sub);

      const unread = Number(c.unread_count || 0);
      if (unread > 0) {
        const badge = document.createElement("span");
        badge.className = "char-unread-badge";
        badge.textContent = unread > 99 ? "99+" : String(unread);
        bottom.appendChild(badge);
      }

      meta.append(top, bottom);
      item.append(av, meta);
      item.addEventListener("click", () => activateCharacter(c.id));
      dom.charList.appendChild(item);
    });
  }

  function formatBytes(n) {
    if (n < 1024) return `${n} B`;
    return `${(n / 1024).toFixed(1)} KB`;
  }

  async function openAttachmentModal(att) {
    try {
      const data = await api(`/api/attachments/${encodeURIComponent(att.id)}`);
      const overlay = document.createElement("div");
      overlay.className = "modal-overlay";
      const card = document.createElement("div");
      card.className = "modal-card attachment-modal";
      const hdr = document.createElement("div");
      hdr.className = "modal-header";
      const title = document.createElement("h2");
      title.textContent = `📄 ${data.filename || att.filename}`;
      const closeBtn = document.createElement("button");
      closeBtn.className = "att-btn";
      closeBtn.textContent = "閉じる";
      closeBtn.addEventListener("click", () => overlay.remove());
      hdr.append(title, closeBtn);

      const pre = document.createElement("pre");
      pre.className = "attachment-pre";
      pre.textContent = data.content || "";

      const footer = document.createElement("div");
      footer.className = "attachment-modal-footer";
      const copyBtn = document.createElement("button");
      copyBtn.className = "att-btn primary";
      copyBtn.textContent = "📋 コピー";
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(data.content || "");
          showToast("コピーしました");
        } catch (_) {}
      });
      const dlBtn = document.createElement("button");
      dlBtn.className = "att-btn";
      dlBtn.textContent = "💾 保存";
      dlBtn.addEventListener("click", () => downloadAttachmentBlob(data.filename || att.filename, data.content || "", data.mime_type));
      footer.append(copyBtn, dlBtn);

      card.append(hdr, pre, footer);
      overlay.appendChild(card);
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) overlay.remove();
      });
      document.body.appendChild(overlay);
    } catch (err) {
      showToast(`ファイル読込エラー: ${err.message}`);
    }
  }

  function downloadAttachmentBlob(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType || "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function saveAttachmentFromCard(att) {
    try {
      const data = await api(`/api/attachments/${encodeURIComponent(att.id)}`);
      downloadAttachmentBlob(data.filename || att.filename, data.content || "", data.mime_type);
    } catch (err) {
      showToast(`保存エラー: ${err.message}`);
    }
  }

  function createMessageRow(msg, prevMsg) {
    const row = document.createElement("div");
    const isAssistant = msg.role === "assistant";
    const sameSenderAsPrev =
      prevMsg &&
      prevMsg.role === msg.role &&
      (prevMsg.created_at || "").slice(0, 10) === (msg.created_at || "").slice(0, 10) &&
      (prevMsg.sender_character_id || null) === (msg.sender_character_id || null);

    row.className = `msg-row ${msg.role}${isAssistant && sameSenderAsPrev ? " grouped" : ""}`;
    row.dataset.msgId = String(msg.id);

    const speakerProfile = msg.sender_name
      ? {
          id: msg.sender_character_id || 0,
          name: msg.sender_name,
          avatar_text: msg.sender_avatar_text || msg.sender_name.slice(0, 1),
          avatar_color: msg.sender_avatar_color || "#2391a6",
          avatar_image: msg.sender_avatar_image || "",
        }
      : state.activeCharacter;

    if (isAssistant && !sameSenderAsPrev) {
      const avatarSlot = document.createElement("div");
      avatarSlot.className = "msg-avatar-slot";
      const av = document.createElement("div");
      av.className = "avatar-circle small";
      applyAvatar(av, speakerProfile);
      avatarSlot.appendChild(av);
      row.appendChild(avatarSlot);
    }

    const col = document.createElement("div");
    col.className = "msg-content-col";

    if (isAssistant && !sameSenderAsPrev) {
      const sender = document.createElement("div");
      sender.className = "msg-sender-name";
      sender.textContent = speakerProfile?.name || "Character";
      col.appendChild(sender);
    }

    const wrap = document.createElement("div");
    wrap.className = "msg-bubble-wrap";

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    const att = msg.metadata && msg.metadata.attachment;
    if (att && att.id && att.filename) {
      bubble.classList.add("attachment-bubble");
      const card = document.createElement("div");
      card.className = "attachment-card";

      const head = document.createElement("div");
      head.className = "attachment-head";
      const extLabel = String(att.ext || ".md").replace(".", "").toUpperCase();
      const badge = document.createElement("span");
      badge.className = `attachment-badge ext-${extLabel.toLowerCase()}`;
      badge.textContent = extLabel;

      const info = document.createElement("div");
      info.className = "attachment-info";
      const fname = document.createElement("div");
      fname.className = "attachment-name";
      fname.textContent = att.filename;
      const sz = document.createElement("div");
      sz.className = "attachment-size";
      sz.textContent = formatBytes(Number(att.size_bytes || 0));
      info.append(fname, sz);
      head.append(badge, info);
      card.appendChild(head);

      const summary = att.summary || att.preview || "";
      if (summary) {
        const sumEl = document.createElement("div");
        sumEl.className = "attachment-summary";
        sumEl.textContent = summary;
        card.appendChild(sumEl);
      }

      const actions = document.createElement("div");
      actions.className = "attachment-actions";
      const openBtn = document.createElement("button");
      openBtn.className = "att-btn primary";
      openBtn.textContent = "📄 開く";
      openBtn.addEventListener("click", () => openAttachmentModal(att));
      const saveBtn = document.createElement("button");
      saveBtn.className = "att-btn";
      saveBtn.textContent = "💾 保存";
      saveBtn.addEventListener("click", () => saveAttachmentFromCard(att));
      actions.append(openBtn, saveBtn);
      card.appendChild(actions);
      bubble.appendChild(card);
    } else {
      bubble.textContent = msg.content;
    }

    const meta = document.createElement("div");
    meta.className = "msg-meta";

    if (!isAssistant) {
      const readSpan = document.createElement("span");
      readSpan.className = `read-label${msg.is_read ? " visible" : ""}`;
      readSpan.textContent = "既読";
      meta.appendChild(readSpan);
    } else {
      const saveBtn = document.createElement("button");
      saveBtn.className = "save-rag-btn";
      saveBtn.textContent = "＋記憶";
      saveBtn.title = "この発言を背景知識(RAG)に保存";
      saveBtn.addEventListener("click", () => saveBubbleToRag(msg));
      meta.appendChild(saveBtn);
    }

    const timeSpan = document.createElement("span");
    timeSpan.textContent = formatTime(msg.created_at);
    meta.appendChild(timeSpan);

    wrap.append(bubble, meta);
    col.appendChild(wrap);
    row.appendChild(col);
    return row;
  }

  function renderEmptyState() {
    const c = state.activeCharacter;
    if (!c) return;
    const card = document.createElement("div");
    card.className = "empty-state-card";

    const av = document.createElement("div");
    av.className = "avatar-circle empty-state-avatar";
    applyAvatar(av, c);

    const nm = document.createElement("div");
    nm.className = "empty-state-name";
    nm.textContent = c.name || "OrcaTalk";

    const sub = document.createElement("div");
    sub.className = "empty-state-sub";
    sub.textContent = c.subtitle || "オンライン";

    const hint = document.createElement("div");
    hint.className = "empty-state-hint";
    hint.textContent = "メッセージを送って会話を始めましょう";

    card.append(av, nm, sub, hint);
    dom.chatMessages.appendChild(card);
  }

  function renderAllMessages() {
    dom.chatMessages.innerHTML = "";
    if (!state.messages.length) {
      renderEmptyState();
      return;
    }
    let prevDate = "";
    let prevMsg = null;

    state.messages.forEach((msg) => {
      const dStr = (msg.created_at || "").slice(0, 10);
      if (dStr && dStr !== prevDate) {
        const div = document.createElement("div");
        div.className = "date-divider";
        div.textContent = formatDateLabel(msg.created_at);
        dom.chatMessages.appendChild(div);
        prevDate = dStr;
      }
      dom.chatMessages.appendChild(createMessageRow(msg, prevMsg));
      prevMsg = msg;
    });
    scrollToBottom();
  }

  function appendMessage(msg) {
    if (msg.character_id !== state.activeCharacter?.id) return;
    if (state.messages.some((m) => m.id === msg.id)) return;

    dom.chatMessages.querySelector(".empty-state-card")?.remove();

    const prevMsg = state.messages[state.messages.length - 1] || null;
    const prevDate = prevMsg ? (prevMsg.created_at || "").slice(0, 10) : "";
    const curDate = (msg.created_at || "").slice(0, 10);

    if (curDate && curDate !== prevDate) {
      const div = document.createElement("div");
      div.className = "date-divider";
      div.textContent = formatDateLabel(msg.created_at);
      dom.chatMessages.appendChild(div);
    }

    state.messages.push(msg);
    dom.chatMessages.appendChild(createMessageRow(msg, prevMsg));
    scrollToBottom();
  }

  function alertIncoming(msg, char) {
    if (msg.role !== "assistant" || char?.is_muted) return;
    window.OrcaSound.playMessageChime();
    const body = msg.sender_name && char?.is_group ? `${msg.sender_name}: ${msg.content}` : msg.content;
    window.OrcaSound.notifyBackground(char?.name || msg.sender_name || "OrcaTalk", body);
  }

  // Tell the hub (and thereby the user's other devices) that the open chat was read.
  function markActiveSeen() {
    const c = state.activeCharacter;
    if (!c || document.hidden) return;
    const summary = state.characters.find((x) => x.id === c.id);
    if (!summary || !Number(summary.unread_count || 0)) return;
    summary.unread_count = 0;
    renderCharacterList();
    api(`/api/characters/${c.id}/seen`, { method: "POST" }).catch(() => {});
  }

  // Live status events describe the hub's active character, which can differ from the
  // chat open here. Take over only the shared fields in that case.
  function applyStatus(st) {
    if (!st) return;
    if (st.character_id === state.activeCharacter?.id) {
      state.status = st;
      return;
    }
    const shared = { ...(state.status || {}), schedule: st.schedule, debug_fast_mode: st.debug_fast_mode };
    Object.keys(st)
      .filter((k) => k.startsWith("boost_"))
      .forEach((k) => { shared[k] = st[k]; });
    state.status = shared;
  }

  function markReadInUI(messageIds) {
    const idSet = new Set(messageIds || []);
    let changed = false;
    state.messages.forEach((m) => {
      if (idSet.has(m.id) && !m.is_read) {
        m.is_read = true;
        changed = true;
        const row = dom.chatMessages.querySelector(`.msg-row[data-msg-id="${m.id}"]`);
        const lbl = row?.querySelector(".read-label");
        if (lbl) lbl.classList.add("visible");
      }
    });
    if (changed) {
      window.OrcaSound.playReadTick();
    }
  }

  function setTyping(isTyping) {
    dom.typingRow.classList.toggle("hidden", !isTyping);
    if (isTyping) scrollToBottom();
  }

  async function saveBubbleToRag(msg) {
    const title = prompt("RAG記憶のタイトルを入力", `${state.activeCharacter.name}との会話メモ`);
    if (!title) return;
    const keywords = prompt("検索キーワード（カンマ区切り）", "");
    await api("/api/lore", {
      method: "POST",
      body: JSON.stringify({
        character_id: state.activeCharacter.id,
        title: title.trim(),
        category: "会話の記憶",
        keywords: (keywords || "").trim(),
        content: msg.content,
        priority: 6,
        always_include: false,
        enabled: true,
      }),
    });
    await refreshLore();
    showToast("背景知識(RAG)に保存しました");
  }

  // ------------------------------------------------------------------
  // WebSocket Connection
  // ------------------------------------------------------------------
  let reconnectTimer = null;

  function disconnectWebSocket() {
    clearTimeout(reconnectTimer);
    const ws = state.ws;
    state.ws = null;
    state.wsConnected = false;
    dom.wsDot.className = "ws-dot offline";
    if (ws) {
      ws.onmessage = null;
      ws.onclose = null;
      ws.close();
    }
  }

  function connectWebSocket() {
    disconnectWebSocket();
    const ws = new WebSocket(window.OrcaAuth.wsUrl());
    let opened = false;
    state.ws = ws;

    ws.onopen = () => {
      opened = true;
      state.wsConnected = true;
      state.reconnectAttempts = 0;
      dom.wsDot.className = "ws-dot online";
    };

    ws.onmessage = (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch (_) {
        return;
      }

      if (data.type === "init_state") {
        applyStatus(data.status);
        renderStatusUI();
        if (data.debug_logs) state.debugLogs = data.debug_logs;
        resync().catch(() => {});
      } else if (data.type === "message" && data.message) {
        const m = data.message;
        const target = state.characters.find((c) => c.id === m.character_id);
        if (target) {
          target.last_message = {
            id: m.id,
            role: m.role,
            content: m.content || "",
            created_at: m.created_at || "",
            sender_character_id: m.sender_character_id,
            sender_name: m.sender_name || "",
          };
          if (m.role === "assistant") {
            target.unread_count = Number(data.unread_count ?? (Number(target.unread_count || 0) + 1));
          }
          state.characters.sort((a, b) => {
            const ha = a.last_message ? 1 : 0;
            const hb = b.last_message ? 1 : 0;
            if (ha !== hb) return hb - ha;
            const ta = a.last_message?.created_at || "";
            const tb = b.last_message?.created_at || "";
            if (ta !== tb) return tb.localeCompare(ta);
            return a.id - b.id;
          });
          renderCharacterList();
        }
        appendMessage(m);
        alertIncoming(m, target);
        if (m.character_id === state.activeCharacter?.id) markActiveSeen();
      } else if (data.type === "character_seen") {
        const target = state.characters.find((c) => c.id === data.character_id);
        if (target) {
          target.unread_count = 0;
          renderCharacterList();
        }
      } else if (data.type === "read") {
        if (data.character_id === state.activeCharacter?.id) {
          markReadInUI(data.message_ids);
        }
      } else if (data.type === "typing") {
        if (data.character_id === state.activeCharacter?.id) {
          setTyping(Boolean(data.status));
        }
      } else if (data.type === "settings_updated") {
        state.settings = data.settings || state.settings;
        applyStatus(data.status);
        renderStatusUI();
      } else if (data.type === "schedules_updated") {
        state.schedules = data.schedules || state.schedules;
        applyStatus(data.status);
        renderStatusUI();
      } else if (data.type === "history_cleared") {
        if (data.character_id === state.activeCharacter?.id) {
          state.messages = [];
          renderAllMessages();
          setTyping(false);
        }
      } else if (data.type === "debug_log" && data.entry) {
        state.debugLogs.push(data.entry);
        if (state.debugLogs.length > 100) state.debugLogs.shift();
        const debugPanel = document.getElementById("tab-debug");
        if (
          !dom.settingsModal.classList.contains("hidden") &&
          debugPanel.classList.contains("active")
        ) {
          window.OrcaSettings.renderDebugTab();
        }
      } else if (data.type === "characters_updated") {
        if (Array.isArray(data.characters)) {
          applyCharacterList(data.characters);
        } else {
          refreshCharacters().catch(() => {});
        }
      } else if (data.type === "error") {
        setTyping(false);
        showToast(data.message || "エラーが発生しました");
      }
    };

    ws.onclose = (event) => {
      state.wsConnected = false;
      dom.wsDot.className = "ws-dot offline";
      const wait = Math.min(1000 * 2 ** state.reconnectAttempts, 10000);
      state.reconnectAttempts += 1;
      reconnectTimer = setTimeout(connectWebSocket, wait);
      // 4401: the PC revoked this device. A rejected handshake only reports 1006, like any
      // other failure. Ask the REST API: its 401 opens the pairing screen and stops this retry.
      if (!opened || event.code === 4401) api("/api/schedule/status").catch(() => {});
    };
  }

  // ------------------------------------------------------------------
  // Actions
  // ------------------------------------------------------------------
  async function sendMessage() {
    window.OrcaSound.unlock();
    const text = dom.input.value.trim();
    if (!text || !state.activeCharacter) return;

    dom.input.value = "";
    dom.input.style.height = "auto";

    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(
        JSON.stringify({
          type: "send_message",
          character_id: state.activeCharacter.id,
          text,
        })
      );
    } else {
      try {
        const res = await api("/api/messages", {
          method: "POST",
          body: JSON.stringify({
            character_id: state.activeCharacter.id,
            text,
          }),
        });
        if (res.message) appendMessage(res.message);
      } catch (err) {
        // Give the text back instead of losing it.
        if (!dom.input.value) dom.input.value = text;
        showToast(`送信できませんでした: ${err.message}`);
      }
    }
  }

  // Catch up on everything that happened while the WebSocket was down.
  async function resync() {
    await refreshCharacters();
    const cid = state.activeCharacter?.id;
    if (!cid) return;
    const [msgRes, stRes] = await Promise.all([
      api(`/api/messages?character_id=${cid}`),
      api(`/api/schedule/status?character_id=${cid}`),
    ]);
    if (cid !== state.activeCharacter?.id) return;
    const sig = (list) => list.map((m) => `${m.id}:${m.is_read ? 1 : 0}`).join();
    if (sig(msgRes.messages) !== sig(state.messages)) {
      state.messages = msgRes.messages;
      renderAllMessages();
    }
    state.status = stRes.status;
    renderStatusUI();
    setTyping(Boolean(stRes.status?.typing));
    markActiveSeen();
  }

  async function bootstrap() {
    const data = await api("/api/bootstrap");
    state.activeCharacter = data.active_character;
    state.characters = data.characters;
    state.messages = data.messages;
    state.settings = data.settings;
    state.schedules = data.schedules;
    state.lore = data.lore;
    state.status = data.status;
    state.debugLogs = data.debug_logs || [];

    renderHeader();
    renderCharacterList();
    renderAllMessages();
    setTyping(Boolean(state.status?.typing));
  }

  async function refreshCharacters() {
    const res = await api("/api/characters");
    applyCharacterList(res.characters, res.active_character);
  }

  // The chat open in this window stays open even if another device switches characters.
  function applyCharacterList(characters, serverActive = null) {
    state.characters = characters;
    const current = characters.find((c) => c.id === state.activeCharacter?.id);
    if (current) {
      state.activeCharacter = current;
    } else {
      const next = serverActive || characters[0];
      if (next) activateCharacter(next.id).catch((err) => showToast(err.message));
    }
    renderHeader();
    renderCharacterList();
  }

  async function refreshLore() {
    if (!state.activeCharacter) return;
    const res = await api(`/api/lore?character_id=${state.activeCharacter.id}`);
    state.lore = res.lore;
  }

  let activateSeq = 0;
  async function activateCharacter(id) {
    const seq = ++activateSeq;
    const res = await api(`/api/characters/${id}/activate`, { method: "POST" });
    if (seq !== activateSeq) return; // a later click won
    state.activeCharacter = res.character;
    state.messages = res.messages;
    state.lore = res.lore;
    state.status = res.status;
    const summary = state.characters.find((c) => c.id === id);
    if (summary) summary.unread_count = 0;
    renderHeader();
    renderCharacterList();
    renderAllMessages();
    setTyping(Boolean(res.status?.typing));
    closeMobileSidebar();
  }

  async function createNewCharacter() {
    const name = prompt("新しいキャラクターの名前を入力してください");
    if (!name || !name.trim()) return;
    await api("/api/characters", {
      method: "POST",
      body: JSON.stringify({
        name: name.trim(),
        subtitle: "よろしくね！",
        user_name: "あなた",
        persona: `${name.trim()}として親しみやすいチャット口調で自然に会話する。`,
        activate: true,
      }),
    });
    await bootstrap();
    showToast(`「${name.trim()}」を作成しました`);
  }

  async function triggerProactive(mode = "initial") {
    showToast("自発メッセージを生成中...");
    const res = await api("/api/debug/proactive", {
      method: "POST",
      body: JSON.stringify({
        character_id: state.activeCharacter?.id,
        mode,
      }),
    });
    if (!res.count) {
      showToast("メッセージが生成されませんでした（llama-serverを確認してください）");
    }
    const stRes = await api(`/api/schedule/status?character_id=${state.activeCharacter?.id}`);
    state.status = stRes.status;
    renderStatusUI();
  }

  function closeMobileSidebar() {
    dom.sidebar.classList.remove("open");
    dom.sidebarBackdrop.classList.add("hidden");
  }

  function updateSoundIcon() {
    if (window.OrcaSound.isEnabled()) {
      dom.btnSoundToggle.innerHTML =
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>';
    } else {
      dom.btnSoundToggle.innerHTML =
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M13.73 21a2 2 0 0 1-3.46 0"/><path d="M18.63 13A17.89 17.89 0 0 1 18 8"/><path d="M6.26 6.26A5.86 5.86 0 0 0 6 8c0 7-3 9-3 9h14"/><path d="M18 8a6 6 0 0 0-9.33-5"/><line x1="2" y1="2" x2="22" y2="22"/></svg>';
    }
  }

  // ------------------------------------------------------------------
  // Event Wiring
  // ------------------------------------------------------------------
  function bindEvents() {
    // Most actions are fire-and-forget event handlers: surface their failures.
    window.addEventListener("unhandledrejection", (e) => {
      console.error(e.reason);
      if (e.reason?.status === 401) return; // the pairing screen is already showing
      showToast(`エラー: ${e.reason?.message || "処理に失敗しました"}`);
    });
    document.addEventListener("visibilitychange", markActiveSeen);

    dom.charSearch?.addEventListener("input", () => {
      state.searchQuery = dom.charSearch.value || "";
      renderCharacterList();
    });

    dom.charFilterBar?.addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-pill");
      if (!btn) return;
      state.charFilter = btn.dataset.filter || "all";
      dom.charFilterBar.querySelectorAll(".filter-pill").forEach((b) => {
        b.classList.toggle("active", b === btn);
      });
      renderCharacterList();
    });

    dom.btnSend.addEventListener("click", sendMessage);

    dom.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        sendMessage();
      }
    });

    dom.input.addEventListener("input", () => {
      dom.input.style.height = "auto";
      dom.input.style.height = `${Math.min(dom.input.scrollHeight, 120)}px`;
    });

    dom.btnDebugToggle.addEventListener("click", async () => {
      const next = !Boolean(state.settings?.debug_fast_mode);
      const res = await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ debug_fast_mode: next }),
      });
      state.settings = res.settings;
      state.status = res.status;
      renderStatusUI();
      showToast(next ? "⚡ デバッグ高速化モード ON" : "デバッグ高速化モード OFF");
    });

    dom.btnSoundToggle.addEventListener("click", () => {
      const on = window.OrcaSound.toggle();
      updateSoundIcon();
      showToast(on ? "着信音 ON" : "着信音 OFF");
    });

    document.getElementById("btn-quick-proactive").addEventListener("click", () => {
      triggerProactive("initial");
    });
    document.getElementById("btn-quick-followup").addEventListener("click", () => {
      triggerProactive("followup");
    });
    document.getElementById("btn-open-debug-tab").addEventListener("click", () => {
      dom.settingsModal.classList.remove("hidden");
      window.OrcaSettings.switchTab("debug");
    });

    document.getElementById("btn-settings-open").addEventListener("click", () => {
      dom.settingsModal.classList.remove("hidden");
      window.OrcaSettings.renderAll();
    });
    document.getElementById("btn-settings-close").addEventListener("click", () => {
      dom.settingsModal.classList.add("hidden");
    });
    dom.settingsModal.addEventListener("click", (e) => {
      if (e.target === dom.settingsModal) dom.settingsModal.classList.add("hidden");
    });

    document.getElementById("btn-sidebar-toggle").addEventListener("click", () => {
      dom.sidebar.classList.add("open");
      dom.sidebarBackdrop.classList.remove("hidden");
    });
    document.getElementById("btn-sidebar-close").addEventListener("click", closeMobileSidebar);
    dom.sidebarBackdrop.addEventListener("click", closeMobileSidebar);

    document.getElementById("btn-new-char-quick").addEventListener("click", createNewCharacter);
    document.getElementById("btn-clear-history").addEventListener("click", async () => {
      if (!state.activeCharacter) return;
      if (!confirm(`「${state.activeCharacter.name}」のトーク履歴を削除しますか？`)) return;
      await api(`/api/messages?character_id=${state.activeCharacter.id}`, {
        method: "DELETE",
      });
      showToast("履歴をリセットしました");
    });

    // Periodic status refresh every 30s so level badge & cooldown stay live
    setInterval(async () => {
      if (!state.activeCharacter || window.OrcaAuth.isPairing()) return;
      try {
        const res = await api(`/api/schedule/status?character_id=${state.activeCharacter.id}`);
        state.status = res.status;
        renderStatusUI();
      } catch (_) {}
    }, 30000);
  }

  async function start() {
    try {
      await bootstrap();
    } catch (err) {
      if (err.status === 401) return; // the pairing screen calls start() again
      console.error(err);
      showToast("初期化に失敗しました");
      return;
    }
    connectWebSocket();
  }

  async function init() {
    updateSoundIcon();
    bindEvents();
    window.OrcaAuth.init({ onRequired: disconnectWebSocket, onPaired: start });
    window.OrcaSettings.init(state, {
      api,
      bootstrap,
      refreshCharacters,
      refreshLore,
      createNewCharacter,
      triggerProactive,
      onStatusUpdated: () => renderStatusUI(),
      toast: showToast,
    });
    window.WorldStoreUI?.init({
      onInstalled: async (res) => {
        if (Array.isArray(res?.characters)) {
          applyCharacterList(res.characters);
        } else {
          await refreshCharacters();
        }
        showToast("ワールド・キャラを追加しました");
      },
    });

    await start();

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  init().catch((err) => {
    console.error(err);
    showToast("初期化に失敗しました");
  });
})();
