/**
 * Settings, Schedule Editor, Character & Roleplay, Hybrid RAG, and Debug Panel UI.
 */
window.OrcaSettings = (() => {
  let stateRef = null;
  let callbacks = {};
  let editingLoreId = null;

  // An empty number field means "leave unchanged", not 0 (undefined keys are not sent).
  function numValue(id) {
    const raw = document.getElementById(id).value.trim();
    return raw === "" || !Number.isFinite(Number(raw)) ? undefined : Number(raw);
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const api = (...args) => callbacks.api(...args);

  function init(sharedState, cbs) {
    stateRef = sharedState;
    callbacks = cbs;

    document.getElementById("settings-tabs").addEventListener("click", (e) => {
      const btn = e.target.closest(".tab-btn");
      if (!btn) return;
      switchTab(btn.dataset.tab);
    });
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    renderActiveTab(tabName);
  }

  function renderAll() {
    const activeTabBtn = document.querySelector(".tab-btn.active");
    renderActiveTab(activeTabBtn ? activeTabBtn.dataset.tab : "schedule");
  }

  function renderActiveTab(tabName) {
    if (!stateRef) return;
    if (tabName === "schedule") renderScheduleTab();
    else if (tabName === "character") renderCharacterTab();
    else if (tabName === "rag") renderRagTab();
    else if (tabName === "llm") renderLlmTab();
    else if (tabName === "debug") renderDebugTab();
  }

  // ------------------------------------------------------------------
  // 1. Schedule & Proactive Tab
  // ------------------------------------------------------------------
  function renderScheduleTab() {
    const container = document.getElementById("tab-schedule");
    const schedules = stateRef.schedules || {};
    const settings = stateRef.settings || {};

    const groups = [
      { key: "weekday", title: "月〜金（平日）※論理1日 05:00〜29:00(翌05:00)" },
      { key: "saturday", title: "土曜日 ※論理1日 05:00〜29:00(翌05:00)" },
      { key: "sunday", title: "日曜日 ※24:00〜29:00 は日曜深夜(月曜未明)" },
    ];

    let html = `<div class="panel-card">
      <h3>活動スケジュール設定（曜日×時間帯）
        <div class="btn-row">
          <button id="btn-sched-reset" class="btn-secondary">デフォルトに戻す</button>
          <button id="btn-sched-save" class="btn-primary">スケジュール保存</button>
        </div>
      </h3>`;

    groups.forEach((g) => {
      const slots = schedules[g.key] || [];
      html += `<div style="margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <strong style="font-size:13px;">${esc(g.title)}</strong>
          <button class="btn-secondary btn-add-slot" data-group="${g.key}">＋ 時間帯追加</button>
        </div>
        <div id="slots-${g.key}">`;

      slots.forEach((slot, idx) => {
        html += `<div class="slot-row" data-group="${g.key}" data-idx="${idx}">
          <input type="text" class="slot-start" value="${esc(slot.start)}" placeholder="05:00" title="開始時刻" />
          <input type="text" class="slot-end" value="${esc(slot.end)}" placeholder="07:00" title="終了時刻(29:00まで)" />
          <select class="slot-level">
            <option value="High" ${slot.level === "High" ? "selected" : ""}>High</option>
            <option value="Medium" ${slot.level === "Medium" ? "selected" : ""}>Medium</option>
            <option value="Low" ${slot.level === "Low" ? "selected" : ""}>Low</option>
          </select>
          <input type="text" class="slot-label" value="${esc(slot.label || "")}" placeholder="ラベル" />
          <input type="text" class="slot-context" value="${esc(slot.context || "")}" placeholder="時間帯コンテキスト" />
          <button class="btn-danger btn-del-slot" title="削除">✕</button>
        </div>`;
      });
      html += `</div></div>`;
    });
    html += `</div>`;

    html += `<div class="panel-card">
      <h3>能動チャット（自発メッセージ）＆ラリー設定</h3>
      <div class="form-grid">
        <div class="form-field">
          <label>自発メッセージを有効にする</label>
          <select id="set-proactive-enabled">
            <option value="true" ${settings.proactive_enabled ? "selected" : ""}>有効</option>
            <option value="false" ${!settings.proactive_enabled ? "selected" : ""}>無効</option>
          </select>
        </div>
        <div class="form-field">
          <label>ラリー判定時間（分）</label>
          <input id="set-rally-min" type="number" min="1" max="60" value="${esc(settings.rally_window_minutes)}" />
        </div>
        <div class="form-field">
          <label>自発抽選間隔（分）</label>
          <input id="set-pro-interval" type="number" step="0.5" min="0.5" max="120" value="${esc(settings.proactive_check_interval_minutes)}" />
        </div>
        <div class="form-field">
          <label>クールダウン（分）</label>
          <input id="set-pro-cooldown" type="number" min="5" max="360" value="${esc(settings.proactive_cooldown_minutes)}" />
        </div>
        <div class="form-field">
          <label>High 抽選確率 (0〜1)</label>
          <input id="set-prob-high" type="number" step="0.01" min="0" max="1" value="${esc(settings.proactive_prob_high)}" />
        </div>
        <div class="form-field">
          <label>Medium 抽選確率 (0〜1)</label>
          <input id="set-prob-med" type="number" step="0.005" min="0" max="1" value="${esc(settings.proactive_prob_medium)}" />
        </div>
        <div class="form-field">
          <label>Low 抽選確率 (0〜1)</label>
          <input id="set-prob-low" type="number" step="0.005" min="0" max="1" value="${esc(settings.proactive_prob_low)}" />
        </div>
        <div class="form-field">
          <label>追撃メッセージ確率 (6〜72h未返信時)</label>
          <input id="set-prob-follow" type="number" step="0.01" min="0" max="1" value="${esc(settings.proactive_followup_prob)}" />
        </div>
      </div>
      <button id="btn-proactive-save" class="btn-primary">能動・ラリー設定を保存</button>
    </div>`;

    container.innerHTML = html;

    container.querySelectorAll(".btn-add-slot").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = btn.dataset.group;
        stateRef.schedules[g].push({
          start: "12:00",
          end: "13:00",
          level: "Medium",
          label: "新規時間帯",
          context: "カスタム時間帯",
        });
        renderScheduleTab();
      });
    });

    container.querySelectorAll(".btn-del-slot").forEach((btn) => {
      btn.addEventListener("click", () => {
        const row = btn.closest(".slot-row");
        const g = row.dataset.group;
        const idx = Number(row.dataset.idx);
        stateRef.schedules[g].splice(idx, 1);
        renderScheduleTab();
      });
    });

    document.getElementById("btn-sched-save").addEventListener("click", async () => {
      const payload = {};
      ["weekday", "saturday", "sunday"].forEach((g) => {
        payload[g] = [];
        container.querySelectorAll(`.slot-row[data-group="${g}"]`).forEach((row) => {
          payload[g].push({
            start: row.querySelector(".slot-start").value.trim(),
            end: row.querySelector(".slot-end").value.trim(),
            level: row.querySelector(".slot-level").value,
            label: row.querySelector(".slot-label").value.trim(),
            context: row.querySelector(".slot-context").value.trim(),
          });
        });
      });
      const res = await api("/api/schedules", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      stateRef.schedules = res.schedules;
      stateRef.status = res.status;
      callbacks.onStatusUpdated?.();
      callbacks.toast("スケジュールを保存しました");
    });

    document.getElementById("btn-sched-reset").addEventListener("click", async () => {
      const res = await api("/api/schedules/reset", { method: "POST" });
      stateRef.schedules = res.schedules;
      stateRef.status = res.status;
      renderScheduleTab();
      callbacks.onStatusUpdated?.();
      callbacks.toast("デフォルトスケジュールに戻しました");
    });

    document.getElementById("btn-proactive-save").addEventListener("click", async () => {
      const patch = {
        proactive_enabled: document.getElementById("set-proactive-enabled").value === "true",
        rally_window_minutes: numValue("set-rally-min"),
        proactive_check_interval_minutes: numValue("set-pro-interval"),
        proactive_cooldown_minutes: numValue("set-pro-cooldown"),
        proactive_prob_high: numValue("set-prob-high"),
        proactive_prob_medium: numValue("set-prob-med"),
        proactive_prob_low: numValue("set-prob-low"),
        proactive_followup_prob: numValue("set-prob-follow"),
      };
      await saveSettingsPatch(patch);
    });
  }

  // ------------------------------------------------------------------
  // 2. Character & Roleplay Tab
  // ------------------------------------------------------------------
  function renderCharacterTab(draft = null) {
    const container = document.getElementById("tab-character");
    const c = draft || stateRef.activeCharacter;
    if (!c) return;

    const examples = c.example_dialogues || [];
    const seedsText = (c.topic_seeds || []).join("\n");

    let html = `<div class="panel-card">
      <h3>キャラクター・ロールプレイ設定（現在: ${esc(c.name)}）
        <div class="btn-row">
          <button id="btn-char-new" class="btn-secondary">＋ 新規作成</button>
          <button id="btn-char-delete" class="btn-danger">削除</button>
        </div>
      </h3>
      <div class="form-grid">
        <div class="form-field">
          <label>キャラクター名</label>
          <input id="char-name" type="text" value="${esc(c.name)}" />
        </div>
        <div class="form-field">
          <label>ステータスメッセージ（ひとこと）</label>
          <input id="char-subtitle" type="text" value="${esc(c.subtitle)}" />
        </div>
        <div class="form-field">
          <label>ユーザーへの呼び名</label>
          <input id="char-user-name" type="text" value="${esc(c.user_name)}" />
        </div>
        <div class="form-field">
          <label>関係性ステージ</label>
          <input id="char-rel" type="text" value="${esc(c.relationship_stage)}" />
        </div>
        <div class="form-field">
          <label>現在の気分</label>
          <input id="char-mood" type="text" value="${esc(c.current_mood)}" />
        </div>
        <div class="form-field">
          <label>現在のシチュエーション</label>
          <input id="char-scenario" type="text" value="${esc(c.current_scenario)}" />
        </div>
        ${c.is_group ? "" : `<div class="form-field">
          <label>記憶力（過去の会話の思い出し方）</label>
          <select id="char-memory">
            <option value="auto" ${!["normal", "perfect"].includes(c.memory_mode) ? "selected" : ""}>自動（人格の説明から判定）</option>
            <option value="normal" ${c.memory_mode === "normal" ? "selected" : ""}>ふつう（古いことほど、ぼやける）</option>
            <option value="perfect" ${c.memory_mode === "perfect" ? "selected" : ""}>完全記憶（要約せず、言葉も日時も正確）</option>
          </select>
        </div>`}
        <div class="form-field">
          <label>アイコン文字・背景色</label>
          <div style="display:flex;gap:6px;">
            <input id="char-avatar-text" type="text" maxlength="2" style="width:64px;" value="${esc(c.avatar_text)}" />
            <input id="char-avatar-color" type="color" style="width:56px;padding:2px;" value="${esc(c.avatar_color || "#2391a6")}" />
          </div>
        </div>
        <div class="form-field">
          <label>アイコン画像アップロード（任意）</label>
          <div style="display:flex;gap:6px;align-items:center;">
            <input id="char-avatar-file" type="file" accept="image/*" style="flex:1;" />
            <button id="btn-clear-avatar-img" class="btn-secondary" style="padding:5px 8px;">解除</button>
          </div>
        </div>
      </div>

      <div class="form-field">
        <label>キャラクター人格・口調プロンプト（簡潔・明確推奨）</label>
        <textarea id="char-persona" style="min-height:110px;">${esc(c.persona)}</textarea>
      </div>

      <div class="form-field">
        <label>キャラ固有の自発話題シード（1行につき1つ）</label>
        <textarea id="char-seeds">${esc(seedsText)}</textarea>
      </div>

      <div style="margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
          <label style="font-size:12px;font-weight:700;color:var(--text-sub);">話し方サンプル会話（Few-shot / 改行で複数吹き出し表現）</label>
          <button id="btn-add-example" class="btn-secondary">＋ 例を追加</button>
        </div>
        <div id="char-examples">`;

    examples.forEach((ex, i) => {
      html += `<div class="lore-card example-pair" data-idx="${i}">
        <div class="form-field">
          <label>ユーザー発言</label>
          <input type="text" class="ex-user" value="${esc(ex.user)}" />
        </div>
        <div class="form-field">
          <label>キャラ返信（\\nで吹き出し分割）</label>
          <textarea class="ex-assistant">${esc(ex.assistant)}</textarea>
        </div>
        <button class="btn-danger btn-del-example">この例を削除</button>
      </div>`;
    });

    html += `</div></div>
      <button id="btn-char-save" class="btn-primary">キャラクター設定を保存</button>
    </div>`;

    container.innerHTML = html;

    let pendingAvatarImage = c.avatar_image || "";

    document.getElementById("char-avatar-file").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        const img = new Image();
        img.onload = () => {
          const canvas = document.createElement("canvas");
          const size = 160;
          canvas.width = size;
          canvas.height = size;
          const ctx = canvas.getContext("2d");
          const minDim = Math.min(img.width, img.height);
          const sx = (img.width - minDim) / 2;
          const sy = (img.height - minDim) / 2;
          ctx.drawImage(img, sx, sy, minDim, minDim, 0, 0, size, size);
          pendingAvatarImage = canvas.toDataURL("image/jpeg", 0.82);
          callbacks.toast("画像を読み込みました（保存ボタンで反映）");
        };
        img.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    });

    document.getElementById("btn-clear-avatar-img").addEventListener("click", () => {
      pendingAvatarImage = "";
      callbacks.toast("画像を解除しました（保存で反映）");
    });

    // Current form contents, so adding/removing an example keeps unsaved edits.
    function readForm() {
      return {
        ...c,
        ...formPayload(),
        example_dialogues: [...container.querySelectorAll(".example-pair")].map((pair) => ({
          user: pair.querySelector(".ex-user").value,
          assistant: pair.querySelector(".ex-assistant").value,
        })),
      };
    }

    document.getElementById("btn-add-example").addEventListener("click", () => {
      const next = readForm();
      next.example_dialogues.push({ user: "", assistant: "" });
      renderCharacterTab(next);
    });

    container.querySelectorAll(".btn-del-example").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.closest(".example-pair").dataset.idx);
        const next = readForm();
        next.example_dialogues.splice(idx, 1);
        renderCharacterTab(next);
      });
    });

    function formPayload() {
      return {
        name: document.getElementById("char-name").value.trim(),
        subtitle: document.getElementById("char-subtitle").value.trim(),
        user_name: document.getElementById("char-user-name").value.trim(),
        relationship_stage: document.getElementById("char-rel").value.trim(),
        current_mood: document.getElementById("char-mood").value.trim(),
        current_scenario: document.getElementById("char-scenario").value.trim(),
        memory_mode: document.getElementById("char-memory")?.value,
        avatar_text: document.getElementById("char-avatar-text").value.trim(),
        avatar_color: document.getElementById("char-avatar-color").value,
        avatar_image: pendingAvatarImage,
        persona: document.getElementById("char-persona").value.trim(),
        topic_seeds: document
          .getElementById("char-seeds")
          .value.split("\n")
          .map((s) => s.trim())
          .filter(Boolean),
      };
    }

    document.getElementById("btn-char-save").addEventListener("click", async () => {
      const payload = formPayload();
      if (!payload.name || !payload.persona) {
        callbacks.toast("キャラクター名と人格プロンプトは必須です");
        return;
      }
      payload.example_dialogues = readForm()
        .example_dialogues.map((ex) => ({ user: ex.user.trim(), assistant: ex.assistant.trim() }))
        .filter((ex) => ex.user && ex.assistant);
      const res = await api(`/api/characters/${c.id}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      stateRef.activeCharacter = res.character;
      await callbacks.refreshCharacters();
      callbacks.toast("キャラクター設定を保存しました");
    });

    document.getElementById("btn-char-new").addEventListener("click", async () => {
      await callbacks.createNewCharacter();
      renderCharacterTab();
    });

    document.getElementById("btn-char-delete").addEventListener("click", async () => {
      if ((stateRef.characters || []).length <= 1) {
        callbacks.toast("最後のキャラクターは削除できません");
        return;
      }
      if (!confirm(`「${c.name}」を削除しますか？`)) return;
      await api(`/api/characters/${c.id}`, { method: "DELETE" });
      await callbacks.bootstrap();
      renderCharacterTab();
      callbacks.toast("キャラクターを削除しました");
    });
  }

  // ------------------------------------------------------------------
  // 3. Hybrid RAG Lorebook Tab
  // ------------------------------------------------------------------
  function renderRagTab() {
    const container = document.getElementById("tab-rag");
    const settings = stateRef.settings || {};
    const loreList = stateRef.lore || [];
    const editingItem = loreList.find((x) => x.id === editingLoreId) || null;
    const memoryLevel =
      settings.memory_recall_enabled === false ? "off"
      : settings.memory_summary_enabled === false ? "search"
      : "summary";

    let html = `<div class="panel-card">
      <h3>RAG（背景知識・記憶検索）設定</h3>
      <div class="form-grid">
        <div class="form-field">
          <label>RAGを有効化</label>
          <select id="rag-enabled">
            <option value="true" ${settings.rag_enabled ? "selected" : ""}>有効</option>
            <option value="false" ${!settings.rag_enabled ? "selected" : ""}>無効</option>
          </select>
        </div>
        <div class="form-field">
          <label>検索Top-K</label>
          <input id="rag-topk" type="number" min="1" max="10" value="${esc(settings.rag_top_k)}" />
        </div>
        <div class="form-field">
          <label>最小スコア閾値</label>
          <input id="rag-minscore" type="number" step="0.01" min="0" max="1" value="${esc(settings.rag_min_score)}" />
        </div>
        <div class="form-field">
          <label>Embeddings併用 (llama-server --embedding)</label>
          <select id="rag-use-emb">
            <option value="false" ${!settings.rag_use_embeddings ? "selected" : ""}>OFF（高速なキーワード＋N-gram検索）</option>
            <option value="true" ${settings.rag_use_embeddings ? "selected" : ""}>ON（ベクトルハイブリッド検索）</option>
          </select>
        </div>
        <div class="form-field">
          <label>過去の会話の長期記憶</label>
          <select id="rag-memory">
            <option value="summary" ${memoryLevel === "summary" ? "selected" : ""}>ON（要約＋検索）</option>
            <option value="search" ${memoryLevel === "search" ? "selected" : ""}>検索だけ（AIに要約させない）</option>
            <option value="off" ${memoryLevel === "off" ? "selected" : ""}>OFF</option>
          </select>
        </div>
      </div>
      <button id="btn-rag-settings-save" class="btn-primary">RAG設定を保存</button>
    </div>

    <div class="panel-card">
      <h3>RAG検索テスト（どの設定がヒットするか事前確認）</h3>
      <div class="btn-row" style="margin-bottom:8px;">
        <input id="rag-test-query" type="text" placeholder="例: 駅前カフェのチーズケーキ" style="flex:1;min-width:180px;border:1px solid var(--border);border-radius:9px;padding:8px 10px;" />
        <button id="btn-rag-test" class="btn-secondary">検索テスト</button>
      </div>
      <div id="rag-test-results" style="font-size:12.5px;color:var(--text-sub);">クエリを入力して検索結果を確認できます。</div>
    </div>

    <div class="panel-card">
      <h3>${editingItem ? `背景知識を編集: ${esc(editingItem.title)}` : "新規背景知識（Lore）を追加"}</h3>
      <div class="form-grid">
        <div class="form-field">
          <label>タイトル</label>
          <input id="lore-title" type="text" value="${esc(editingItem?.title || "")}" placeholder="例: 好きなスイーツ" />
        </div>
        <div class="form-field">
          <label>カテゴリ</label>
          <input id="lore-category" type="text" value="${esc(editingItem?.category || "背景設定")}" />
        </div>
        <div class="form-field">
          <label>トリガーキーワード（カンマ区切り）</label>
          <input id="lore-keywords" type="text" value="${esc(editingItem?.keywords || "")}" placeholder="カフェ,ケーキ,プリン" />
        </div>
        <div class="form-field">
          <label>優先度 (1〜10)</label>
          <input id="lore-priority" type="number" min="1" max="10" value="${esc(editingItem?.priority ?? 5)}" />
        </div>
      </div>
      <div class="form-field">
        <label>内容</label>
        <textarea id="lore-content" placeholder="キャラクターの背景、記憶、習慣などを記述...">${esc(editingItem?.content || "")}</textarea>
      </div>
      <div class="btn-row" style="margin-bottom:8px;">
        <label style="font-size:12.5px;display:flex;align-items:center;gap:5px;">
          <input id="lore-always" type="checkbox" ${editingItem?.always_include ? "checked" : ""} /> 常時プロンプトに含める
        </label>
        <label style="font-size:12.5px;display:flex;align-items:center;gap:5px;">
          <input id="lore-enabled" type="checkbox" ${editingItem?.enabled !== false ? "checked" : ""} /> 有効
        </label>
      </div>
      <div class="btn-row">
        <button id="btn-lore-save" class="btn-primary">${editingItem ? "更新する" : "追加する"}</button>
        ${editingItem ? `<button id="btn-lore-cancel" class="btn-secondary">編集キャンセル</button>` : ""}
      </div>
    </div>

    <div class="panel-card">
      <h3>登録済み背景知識一覧 (${loreList.length}件)</h3>`;

    loreList.forEach((item) => {
      html += `<div class="lore-card">
        <div class="lore-card-head">
          <div>
            <strong>${esc(item.title)}</strong>
            <span class="badge">${esc(item.category)}</span>
            <span class="badge">優先度:${item.priority}</span>
            ${item.always_include ? `<span class="badge">常時参照</span>` : ""}
            ${!item.enabled ? `<span class="badge" style="background:#e2e8f0;color:#475569;">無効</span>` : ""}
          </div>
          <div class="btn-row">
            <button class="btn-secondary btn-lore-edit" data-id="${item.id}" style="padding:4px 9px;font-size:12px;">編集</button>
            <button class="btn-danger btn-lore-del" data-id="${item.id}" style="padding:4px 9px;font-size:12px;">削除</button>
          </div>
        </div>
        <div style="font-size:12px;color:var(--text-sub);margin-bottom:4px;">KW: ${esc(item.keywords || "なし")}</div>
        <div style="font-size:13px;white-space:pre-wrap;">${esc(item.content)}</div>
      </div>`;
    });

    html += `</div>`;
    container.innerHTML = html;

    document.getElementById("btn-rag-settings-save").addEventListener("click", async () => {
      await saveSettingsPatch({
        rag_enabled: document.getElementById("rag-enabled").value === "true",
        rag_top_k: numValue("rag-topk"),
        rag_min_score: numValue("rag-minscore"),
        rag_use_embeddings: document.getElementById("rag-use-emb").value === "true",
        memory_recall_enabled: document.getElementById("rag-memory").value !== "off",
        memory_summary_enabled: document.getElementById("rag-memory").value !== "search",
      });
    });

    document.getElementById("btn-rag-test").addEventListener("click", async () => {
      const q = document.getElementById("rag-test-query").value.trim();
      const res = await api("/api/lore/search", {
        method: "POST",
        body: JSON.stringify({
          character_id: stateRef.activeCharacter.id,
          query: q,
        }),
      });
      const out = document.getElementById("rag-test-results");
      if (!res.hits.length) {
        out.innerHTML = "ヒットした背景知識はありません。";
        return;
      }
      out.innerHTML = res.hits
        .map(
          (h) =>
            `<div style="padding:6px 8px;background:#fff;border:1px solid var(--border);border-radius:8px;margin-bottom:5px;">
              <strong>${esc(h.title)}</strong> <span class="badge">score: ${h.score}</span> <span class="badge">${esc(h.reason)}</span>
              <div style="margin-top:3px;">${esc(h.content)}</div>
            </div>`
        )
        .join("");
    });

    document.getElementById("btn-lore-save").addEventListener("click", async () => {
      const payload = {
        character_id: stateRef.activeCharacter.id,
        title: document.getElementById("lore-title").value.trim(),
        category: document.getElementById("lore-category").value.trim(),
        keywords: document.getElementById("lore-keywords").value.trim(),
        content: document.getElementById("lore-content").value.trim(),
        priority: numValue("lore-priority"),
        always_include: document.getElementById("lore-always").checked,
        enabled: document.getElementById("lore-enabled").checked,
      };
      if (!payload.title || !payload.content) {
        callbacks.toast("タイトルと内容を入力してください");
        return;
      }
      if (editingItem) {
        await api(`/api/lore/${editingItem.id}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        editingLoreId = null;
        callbacks.toast("背景知識を更新しました");
      } else {
        await api("/api/lore", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        callbacks.toast("背景知識を追加しました");
      }
      await callbacks.refreshLore();
      renderRagTab();
    });

    document.getElementById("btn-lore-cancel")?.addEventListener("click", () => {
      editingLoreId = null;
      renderRagTab();
    });

    container.querySelectorAll(".btn-lore-edit").forEach((b) => {
      b.addEventListener("click", () => {
        editingLoreId = Number(b.dataset.id);
        renderRagTab();
      });
    });

    container.querySelectorAll(".btn-lore-del").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/lore/${b.dataset.id}`, { method: "DELETE" });
        if (editingLoreId === Number(b.dataset.id)) editingLoreId = null;
        await callbacks.refreshLore();
        renderRagTab();
        callbacks.toast("削除しました");
      });
    });
  }

  // ------------------------------------------------------------------
  // 4. LLM Sampler & llama-server Connection Tab
  // ------------------------------------------------------------------
  function renderLlmTab() {
    const container = document.getElementById("tab-llm");
    const s = stateRef.settings || {};

    container.innerHTML = `<div class="panel-card">
      <h3>llama-server 接続＆サンプラー設定</h3>
      <div class="form-grid">
        <div class="form-field">
          <label>llama-server Base URL</label>
          <input id="llm-url" type="text" value="${esc(s.llm_base_url)}" />
        </div>
        <div class="form-field">
          <label>API Key (ローカルは任意)</label>
          <input id="llm-key" type="text" value="${esc(s.llm_api_key)}" />
        </div>
        <div class="form-field">
          <label>モデル名 (空欄でデフォルト)</label>
          <input id="llm-model" type="text" value="${esc(s.llm_model)}" placeholder="空欄可" />
        </div>
        <div class="form-field">
          <label>Temperature (既定 0.85)</label>
          <input id="llm-temp" type="number" step="0.05" min="0" max="2" value="${esc(s.temperature)}" />
        </div>
        <div class="form-field">
          <label>min_p (既定 0.05)</label>
          <input id="llm-minp" type="number" step="0.01" min="0" max="1" value="${esc(s.min_p)}" />
        </div>
        <div class="form-field">
          <label>repeat_penalty (既定 1.05)</label>
          <input id="llm-rep" type="number" step="0.05" min="1" max="2" value="${esc(s.repeat_penalty)}" />
        </div>
        <div class="form-field">
          <label>top_p</label>
          <input id="llm-topp" type="number" step="0.05" min="0" max="1" value="${esc(s.top_p)}" />
        </div>
        <div class="form-field">
          <label>top_k</label>
          <input id="llm-topk" type="number" min="0" max="200" value="${esc(s.top_k)}" />
        </div>
        <div class="form-field">
          <label>max_tokens</label>
          <input id="llm-maxtok" type="number" min="64" max="4096" value="${esc(s.max_tokens)}" />
        </div>
        <div class="form-field">
          <label>送信する直近履歴件数</label>
          <input id="llm-hist" type="number" min="6" max="100" value="${esc(s.history_limit)}" />
        </div>
      </div>
      <div class="btn-row">
        <button id="btn-llm-save" class="btn-primary">LLM設定を保存</button>
        <button id="btn-llm-test" class="btn-secondary">🔌 llama-server 接続テスト</button>
      </div>
      <div id="llm-test-result" style="margin-top:10px;font-size:13px;"></div>
    </div>`;

    document.getElementById("btn-llm-save").addEventListener("click", async () => {
      await saveSettingsPatch({
        llm_base_url: document.getElementById("llm-url").value.trim(),
        llm_api_key: document.getElementById("llm-key").value.trim(),
        llm_model: document.getElementById("llm-model").value.trim(),
        temperature: numValue("llm-temp"),
        min_p: numValue("llm-minp"),
        repeat_penalty: numValue("llm-rep"),
        top_p: numValue("llm-topp"),
        top_k: numValue("llm-topk"),
        max_tokens: numValue("llm-maxtok"),
        history_limit: numValue("llm-hist"),
      });
    });

    document.getElementById("btn-llm-test").addEventListener("click", async () => {
      const box = document.getElementById("llm-test-result");
      box.textContent = "接続確認中...";
      const res = await api("/api/llm/test", { method: "POST" });
      box.innerHTML = res.ok
        ? `<span style="color:#059669;font-weight:700;">✅ ${esc(res.message)}</span> (${res.latency_ms}ms) モデル: ${esc((res.models || []).join(", ") || "ロード済み")}`
        : `<span style="color:#dc2626;font-weight:700;">❌ ${esc(res.message)}</span>`;
    });
  }

  // ------------------------------------------------------------------
  // 5. Debug Panel Tab
  // ------------------------------------------------------------------
  function renderDebugTab() {
    const container = document.getElementById("tab-debug");
    const s = stateRef.settings || {};
    const st = stateRef.status || {};
    const sched = st.schedule || {};
    const logs = stateRef.debugLogs || [];

    container.innerHTML = `<div class="panel-card">
      <h3>デバッグ高速化・手動発火コントロール</h3>
      <div class="form-grid">
        <div class="form-field">
          <label>デバッグ高速化モード（既読待ち最大約3秒に短縮）</label>
          <select id="dbg-fast-mode">
            <option value="false" ${!s.debug_fast_mode ? "selected" : ""}>OFF（本番リアリティ待機）</option>
            <option value="true" ${s.debug_fast_mode ? "selected" : ""}>ON（高速テストモード）</option>
          </select>
        </div>
        <div class="form-field">
          <label>時刻オーバーライドテスト（空欄＝実時刻 / 例: Mon 10:00, Sun 02:00）</label>
          <input id="dbg-time-override" type="text" value="${esc(s.debug_time_override || "")}" placeholder="空欄で現在時刻" />
        </div>
      </div>
      <div class="btn-row" style="margin-bottom:10px;">
        <button class="btn-secondary dbg-preset" data-t="Mon 10:00">平日日中(Low)</button>
        <button class="btn-secondary dbg-preset" data-t="Wed 20:00">平日夜(High)</button>
        <button class="btn-secondary dbg-preset" data-t="Sun 02:00">土曜深夜(High)</button>
        <button class="btn-secondary dbg-preset" data-t="Mon 02:00">日曜深夜/月曜未明(Low)</button>
        <button class="btn-secondary dbg-preset" data-t="">実時刻に戻す</button>
      </div>
      <div class="btn-row">
        <button id="btn-dbg-save" class="btn-primary">デバッグ設定を反映</button>
        <button id="btn-dbg-proactive" class="btn-secondary">⚡ 自発メッセージを今すぐ強制発火</button>
        <button id="btn-dbg-followup" class="btn-secondary">💬 軽い追撃を強制発火</button>
      </div>
    </div>

    <div class="panel-card">
      <h3>現在のリアルタイム状態</h3>
      <div style="font-size:13px;line-height:1.7;">
        <div><strong>判定時刻:</strong> ${esc(sched.date_str)} (${esc(sched.weekday_ja)}) ${esc(sched.time_str)} — <strong>${esc(sched.slot_label)}</strong> / レベル: <span class="badge">${esc(sched.level)}</span></div>
        <div><strong>コンテキスト:</strong> ${esc(sched.context_text)}</div>
        <div><strong>自発確率:</strong> ${Math.round((st.proactive_probability || 0) * 100)}% / <strong>未返信カウント:</strong> ${st.proactive_unanswered_count ?? 0} / <strong>クールダウン残:</strong> ${st.cooldown_remaining_minutes ?? 0}分</div>
      </div>
    </div>

    <div class="panel-card">
      <h3>エンジンイベントログ（最新）
        <button id="btn-dbg-refresh" class="btn-secondary" style="padding:4px 9px;font-size:12px;">更新</button>
      </h3>
      <div class="log-list" id="dbg-log-list">${
        logs.length
          ? logs
              .slice()
              .reverse()
              .map(
                (l) =>
                  `<div class="log-item">[${esc(l.ts)}] <strong>${esc(l.event)}</strong> ${esc(JSON.stringify(l.detail || {}))}</div>`
              )
              .join("")
          : "ログはまだありません。"
      }</div>
    </div>`;

    container.querySelectorAll(".dbg-preset").forEach((b) => {
      b.addEventListener("click", () => {
        document.getElementById("dbg-time-override").value = b.dataset.t;
      });
    });

    document.getElementById("btn-dbg-save").addEventListener("click", async () => {
      await saveSettingsPatch({
        debug_fast_mode: document.getElementById("dbg-fast-mode").value === "true",
        debug_time_override: document.getElementById("dbg-time-override").value.trim(),
      });
      renderDebugTab();
    });

    document.getElementById("btn-dbg-proactive").addEventListener("click", async () => {
      await callbacks.triggerProactive("initial");
    });

    document.getElementById("btn-dbg-followup").addEventListener("click", async () => {
      await callbacks.triggerProactive("followup");
    });

    document.getElementById("btn-dbg-refresh").addEventListener("click", async () => {
      const res = await api("/api/debug/logs");
      stateRef.debugLogs = res.logs || [];
      renderDebugTab();
    });
  }

  async function saveSettingsPatch(patch) {
    const res = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify(patch),
    });
    stateRef.settings = res.settings;
    stateRef.status = res.status;
    callbacks.onStatusUpdated?.();
    callbacks.toast("設定を保存しました");
  }

  return {
    init,
    switchTab,
    renderAll,
    renderDebugTab,
  };
})();
