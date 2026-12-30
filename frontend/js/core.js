/**
 * Extension points for feature modules (js/features/*.js). Loaded before everything else,
 * so features can register before app.js renders the first message.
 */
window.OrcaApp = (() => {
  const listeners = new Map();
  const decorators = [];
  const tools = [];

  function on(event, fn) {
    if (!listeners.has(event)) listeners.set(event, []);
    listeners.get(event).push(fn);
  }

  // One failing feature must not break the chat or the other features.
  function guarded(fn, ...args) {
    try {
      fn(...args);
    } catch (err) {
      console.error(err);
    }
  }

  function emit(event, payload) {
    (listeners.get(event) || []).forEach((fn) => guarded(fn, payload));
  }

  function decorateMessage(msg, parts) {
    decorators.forEach((fn) => guarded(fn, msg, parts));
  }

  function toast(text) {
    const node = h("div", { class: "toast" }, text);
    document.getElementById("toast-container").appendChild(node);
    setTimeout(() => node.remove(), 2600);
  }

  /** Create an element. Text children are always inserted as text, never as HTML. */
  function h(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === null || value === undefined || value === false) return;
      if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (key === "class") node.className = value;
      else if (key === "value" || key === "checked" || key === "disabled") node[key] = value;
      else node.setAttribute(key, value === true ? "" : value);
    });
    node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }

  /** Open a modal. Returns { body, close }; `beforeClose` may veto by returning false. */
  function openModal({ title, className = "", beforeClose = null, onClose = null }) {
    const previousFocus = document.activeElement;
    const body = h("div", { class: "modal-body" });
    const closeBtn = h("button", { class: "icon-btn dark", type: "button", "aria-label": "閉じる" }, "✕");
    const card = h(
      "div",
      { class: `modal-card ${className}`, role: "dialog", "aria-modal": "true", "aria-label": title },
      h("div", { class: "modal-header" }, h("h2", {}, title), closeBtn),
      body
    );
    const overlay = h("div", { class: "modal-overlay" }, card);

    function close(force = false) {
      if (!force && beforeClose && beforeClose() === false) return;
      document.removeEventListener("keydown", onKey);
      overlay.remove();
      if (onClose) onClose();
      previousFocus?.focus?.();
    }
    function onKey(e) {
      const overlays = document.querySelectorAll(".modal-overlay:not(.hidden)");
      if (e.key === "Escape" && !e.isComposing && overlays[overlays.length - 1] === overlay) close();
    }

    closeBtn.addEventListener("click", () => close());
    overlay.addEventListener("mousedown", (e) => {
      if (e.target === overlay) close();
    });
    document.addEventListener("keydown", onKey);
    document.body.appendChild(overlay);
    closeBtn.focus();
    return { body, card, close };
  }

  function downloadBlob(filename, blob) {
    const url = URL.createObjectURL(blob);
    const a = h("a", { href: url, download: filename });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  /** fetch() that throws the server's own explanation; `error.status` is the HTTP status. */
  async function request(url, options) {
    const resp = await fetch(url, options);
    if (resp.ok) return resp;
    const body = await resp.json().catch(() => ({}));
    const error = new Error(typeof body.detail === "string" ? body.detail : `HTTP ${resp.status}`);
    error.status = resp.status;
    throw error;
  }

  async function download(url, options, fallbackName) {
    const resp = await request(url, options);
    const match = /filename\*=UTF-8''([^;]+)/.exec(resp.headers.get("Content-Disposition") || "");
    downloadBlob(match ? decodeURIComponent(match[1]) : fallbackName, await resp.blob());
  }

  async function uploadZip(url, file) {
    const headers = { "Content-Type": "application/zip" };
    return (await request(url, { method: "POST", headers, body: file })).json();
  }

  // ------------------------------------------------------------------
  // Tools menu (statistics, studio, backup, ...)
  // ------------------------------------------------------------------
  function initToolsMenu() {
    const btn = document.getElementById("btn-tools-open");
    let menu = null;

    function close() {
      menu?.remove();
      menu = null;
      btn.setAttribute("aria-expanded", "false");
    }

    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (menu) return close();
      menu = h(
        "div",
        { class: "tools-menu", role: "menu" },
        [...tools].sort((a, b) => a.order - b.order).map((t) =>
          h(
            "button",
            {
              class: "tools-menu-item",
              type: "button",
              role: "menuitem",
              onclick: () => {
                close();
                t.open();
              },
            },
            h("span", { class: "tools-menu-icon", "aria-hidden": "true" }, t.icon),
            h("span", {}, h("strong", {}, t.label), h("small", {}, t.hint))
          )
        )
      );
      const rect = btn.getBoundingClientRect();
      menu.style.top = `${rect.bottom + 8}px`;
      menu.style.left = `${Math.max(8, Math.min(rect.right - 250, window.innerWidth - 258))}px`;
      document.body.appendChild(menu);
      btn.setAttribute("aria-expanded", "true");
      menu.querySelector("button")?.focus();
    });
    document.addEventListener("click", (e) => {
      if (menu && !menu.contains(e.target)) close();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && menu) {
        close();
        btn.focus();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", initToolsMenu);

  return {
    on,
    emit,
    h,
    toast,
    openModal,
    downloadBlob,
    request,
    download,
    uploadZip,
    decorateMessage,
    addMessageDecorator: (fn) => decorators.push(fn),
    registerTool: (tool) => tools.push({ order: 100, ...tool }),
  };
})();
