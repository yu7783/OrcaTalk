/**
 * World Pack Store Modal controller for OrcaTalk Web UI.
 */
window.WorldStoreUI = (() => {
  let _onInstalled = null;
  let _searchTimer = null;

  function el(id) {
    return document.getElementById(id);
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function loadCatalog(refresh = false) {
    const body = el("world-store-body");
    if (!body) return;
    const repoUrl = (el("ws-repo-url")?.value || "").trim();
    const q = (el("ws-search-input")?.value || "").trim();
    const lang = el("ws-lang-select")?.value || "all";

    body.innerHTML = `<div class="ws-empty">カタログを取得中...</div>`;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (lang) params.set("lang", lang);
    if (repoUrl) params.set("repo_url", repoUrl);
    if (refresh) params.set("refresh", "true");

    try {
      const resp = await window.OrcaAuth.fetch(`/api/worlds/catalog?${params.toString()}`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${resp.status}`);
      }
      const data = await resp.json();
      if (el("ws-repo-url") && !el("ws-repo-url").value && data.repo_url) {
        el("ws-repo-url").value = data.repo_url;
      }
      renderCatalog(data);
    } catch (err) {
      body.innerHTML = `<div class="ws-error">カタログ取得に失敗しました: ${escapeHtml(err.message)}</div>`;
    }
  }

  async function installItem(itemType, itemPath, btn) {
    const repoUrl = (el("ws-repo-url")?.value || "").trim();
    const prevText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "追加中...";
    try {
      const resp = await window.OrcaAuth.fetch("/api/worlds/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          item_type: itemType,
          path: itemPath,
          repo_url: repoUrl || null,
        }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${resp.status}`);
      }
      const res = await resp.json();
      btn.textContent = "追加済み ✓";
      btn.classList.add("installed");
      if (typeof _onInstalled === "function") {
        await _onInstalled(res);
      }
    } catch (err) {
      btn.disabled = false;
      btn.textContent = prevText;
      alert(`インストールに失敗しました: ${err.message}`);
    }
  }

  function renderCatalog(data) {
    const body = el("world-store-body");
    if (!body) return;
    const worlds = data.worlds || [];
    const installedSet = new Set(data.installed_names || []);

    if (!worlds.length) {
      body.innerHTML = `<div class="ws-empty">一致するワールド・キャラクターが見つかりませんでした。</div>`;
      return;
    }

    body.innerHTML = "";
    for (const w of worlds) {
      const card = document.createElement("div");
      card.className = "ws-world-card";
      const tagsHtml = (w.tags || [])
        .map((t) => `<span class="ws-tag">${escapeHtml(t)}</span>`)
        .join("");

      card.innerHTML = `
        <div class="ws-world-header">
          <div>
            <div class="ws-world-title">
              <span class="ws-lang-badge">${escapeHtml(w.language || w.lang || "")}</span>
              <strong>${escapeHtml(w.name)}</strong>
            </div>
            <div class="ws-world-desc">${escapeHtml(w.description || "")}</div>
            <div class="ws-tags">${tagsHtml}</div>
          </div>
          <button class="ws-install-btn primary" data-type="world" data-path="${escapeHtml(w.path)}">ワールド一括追加</button>
        </div>
      `;

      const groups = w.groups || [];
      for (const g of groups) {
        const gEl = document.createElement("div");
        gEl.className = "ws-group-block";
        const gInstalled = installedSet.has(g.name);
        gEl.innerHTML = `
          <div class="ws-group-header">
            <div>
              <div class="ws-item-title">👥 ${escapeHtml(g.name)}</div>
              <div class="ws-item-sub">${escapeHtml(g.subtitle || "")}</div>
            </div>
            <button class="ws-install-btn ${gInstalled ? "installed" : ""}" data-type="group" data-path="${escapeHtml(g.path)}">${gInstalled ? "追加済み ✓" : "グループ追加"}</button>
          </div>
          <div class="ws-char-grid"></div>
        `;
        const grid = gEl.querySelector(".ws-char-grid");
        for (const c of g.characters || []) {
          const cInstalled = installedSet.has(c.name);
          const cEl = document.createElement("div");
          cEl.className = "ws-char-card";
          cEl.innerHTML = `
            <div class="ws-char-info">
              <div class="ws-item-title">${escapeHtml(c.name)}</div>
              <div class="ws-item-sub">${escapeHtml(c.subtitle || "")}</div>
            </div>
            <button class="ws-install-btn ${cInstalled ? "installed" : ""}" data-type="character" data-path="${escapeHtml(c.path)}">${cInstalled ? "追加済み" : "追加"}</button>
          `;
          grid.appendChild(cEl);
        }
        card.appendChild(gEl);
      }

      const standalone = w.characters || [];
      if (standalone.length) {
        const sGrid = document.createElement("div");
        sGrid.className = "ws-char-grid";
        for (const c of standalone) {
          const cInstalled = installedSet.has(c.name);
          const cEl = document.createElement("div");
          cEl.className = "ws-char-card";
          cEl.innerHTML = `
            <div class="ws-char-info">
              <div class="ws-item-title">${escapeHtml(c.name)}</div>
              <div class="ws-item-sub">${escapeHtml(c.subtitle || "")}</div>
            </div>
            <button class="ws-install-btn ${cInstalled ? "installed" : ""}" data-type="character" data-path="${escapeHtml(c.path)}">${cInstalled ? "追加済み" : "追加"}</button>
          `;
          sGrid.appendChild(cEl);
        }
        card.appendChild(sGrid);
      }

      body.appendChild(card);
    }

    body.querySelectorAll(".ws-install-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        installItem(btn.dataset.type, btn.dataset.path, btn);
      });
    });
  }

  function open() {
    const modal = el("world-store-modal");
    if (!modal) return;
    modal.classList.remove("hidden");
    loadCatalog(false);
  }

  function close() {
    el("world-store-modal")?.classList.add("hidden");
  }

  function init({ onInstalled } = {}) {
    _onInstalled = onInstalled || null;
    el("btn-world-store-open")?.addEventListener("click", open);
    el("btn-world-store-close")?.addEventListener("click", close);
    el("world-store-modal")?.addEventListener("click", (e) => {
      if (e.target === el("world-store-modal")) close();
    });
    el("ws-btn-refresh")?.addEventListener("click", () => loadCatalog(true));
    el("ws-lang-select")?.addEventListener("change", () => loadCatalog(false));
    el("ws-search-input")?.addEventListener("input", () => {
      clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => loadCatalog(false), 220);
    });
  }

  return { init, open, close, loadCatalog };
})();
