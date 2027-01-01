// Drives frontend/js/auth.js + app.js against a fake hub. Run by test_web_pairing.py.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const JS_DIR = path.join(__dirname, "..", "frontend", "js");
const KEY = "orcatalk_device_token";
const tick = async () => { for (let i = 0; i < 50; i++) await Promise.resolve(); };

function makeElement() {
  const classes = new Set();
  const el = {
    children: [], dataset: {}, style: {}, value: "", textContent: "", handlers: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
      toggle: (c, on = !classes.has(c)) => (on ? classes.add(c) : classes.delete(c)),
    },
    addEventListener: (type, fn) => { el.handlers[type] = fn; },
    appendChild: (c) => el.children.push(c),
    append: (...c) => el.children.push(...c),
    querySelector: () => null,
    querySelectorAll: () => [],
    focus() {}, select() {}, remove() {},
  };
  return el;
}

// needsAuth=false is the hub PC itself (or require_auth_remote turned off).
function makePage({ needsAuth = true, stored = null, storageBlocked = false } = {}) {
  const hub = { validTokens: new Set(stored ? [stored] : []), code: "012345", online: true, requests: [] };
  const elements = new Map();
  const timers = [];
  const sockets = [];
  const store = new Map(stored ? [[KEY, stored]] : []);
  const byId = (id) => {
    if (!elements.has(id)) elements.set(id, makeElement());
    return elements.get(id);
  };
  byId("pairing-screen").classList.add("hidden");
  byId("pairing-error").classList.add("hidden");

  const reply = (status, body) => ({
    status, ok: status < 400, json: async () => body, text: async () => JSON.stringify(body),
  });
  const character = { id: 1, name: "ハル", subtitle: "" };
  async function fetch(url, options = {}) {
    const auth = new Headers(options.headers).get("authorization");
    hub.requests.push({ url, auth, body: options.body && JSON.parse(options.body) });
    if (!hub.online) throw new TypeError("Failed to fetch");
    if (url === "/api/pair/claim") {
      if (JSON.parse(options.body).code !== hub.code) return reply(400, { detail: "ペアリングコードが無効か期限切れです。" });
      hub.validTokens.add("token-new");
      return reply(200, { device_token: "token-new" });
    }
    if (needsAuth && !hub.validTokens.has((auth || "").replace("Bearer ", ""))) {
      return reply(401, { detail: "認証が必要です。" });
    }
    if (url === "/api/bootstrap") {
      return reply(200, { active_character: character, characters: [character], messages: [], settings: {}, status: {} });
    }
    return reply(200, { status: {} });
  }

  class FakeWebSocket {
    static OPEN = 1;
    constructor(url) { this.url = url; this.readyState = 0; sockets.push(this); }
    open() { this.readyState = 1; this.onopen(); }
    drop(code = 1006) { this.readyState = 3; this.onclose?.({ code }); }
    close() { this.readyState = 3; this.closed = true; }
  }

  const blocked = () => { throw new Error("SecurityError"); };
  const ctx = {
    console: { error() {} }, Headers, fetch, WebSocket: FakeWebSocket,
    location: { protocol: "http:", host: "192.168.1.10:8000" },
    navigator: { userAgent: "Mozilla/5.0 (Linux; Android 16; Pixel 9)", maxTouchPoints: 5 },
    localStorage: storageBlocked
      ? { getItem: blocked, setItem: blocked, removeItem: blocked }
      : { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) },
    document: {
      getElementById: byId, createElement: makeElement, addEventListener() {}, hidden: true,
      body: { children: [byId("app-shell"), byId("pairing-screen")] },
    },
    addEventListener() {}, requestAnimationFrame() {}, setInterval() {},
    setTimeout: (fn, ms) => timers.push({ fn, ms }),
    clearTimeout: (id) => { if (id) timers[id - 1].fn = null; },
    OrcaSound: { isEnabled: () => true, unlock() {} },
    OrcaSettings: { init() {} },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  for (const f of ["auth.js", "app.js"]) vm.runInContext(fs.readFileSync(path.join(JS_DIR, f), "utf8"), ctx, f);

  return {
    hub, sockets, timers, store, ctx, byId,
    pairingShown: () => !byId("pairing-screen").classList.contains("hidden"),
    toasts: () => byId("toast-container").children.map((t) => t.textContent),
    runReconnect: () => timers.filter((t) => t.fn?.name === "connectWebSocket").forEach((t) => { const f = t.fn; t.fn = null; f(); }),
    pendingReconnects: () => timers.filter((t) => t.fn?.name === "connectWebSocket").length,
    submit: async (code) => {
      byId("pairing-code").value = code;
      await byId("pairing-form").handlers.submit({ preventDefault() {} });
      await tick();
    },
  };
}

