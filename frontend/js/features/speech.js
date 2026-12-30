/**
 * Reads messages aloud with the browser's voices. Off by default; the settings stay on this
 * device. pc_app/features/speech_text.py follows the same rules for what is read.
 */
(() => {
  const app = window.OrcaApp;
  const { h } = app;
  const synth = window.speechSynthesis;
  const KEY = "orcatalk_speech";
  const MAX_CHUNK = 120;
  // [pitch, rate] so that characters can be told apart even with a single voice.
  const TONES = [[1, 1], [1.25, 1.05], [0.8, 0.95], [1.4, 1], [0.9, 1.08], [1.12, 0.94], [0.7, 1]];
  const URL_RE = /(?:https?:\/\/|www\.)[^\s\u3000-\u30ff\u4e00-\u9fff]+/gi;
  const SYMBOLS = /[\u{1f000}-\u{1faff}\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\u20e3\u{e0020}-\u{e007f}*_`#~|<>]/gu;
  const JAPANESE = /[\u3040-\u30ff\u4e00-\u9fff]/;
  const WORD = /[\p{L}\p{N}]/u;

  // ------------------------------------------------------------------
  // Text
  // ------------------------------------------------------------------
  function clean(text) {
    const out = String(text || "")
      .replace(URL_RE, " ")
      .replace(SYMBOLS, " ")
      .split("\n")
      .map((line) => line.trim().replace(/\s+/g, " "))
      .join("\n")
      .trim();
    return WORD.test(out) ? out : "";
  }

  // Short pieces: some browsers fall silent in the middle of long texts.
  function split(text) {
    const chunks = [];
    let current = "";
    for (let sentence of text.match(/[^。！？!?\n]+[。！？!?]*|[。！？!?]+/g) || []) {
      while (sentence.length > MAX_CHUNK) {
        const head = sentence.slice(0, MAX_CHUNK);
        const cut = Math.max(...["、", ",", " "].map((c) => head.lastIndexOf(c))) + 1 || MAX_CHUNK;
        if (current) chunks.push(current);
        current = "";
        chunks.push(sentence.slice(0, cut));
        sentence = sentence.slice(cut);
      }
      if (current.length + sentence.length > MAX_CHUNK) {
        chunks.push(current);
        current = "";
      }
      current += sentence;
    }
    chunks.push(current);
    return chunks.map((c) => c.trim()).filter((c) => WORD.test(c));
  }

  // ------------------------------------------------------------------
  // Settings and voices
  // ------------------------------------------------------------------
  let settings = { auto: false, voices: {} };
  try {
    settings = { ...settings, ...JSON.parse(localStorage.getItem(KEY) || "{}") };
  } catch {
    // unreadable settings: start over with the defaults
  }
  const store = () => localStorage.setItem(KEY, JSON.stringify(settings));

  function profile(characterId) {
    const [pitch, rate] = TONES[characterId % TONES.length];
    return { voice: "", pitch, rate, ...settings.voices[characterId] };
  }

  const voices = () => (synth ? synth.getVoices() : []);
  const isJapanese = (voice) => /^ja\b/i.test(voice.lang);

  /** Voices that send the text to a server are only used when picked by hand. */
  function pickVoice(uri, text) {
    const all = voices();
    const chosen = uri && all.find((v) => v.voiceURI === uri);
    if (chosen) return chosen;
    const local = all.filter((v) => v.localService);
    if (JAPANESE.test(text)) return local.find(isJapanese) || null;
    const lang = (navigator.language || "en").slice(0, 2).toLowerCase();
    return local.find((v) => v.lang.toLowerCase().startsWith(lang)) || local.find((v) => v.default) || local[0] || null;
  }

  // ------------------------------------------------------------------
  // Playback
  // ------------------------------------------------------------------
  const queue = [];
  let currentId = 0; // message being read
  let active = null; // its utterance; also keeps it from being garbage collected mid-sentence

  function setCurrent(id) {
    if (id === currentId) return;
    currentId = id;
    document.querySelectorAll(".speak-btn").forEach((btn) => paintButton(btn));
  }

  function advance() {
    if (active) return;
    const next = queue.shift();
    if (!next) return setCurrent(0);
    const u = new SpeechSynthesisUtterance(next.text);
    u.voice = next.voice;
    u.lang = next.voice.lang;
    u.pitch = next.pitch;
    u.rate = next.rate;
    const finish = () => {
      if (active !== u) return; // cancelled: something else is being read by now
      active = null;
      advance();
    };
    u.onend = finish;
    u.onerror = finish;
    active = u;
    setCurrent(next.id);
    synth.speak(u);
  }

  function stop() {
    queue.length = 0;
    active = null;
    synth?.cancel();
    setCurrent(0);
  }

  /** Returns why the text cannot be read, or "". */
  function enqueue(id, characterId, text) {
    if (!synth) return "このブラウザは読み上げに対応していません。";
    const spoken = clean(text);
    if (!spoken) return "読み上げる文字がありません。";
    const p = profile(characterId);
    const voice = pickVoice(p.voice, spoken);
    if (!voice) return "この端末の中だけで読める声が見つかりません。ツールの「読み上げ」で声を選んでください。";
    split(spoken).forEach((part) => queue.push({ id, text: part, voice, pitch: p.pitch, rate: p.rate }));
    advance();
    return "";
  }

  const speakerOf = (msg) => msg.sender_character_id || msg.character_id;

  function canSpeak(msg) {
    const meta = msg.metadata || {};
    return msg.role === "assistant" && !meta.attachment && !meta.stamp && Boolean(clean(msg.content));
  }

  function paintButton(btn) {
    const on = Number(btn.dataset.id) === currentId;
    btn.textContent = on ? "■ 停止" : "🔊";
    btn.title = on ? "読み上げを止める" : "読み上げる";
    btn.setAttribute("aria-label", btn.title);
    btn.classList.toggle("speaking", on);
  }

  if (synth) {
    synth.getVoices(); // some browsers only start loading the list when asked
    app.addMessageDecorator((msg, { meta }) => {
      if (!canSpeak(msg)) return;
      const btn = h("button", {
        class: "speak-btn",
        type: "button",
        "data-id": msg.id,
        onclick: () => {
          const wasPlaying = currentId === msg.id;
          stop();
          if (wasPlaying) return;
          const problem = enqueue(msg.id, speakerOf(msg), msg.content);
          if (problem) app.toast(problem);
        },
      });
      paintButton(btn);
      const actions = h("div", { class: "msg-actions" });
      const saveBtn = meta.querySelector(".save-rag-btn");
      saveBtn.replaceWith(actions);
      actions.append(saveBtn, btn);
    });
  }

  app.on("ws:message", ({ message }) => {
    const chat = app.state.activeCharacter;
    if (!settings.auto || !message || message.character_id !== chat?.id || app.state.viewingPast) return;
    const muted = app.state.characters.find((c) => c.id === chat.id)?.is_muted;
    if (!muted && canSpeak(message)) enqueue(message.id, speakerOf(message), message.content);
  });
  app.on("chat:opened", stop);
  window.addEventListener("pagehide", stop);

  // iOS only speaks after a first call from a tap.
  document.addEventListener(
    "pointerdown",
    () => {
      if (settings.auto && synth && !active) synth.speak(new SpeechSynthesisUtterance(""));
    },
    { once: true }
  );

  // ------------------------------------------------------------------
  // Settings dialog
  // ------------------------------------------------------------------
  function open() {
    const { body } = app.openModal({
      title: "読み上げ",
      className: "compact",
      onClose: () => {
        synth?.removeEventListener?.("voiceschanged", fillVoices);
        if (currentId === -1) stop();
      },
    });
    if (!synth) {
      body.append(h("div", { class: "notice warn" }, "このブラウザは読み上げに対応していません。"));
      return;
    }
    const auto = h("input", {
      type: "checkbox",
      checked: settings.auto,
      onchange: () => {
        settings.auto = auto.checked;
        store();
        if (auto.checked) synth.speak(new SpeechSynthesisUtterance(""));
        else stop();
      },
    });
    const people = app.state.characters.filter((c) => !c.is_group);
    const talk = app.state.activeCharacter;
    const who = h("select", { onchange: show }, people.map((c) => h("option", { value: c.id }, c.name)));
    if (people.some((c) => c.id === talk?.id)) who.value = talk.id;
    const voice = h("select", { onchange: save });
    const pitch = h("input", { type: "range", min: 0.5, max: 1.6, step: 0.05, onchange: save });
    const rate = h("input", { type: "range", min: 0.6, max: 1.6, step: 0.05, onchange: save });
    const note = h("div", { class: "notice warn hidden", role: "status" });

    const option = (v) => h("option", { value: v.voiceURI }, `${v.name}（${v.lang}）`);
    function fillVoices() {
      const sorted = [...voices()].sort((a, b) => isJapanese(b) - isJapanese(a) || a.lang.localeCompare(b.lang));
      const groups = [
        ["この端末の中で読む声", sorted.filter((v) => v.localService)],
        ["文章を外部のサーバーへ送る声", sorted.filter((v) => !v.localService)],
      ];
      voice.replaceChildren(
        h("option", { value: "" }, "おまかせ（端末の中の声だけ）"),
        ...groups.filter(([, list]) => list.length).map(([label, list]) => h("optgroup", { label }, list.map(option)))
      );
      show();
    }
    function show() {
      const p = profile(Number(who.value));
      voice.value = p.voice;
      if (voice.selectedIndex < 0) voice.value = ""; // that voice is gone from this device
      pitch.value = p.pitch;
      rate.value = p.rate;
      warn();
    }
    function warn() {
      const chosen = voices().find((v) => v.voiceURI === voice.value);
      let text = "";
      if (chosen && !chosen.localService) {
        text = "この声は、読み上げる文章をブラウザの提供元などのサーバーへ送ります。会話の内容を外に出したくないときは選ばないでください。";
      } else if (!chosen && !voices().some((v) => v.localService && isJapanese(v))) {
        text = "この端末の中だけで読める日本語の声が見つかりません。OSの設定で日本語の音声を追加するか、下の一覧から選んでください。";
      }
      note.textContent = text;
      note.classList.toggle("hidden", !text);
    }
    function save() {
      settings.voices[who.value] = { voice: voice.value, pitch: Number(pitch.value), rate: Number(rate.value) };
      store();
      warn();
    }
    function test() {
      stop();
      const problem = enqueue(-1, Number(who.value), `こんにちは、${who.selectedOptions[0]?.textContent || ""}だよ。`);
      if (problem) app.toast(problem);
    }

    const field = (label, input) => h("label", { class: "form-field" }, h("span", {}, label), input);
    body.append(
      h(
        "div", { class: "panel-card stack" },
        h("label", { class: "check-row" }, auto, "届いた返信を自動で読み上げる"),
        h("p", { class: "muted" }, "いま開いているトークの新着だけを読みます。通知をオフにしたキャラは読みません。1つずつ聞くときは、吹き出しの横の🔊を押してください。")
      ),
      h(
        "div", { class: "panel-card stack" },
        h("h3", {}, "キャラごとの声"),
        field("キャラ", who),
        note,
        field("声", voice),
        field("高さ", pitch),
        field("速さ", rate),
        h("button", { class: "btn-primary", type: "button", onclick: test }, "この声で試す")
      ),
      h("p", { class: "muted" }, "この設定は、この端末の中だけに保存されます。")
    );
    synth.addEventListener?.("voiceschanged", fillVoices);
    fillVoices();
  }

  app.registerTool({ order: 20, icon: "🔊", label: "読み上げ", hint: "キャラごとの声と自動読み上げ", open });
  app.speech = { clean, split };
})();
