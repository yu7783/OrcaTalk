/** Small SVG/HTML charts: stacked columns, a weekday-hour heatmap and ranked bars. */
(() => {
  const { h } = window.OrcaApp;
  const NS = "http://www.w3.org/2000/svg";

  function svg(tag, attrs, ...children) {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
    el.append(...children);
    return el;
  }

  /** One tooltip per chart, on hover and touch. The same numbers are in the table view. */
  function withTooltip(root) {
    const tip = h("div", { class: "chart-tip hidden", role: "tooltip" });
    root.append(tip);
    const hide = () => tip.classList.add("hidden");
    const show = (e) => {
      const target = e.target.closest?.("[data-tip]");
      if (!target) return hide();
      tip.textContent = target.dataset.tip;
      tip.classList.remove("hidden");
      const box = root.getBoundingClientRect();
      const at = target.getBoundingClientRect();
      const x = at.left + at.width / 2 - box.left - tip.offsetWidth / 2;
      tip.style.left = `${Math.max(0, Math.min(x, box.width - tip.offsetWidth))}px`;
      tip.style.top = `${Math.max(0, at.top - box.top - tip.offsetHeight - 6)}px`;
    };
    root.addEventListener("pointermove", show);
    root.addEventListener("pointerdown", show);
    root.addEventListener("pointerleave", hide);
    return root;
  }

  /** Next round axis maximum: 1, 2 or 5 times a power of ten, but at least 4. */
  function niceStep(max, ticks) {
    const raw = Math.max(1, max / ticks);
    const power = 10 ** Math.floor(Math.log10(raw));
    return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw && Number.isInteger(s));
  }

  /** A column whose end away from the baseline is rounded. */
  function column(x, y, width, height, rounded, cls) {
    const r = rounded ? Math.min(4, width / 2, height) : 0;
    const d = `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + height}Z`;
    return svg("path", { d, class: cls });
  }

  /**
   * points: [{label, axis, values: [n, ...]}]; `axis` is the x label or "".
   * series: [{name, cls}] in stacking order from the baseline up. `width` is in screen pixels.
   */
  function stackedColumns({ points, series, label, width: W }) {
    const H = 210, left = 44, bottom = 24, top = 8;
    const plotW = W - left - 6, plotH = H - top - bottom;
    const sums = points.map((p) => p.values.reduce((a, b) => a + b, 0));
    const step = niceStep(Math.max(...sums, 1), 4);
    const max = step * Math.max(1, Math.ceil(Math.max(...sums, 1) / step));
    const y = (v) => top + plotH - (v / max) * plotH;
    const band = plotW / points.length;
    const width = Math.min(24, Math.max(1.5, band - 2));
    const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": label });

    for (let v = 0; v <= max; v += step) {
      root.append(
        svg("line", { x1: left, x2: W - 6, y1: y(v), y2: y(v), class: v ? "chart-grid" : "chart-axis" }),
        svg("text", { x: left - 7, y: y(v) + 4, "text-anchor": "end", class: "chart-tick" }, v.toLocaleString())
      );
    }
    points.forEach((p, i) => {
      const x = left + band * i + (band - width) / 2;
      const group = svg("g", { class: "chart-col" });
      let base = 0;
      const last = p.values.reduce((at, v, k) => (v ? k : at), -1);
      p.values.forEach((v, k) => {
        if (!v) return;
        const from = y(base), to = y(base + v);
        const gap = base && from - to > 3 ? 2 : 0; // surface gap between touching parts
        group.append(column(x, to, width, Math.max(0.5, from - to - gap), k === last, series[k].cls));
        base += v;
      });
      const tip = `${p.label}\n${series.map((s, k) => `${s.name} ${p.values[k].toLocaleString()}`).join(" / ")}`;
      group.append(
        svg("rect", {
          x: left + band * i, y: top, width: band, height: plotH, class: "chart-hit", "data-tip": tip,
        })
      );
      root.append(group);
      if (p.axis) {
        const mid = left + band * (i + 0.5);
        const anchor = mid < left + 22 ? "start" : mid > W - 28 ? "end" : "middle";
        const at = anchor === "start" ? left : anchor === "end" ? W - 6 : mid;
        root.append(svg("text", { x: at, y: H - 6, "text-anchor": anchor, class: "chart-tick" }, p.axis));
      }
    });
    const legend = h(
      "div", { class: "chart-legend" },
      series.map((s) => h("span", {}, h("i", { class: `swatch ${s.cls}` }), s.name))
    );
    return h("div", {}, legend, withTooltip(h("div", { class: "chart" }, root)));
  }

  /** rows: 7 arrays of 24 counts, Monday first. */
  function heatmap({ rows, days, label }) {
    const max = Math.max(1, ...rows.flat());
    const level = (v) => (v ? Math.min(5, Math.ceil((v / max) * 5)) : 0);
    const grid = h("div", { class: "heat", role: "img", "aria-label": label });
    rows.forEach((row, d) => {
      grid.append(h("span", { class: "heat-day" }, days[d]));
      row.forEach((v, hour) => {
        const tip = `${days[d]}曜 ${hour}時台\n${v.toLocaleString()} 吹き出し`;
        grid.append(h("i", { class: `heat-cell heat-${level(v)}`, "data-tip": tip }));
      });
    });
    grid.append(h("span", {}));
    for (let hour = 0; hour < 24; hour += 6) grid.append(h("span", { class: "heat-hour" }, `${hour}時`));
    const scale = h(
      "div", { class: "chart-legend" }, "少ない",
      h("span", { class: "heat-scale" }, [0, 1, 2, 3, 4, 5].map((n) => h("i", { class: `heat-cell heat-${n}` }))),
      `多い（最大 ${max.toLocaleString()}）`
    );
    return h("div", {}, withTooltip(h("div", { class: "chart" }, grid)), scale);
  }

  /** items: [{name, value, tip, icon}] in display order. */
  function rankedBars({ items }) {
    const max = Math.max(1, ...items.map((i) => i.value));
    return withTooltip(
      h(
        "ol", { class: "chart bars" },
        items.map((i) =>
          h(
            "li", { "data-tip": i.tip },
            i.icon,
            h("span", { class: "bar-name" }, i.name),
            h("span", { class: "bar-track" }, h("i", { class: "bar series-b", style: `width:${(i.value / max) * 100}%` })),
            h("span", { class: "bar-value" }, i.value.toLocaleString())
          )
        )
      )
    );
  }

  function table(head, rows) {
    return h(
      "table", { class: "chart-table" },
      h("thead", {}, h("tr", {}, head.map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, rows.map((r) => h("tr", {}, r.map((v, i) => h(i ? "td" : "th", i ? {} : { scope: "row" }, typeof v === "number" ? v.toLocaleString() : v)))))
    );
  }

  window.OrcaApp.charts = { stackedColumns, heatmap, rankedBars, table };
})();