const cases = {
  async "hub PC starts without pairing and sends no token"() {
    const page = makePage({ needsAuth: false });
    await tick();
    assert.equal(page.pairingShown(), false);
    assert.equal(page.sockets[0].url, "ws://192.168.1.10:8000/ws");
    assert.ok(page.hub.requests.every((r) => r.auth === null));
  },
  async "401 shows the pairing screen instead of connecting"() {
    const page = makePage();
    await tick();
    assert.equal(page.pairingShown(), true);
    assert.equal(page.byId("app-shell").inert, true);
    assert.equal(page.sockets.length, 0);
    assert.deepEqual(page.toasts(), []);
  },
  async "claiming a code stores the token and uses it everywhere"() {
    const page = makePage();
    await tick();
    await page.submit("０１２　３４５"); // full-width, as typed with a Japanese IME
    const claim = page.hub.requests.find((r) => r.url === "/api/pair/claim");
    assert.deepEqual(claim.body, { code: "012345", device_name: "ブラウザ (Android)" });
    assert.equal(page.pairingShown(), false);
    assert.equal(page.byId("app-shell").inert, false);
    assert.equal(page.store.get(KEY), "token-new");
    assert.equal(page.hub.requests.at(-1).auth, "Bearer token-new");
    assert.equal(page.sockets.at(-1).url, "ws://192.168.1.10:8000/ws?token=token-new");
  },
  async "bad codes keep the screen open with a message"() {
    const page = makePage();
    await tick();
    const before = page.hub.requests.length;
    await page.submit("123");
    assert.equal(page.hub.requests.length, before, "an incomplete code is not sent");
    assert.match(page.byId("pairing-error").textContent, /6桁/);
    await page.submit("999999");
    assert.match(page.byId("pairing-error").textContent, /無効か期限切れ/);
    page.hub.online = false;
    await page.submit("012345");
    assert.match(page.byId("pairing-error").textContent, /接続できません/);
    assert.equal(page.pairingShown(), true);
    assert.equal(page.byId("btn-pairing-submit").disabled, false);
    assert.equal(page.store.size, 0);
  },
  async "a stored token is reused after a reload"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    assert.equal(page.pairingShown(), false);
    assert.equal(page.hub.requests[0].auth, "Bearer token-old");
  },
  async "revocation found by a rejected socket returns to pairing and stops retrying"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    page.sockets[0].open();
    page.hub.validTokens.clear();
    page.sockets[0].drop();
    page.runReconnect();
    page.sockets.at(-1).drop(); // handshake refused: the browser only reports 1006
    await tick();
    assert.equal(page.pairingShown(), true);
    assert.match(page.byId("pairing-lead").textContent, /解除/);
    assert.equal(page.store.has(KEY), false);
    assert.equal(page.pendingReconnects(), 0);
    await page.submit("012345");
    assert.equal(page.pairingShown(), false);
    assert.match(page.sockets.at(-1).url, /token=token-new$/);
  },
  async "a socket closed by the PC on revocation returns to pairing at once"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    page.sockets[0].open();
    page.hub.validTokens.clear();
    page.sockets[0].drop(4401);
    await tick();
    assert.equal(page.pairingShown(), true);
    assert.equal(page.pendingReconnects(), 0);
  },
  async "revocation found by the REST API closes the open socket"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    page.sockets[0].open();
    page.hub.validTokens.clear();
    await page.ctx.OrcaAuth.fetch("/api/worlds/catalog");
    assert.equal(page.pairingShown(), true);
    assert.equal(page.sockets[0].closed, true);
    assert.equal(page.pendingReconnects(), 0);
  },
  async "a hub that is merely down keeps the token and keeps retrying"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    page.hub.online = false;
    page.sockets[0].drop();
    await tick();
    assert.equal(page.pairingShown(), false);
    assert.equal(page.store.get(KEY), "token-old");
    assert.equal(page.pendingReconnects(), 1);
  },
  async "repeated 401s do not wipe the code being typed"() {
    const page = makePage();
    await tick();
    page.byId("pairing-code").value = "01";
    await page.ctx.OrcaAuth.fetch("/api/settings");
    assert.equal(page.byId("pairing-code").value, "01");
  },
  async "a late 401 for the old token keeps the new one"() {
    const page = makePage({ stored: "token-old" });
    await tick();
    page.hub.validTokens.clear();
    const late = page.ctx.OrcaAuth.fetch("/api/settings"); // sent with token-old
    page.store.set(KEY, "token-new"); // paired again before the answer arrives
    await late;
    assert.equal(page.store.get(KEY), "token-new");
    assert.equal(page.pairingShown(), false);
  },
  async "pairing works for the session when localStorage is blocked"() {
    const page = makePage({ storageBlocked: true });
    await tick();
    await page.submit("012345");
    assert.equal(page.pairingShown(), false);
    assert.match(page.sockets.at(-1).url, /token=token-new$/);
  },
};

(async () => {
  let failed = 0;
  for (const [name, run] of Object.entries(cases)) {
    try {
      await run();
      console.log(`ok - ${name}`);
    } catch (err) {
      failed += 1;
      console.log(`FAILED - ${name}\n${err.stack}`);
    }
  }
  process.exit(failed ? 1 : 0);
})();
