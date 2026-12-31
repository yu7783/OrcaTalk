/**
 * Device pairing for browsers that are not on the hub PC: stores the device token,
 * attaches it to every API/WebSocket request, and shows the pairing screen on 401.
 */
window.OrcaAuth = (() => {
  const TOKEN_KEY = "orcatalk_device_token";
  let memoryToken = null; // used alone when the browser blocks localStorage
  let pairing = false;
  let hooks = {};

  const el = (id) => document.getElementById(id);

  function getToken() {
    try {
      return localStorage.getItem(TOKEN_KEY) || memoryToken;
    } catch (_) {
      return memoryToken;
    }
  }

  function setToken(token) {
    memoryToken = token;
    try {
      if (token) localStorage.setItem(TOKEN_KEY, token);
      else localStorage.removeItem(TOKEN_KEY);
    } catch (_) {}
  }

  // Drop-in fetch() for the hub API. On the hub PC there is no token and none is needed.
  async function authFetch(url, options = {}) {
    const token = getToken();
    const headers = new Headers(options.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const resp = await fetch(url, { ...options, headers });
    // A late 401 for an older token must not throw away the one just paired.
    if (resp.status === 401 && token === getToken()) {
      setToken(null);
      showScreen(Boolean(token));
    }
    return resp;
  }

  // Browsers cannot set headers on a WebSocket, so /ws takes the token as a query parameter.
  function wsUrl() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const token = getToken();
    const query = token ? `?token=${encodeURIComponent(token)}` : "";
    return `${proto}//${location.host}/ws${query}`;
  }

  // The PC shows "123 456", and Japanese keyboards may type full-width digits.
  function normalizeCode(raw) {
    return String(raw || "").normalize("NFKC").replace(/\D/g, "");
  }

  function deviceName() {
    const ua = navigator.userAgent || "";
    const known = [
      [/iPhone/, "iPhone"],
      [/iPad/, "iPad"],
      [/Android/, "Android"],
      [/Windows/, "Windows"],
      [/Macintosh/, navigator.maxTouchPoints > 1 ? "iPad" : "Mac"],
      [/Linux/, "Linux"],
    ].find(([re]) => re.test(ua));
    return known ? `ブラウザ (${known[1]})` : "ブラウザ";
  }

  function setError(message) {
    el("pairing-error").textContent = message;
    el("pairing-error").classList.toggle("hidden", !message);
  }

  // Keep keyboard focus out of the app while the pairing screen covers it.
  function setAppInert(inert) {
    for (const child of document.body.children) {
      if (child !== el("pairing-screen")) child.inert = inert;
    }
  }

  function showScreen(revoked) {
    if (pairing) return; // do not wipe a code that is being typed
    pairing = true;
    el("pairing-lead").textContent = revoked
      ? "この端末のペアリングは解除されています。もう一度ペアリングしてください。"
      : "PC以外の端末から使うには、PCとのペアリングが必要です。";
    el("pairing-code").value = "";
    setError("");
    setAppInert(true);
    el("pairing-screen").classList.remove("hidden");
    el("pairing-code").focus();
    hooks.onRequired?.();
  }

  function hideScreen() {
    pairing = false;
    setAppInert(false);
    el("pairing-screen").classList.add("hidden");
  }

  async function claim(code) {
    let resp;
    try {
      resp = await fetch("/api/pair/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, device_name: deviceName() }),
      });
    } catch (_) {
      throw new Error("PCに接続できませんでした。PCでOrcaTalkが起動しているか確認してください。");
    }
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok || !body.device_token) {
      throw new Error(
        typeof body.detail === "string" ? body.detail : "ペアリングに失敗しました。もう一度お試しください。"
      );
    }
    return body.device_token;
  }

  async function submit() {
    const input = el("pairing-code");
    const button = el("btn-pairing-submit");
    if (button.disabled) return;
    const code = normalizeCode(input.value);
    if (code.length !== 6) {
      setError("PCに表示されている6桁の数字を入力してください。");
      input.focus();
      return;
    }
    setError("");
    button.disabled = true;
    button.textContent = "接続中...";
    try {
      setToken(await claim(code));
    } catch (err) {
      setError(err.message);
      input.focus();
      input.select();
      return;
    } finally {
      button.disabled = false;
      button.textContent = "ペアリングする";
    }
    hideScreen();
    await hooks.onPaired?.();
  }

  function init({ onRequired, onPaired } = {}) {
    hooks = { onRequired, onPaired };
    el("pairing-form").addEventListener("submit", (e) => {
      e.preventDefault();
      return submit();
    });
  }

  return { init, fetch: authFetch, wsUrl, isPairing: () => pairing };
})();
