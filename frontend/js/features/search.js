/** Message search below the character list, driven by the existing search box. */
(() => {
  const app = window.OrcaApp;
  const { h } = app;
  const panel = h("section", { class: "search-results hidden", "aria-label": "メッセージの検索結果" });
  document.getElementById("character-list").after(panel);
  const sidebar = document.getElementById("char-sidebar");

  let timer = null;
  let seq = 0;

  function highlight(text, terms) {
    const lower = text.toLowerCase();
    const marks = new Array(text.length).fill(false);
    terms.forEach((term) => {
      const t = term.toLowerCase();
      for (let i = lower.indexOf(t); i >= 0; i = lower.indexOf(t, i + t.length)) marks.fill(true, i, i + t.length);
    });
    const parts = [];
    for (let i = 0, j; i < text.length; i = j) {
      for (j = i + 1; j < text.length && marks[j] === marks[i]; j += 1);
      const piece = text.slice(i, j);
      parts.push(marks[i] ? h("mark", {}, piece) : piece);
    }
    return parts;
  }

  function resultRow(r, terms) {
    const who = r.role === "user" ? "自分" : r.sender_name || r.character_name;
    return h(
      "button",
      {
        class: "search-hit",
        type: "button",
        onclick: () => app.openMessage(r.character_id, r.id).catch((err) => app.toast(err.message)),
      },
      h(
        "span",
        { class: "search-hit-head" },
        h("strong", {}, r.character_name),
        h("time", {}, `${r.created_at.slice(0, 10).replaceAll("-", "/")} ${r.created_at.slice(11, 16)}`)
      ),
      h("span", { class: "search-hit-text" }, `${who}: `, highlight(r.snippet, terms))
    );
  }

  async function search(q, beforeId = null) {
    const mine = ++seq;
    const params = new URLSearchParams({ q });
    if (beforeId) params.set("before_id", beforeId);
    let res;
    try {
      res = await app.api(`/api/search?${params}`);
    } catch (err) {
      if (mine === seq) panel.replaceChildren(h("div", { class: "search-note" }, `検索できませんでした: ${err.message}`));
      return;
    }
    if (mine !== seq) return; // the query changed meanwhile
    panel.querySelector(".search-more")?.remove();
    if (!beforeId) {
      panel.replaceChildren(h("h2", { class: "search-title" }, "メッセージ"));
      panel.scrollTop = 0;
      if (!res.results.length) panel.append(h("div", { class: "search-note" }, "一致するメッセージはありません"));
    }
    panel.append(...res.results.map((r) => resultRow(r, res.terms)));
    if (res.has_more) {
      const last = res.results[res.results.length - 1].id;
      panel.append(h("button", { class: "search-more", type: "button", onclick: () => search(q, last) }, "さらに表示"));
    }
  }

  app.on("search", (q) => {
    clearTimeout(timer);
    seq += 1;
    panel.classList.toggle("hidden", !q);
    sidebar.classList.toggle("searching", Boolean(q));
    if (!q) return panel.replaceChildren();
    timer = setTimeout(() => search(q), 250);
  });
})();
