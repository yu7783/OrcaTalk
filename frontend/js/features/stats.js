/** Talk statistics and the year in review. */
(() => {
  const app = window.OrcaApp;
  const { h, charts } = app;
  const DAYS = ["月", "火", "水", "木", "金", "土", "日"];
  const SERIES = [
    { name: "自分", cls: "series-a" },
    { name: "キャラ", cls: "series-b" },
  ];
  const PERIODS = [
    ["30", "直近30日"],
    ["90", "直近90日"],
    ["365", "直近1年"],
    ["", "すべての期間"],
  ];
  const num = (n) => Number(n || 0).toLocaleString();

  // Dates are plain YYYY-MM-DD; UTC keeps the arithmetic free of time zones.
  const parse = (iso) => new Date(`${iso}T00:00:00Z`);
  const md = (d) => `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
  const localDay = (daysAgo) => {
    const d = new Date();
    d.setDate(d.getDate() - daysAgo);
    return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-");
  };

  function pointLabel(iso, unit) {
    const d = parse(iso);
    if (unit === "month") return `${d.getUTCFullYear()}年${d.getUTCMonth() + 1}月`;
    if (unit === "week") {
      const end = new Date(d);
      end.setUTCDate(d.getUTCDate() + 6);
      return `${d.getUTCFullYear()}/${md(d)}〜${md(end)}`;
    }
    return `${d.getUTCFullYear()}/${md(d)}（${DAYS[(d.getUTCDay() + 6) % 7]}）`;
  }

  function axisLabel(iso, unit) {
    const d = parse(iso);
    return unit === "month" ? `${d.getUTCFullYear()}/${d.getUTCMonth() + 1}` : md(d);
  }

  function tile(label, value, note = "") {
    return h("div", { class: "stats-tile" }, h("span", {}, label), h("strong", {}, value), h("small", {}, note));
  }

  function card(title, ...children) {
    return h("div", { class: "panel-card" }, h("h3", {}, title), ...children);
  }

  function numbers(head, rows) {
    return h(
      "details", {},
      h("summary", {}, "表で見る"),
      h("div", { class: "stats-table-scroll" }, charts.table(head, rows))
    );
  }

  function timeline(points, unit, width, axis) {
    const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(width / 70))));
    return charts.stackedColumns({
      label: "期間ごとの吹き出し数",
      width,
      series: SERIES,
      points: points.map((p, i) => ({
        label: pointLabel(p.start, unit),
        axis: axis ? axis(p) : i % every ? "" : axisLabel(p.start, unit),
        values: [p.user, p.assistant],
      })),
    });
  }

  const timelineRows = (points, unit) => points.map((p) => [pointLabel(p.start, unit), p.user, p.assistant]);

  function ranking(items) {
    const byId = new Map(app.state.characters.map((c) => [c.id, c]));
    return charts.rankedBars({
      items: items.map((r) => {
        const icon = h("span", { class: "avatar-circle" });
        app.applyAvatar(icon, byId.get(r.character_id) || { name: r.name, avatar_color: "#94a3b8" });
        return { name: r.name, value: r.messages, tip: `${r.name}\n${num(r.messages)} 吹き出し / ${num(r.chars)} 文字`, icon };
      }),
    });
  }

  function initiative(c) {
    const all = c.user + c.assistant;
    return {
      rate: all ? `${Math.round((c.assistant / all) * 100)}%` : "–",
      note: `会話${num(all)}回のうち${num(c.assistant)}回`,
    };
  }

  function renderOverview(data, width) {
    const { user, assistant } = data.totals;
    if (!user.messages && !assistant.messages) {
      return [h("p", { class: "muted" }, "この期間のトークはまだありません。")];
    }
    const first = initiative(data.conversations);
    const { unit, points } = data.series;
    const unitName = { day: "日ごと", week: "週ごと", month: "月ごと" }[unit];
    return [
      h(
        "div", { class: "stats-tiles" },
        tile("話した日", `${num(data.days_talked)}日`, "自分が発言した日"),
        tile("いま連続", `${num(data.streak.current)}日`, `最長 ${num(data.streak.longest)}日`),
        tile("自分の吹き出し", num(user.messages), `${num(user.chars)}文字`),
        tile("キャラの吹き出し", num(assistant.messages), `${num(assistant.chars)}文字`),
        tile("キャラから話しかけた", first.rate, first.note)
      ),
      card(`吹き出し数（${unitName}）`, timeline(points, unit, width), numbers(["期間", "自分", "キャラ"], timelineRows(points, unit))),
      card(
        "よく話す曜日と時間",
        charts.heatmap({ rows: data.heat, days: DAYS, label: "曜日と時間帯ごとの吹き出し数" }),
        numbers(["曜日", ...Array.from({ length: 24 }, (_, i) => `${i}時`)], data.heat.map((r, i) => [DAYS[i], ...r]))
      ),
      card(
        "キャラ別の吹き出し数",
        ranking(data.ranking),
        numbers(["キャラ", "吹き出し", "文字"], data.ranking.map((r) => [r.name, r.messages, r.chars]))
      ),
    ];
  }

  function renderYear(data, width) {
    const total = data.totals.user.messages + data.totals.assistant.messages;
    if (!total) return [h("p", { class: "muted" }, `${data.year}年のトークはありません。`)];
    const first = initiative(data.conversations);
    return [
      h(
        "div", { class: "stats-hero" },
        h("span", {}, `${data.year}年にかわした吹き出し`),
        h("strong", {}, num(total)),
        h("span", { class: "muted" }, `自分 ${num(data.totals.user.messages)} / キャラ ${num(data.totals.assistant.messages)}`)
      ),
      h(
        "div", { class: "stats-tiles" },
        tile("話した日", `${num(data.days_talked)}日`, `最長 ${num(data.longest_streak)}日連続`),
        tile("いちばん話した日", md(parse(data.busiest_day.date)), `${num(data.busiest_day.messages)} 吹き出し`),
        tile("いちばん話した時間", `${data.busiest_hour}時台`),
        tile("キャラから話しかけた", first.rate, first.note)
      ),
      card("よく話したキャラ TOP3", ranking(data.ranking.slice(0, 3))),
      card(
        "月ごとの吹き出し数",
        timeline(data.months, "month", width, (p) => `${parse(p.start).getUTCMonth() + 1}${width < 420 ? "" : "月"}`),
        numbers(["月", "自分", "キャラ"], timelineRows(data.months, "month"))
      ),
    ];
  }

  function open() {
    let mode = "overview";
    let draw = null;
    let seq = 0;
    const onResize = () => draw?.();
    const { body } = app.openModal({ title: "トーク統計", onClose: () => window.removeEventListener("resize", onResize) });
    window.addEventListener("resize", onResize);

    const option = (value, text) => h("option", { value }, text);
    const period = h("select", { "aria-label": "期間", onchange: load }, PERIODS.map(([v, t]) => option(v, t)));
    const talk = h(
      "select", { "aria-label": "トーク", onchange: load },
      option("", "すべてのトーク"), app.state.characters.map((c) => option(c.id, c.name))
    );
    const year = h("select", { "aria-label": "年", onchange: load });
    const tabs = [["overview", "統計"], ["year", "年間まとめ"]].map(([key, text]) =>
      h("button", { class: "tab-btn", type: "button", role: "tab", onclick: () => { mode = key; body.scrollTop = 0; load(); } }, text)
    );
    const content = h("div", { class: "stats" });
    body.before(h("div", { class: "settings-tabs", role: "tablist" }, tabs));
    body.append(
      h("div", { class: "stats-filters" }, period, talk, year),
      content,
      h("p", { class: "muted" }, "1回の返信が複数の吹き出しに分かれることがあるので、吹き出しの数で数えています。「話しかけた」は、3時間以上あいた後の最初の発言です。履歴をリセットした分は数えられません。")
    );

    async function load() {
      const mine = ++seq;
      const isYear = mode === "year";
      tabs.forEach((t, i) => {
        t.classList.toggle("active", (i === 1) === isYear);
        t.setAttribute("aria-selected", String((i === 1) === isYear));
      });
      period.classList.toggle("hidden", isYear);
      talk.classList.toggle("hidden", isYear);
      year.classList.toggle("hidden", !isYear);
      content.classList.add("loading");
      let data;
      try {
        if (isYear) {
          data = await app.api(`/api/stats/year/${year.value || new Date().getFullYear()}`);
        } else {
          const params = new URLSearchParams();
          if (period.value) params.set("from", localDay(Number(period.value) - 1));
          if (talk.value) params.set("character_id", talk.value);
          data = await app.api(`/api/stats?${params}`);
        }
      } catch (err) {
        if (mine === seq) content.replaceChildren(h("div", { class: "notice error" }, err.message));
        return;
      } finally {
        if (mine === seq) content.classList.remove("loading");
      }
      if (mine !== seq) return;
      if (data.years && !year.options.length) year.append(...data.years.map((y) => option(y, `${y}年`)));
      draw = () => {
        const width = Math.max(260, content.clientWidth - 30); // inside the card's padding and border
        content.replaceChildren(...(isYear ? renderYear(data, width) : renderOverview(data, width)));
      };
      draw();
    }
    load();
  }

  app.registerTool({ order: 10, icon: "📊", label: "トーク統計", hint: "話した量や時間帯、年間まとめ", open });
})();
