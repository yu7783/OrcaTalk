/** Character studio: write characters and worlds, try them out, share them as a ZIP. */
(() => {
  const app = window.OrcaApp;
  const { h, request, download, uploadZip } = app;

  const TABS = [
    ["world", "ワールド"],
    ["characters", "キャラ"],
    ["groups", "グループ"],
    ["data_rag", "共通の知識"],
    ["relations", "関係"],
    ["preview", "試し会話"],
    ["finish", "仕上げ"],
  ];
  const SAVE_DELAY = 800;

  let schema = null;

  async function json(url, method = "GET", body = undefined) {
    const options = { method };
    if (body !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    return (await request(url, options)).json();
  }

  const newId = () =>
    [...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, "0")).join("");

  function blank(fields) {
    const empty = { lines: [], dialogues: [], members: [], check: false, number: 5 };
    return Object.fromEntries(
      fields.filter((f) => f.kind !== "avatar").map((f) => [f.key, structuredClone(empty[f.kind] ?? "")])
    );
  }

  const newPerson = (kind) => ({
    ...blank(schema.fields[kind]),
    id: newId(),
    avatar_text: "",
    avatar_color: "#2391A6",
    avatar_image: "",
    lore: [],
  });

  function button(label, onclick, cls = "btn-secondary") {
    return h("button", { class: cls, type: "button", onclick }, label);
  }

  function notice(kind, ...children) {
    return h("div", { class: `notice ${kind} stack` }, ...children);
  }

  // ------------------------------------------------------------------
  // Form fields. Each control writes straight into `item` and calls changed().
  // ------------------------------------------------------------------
  function squareImage(file) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        const size = 256;
        const side = Math.min(img.width, img.height);
        const canvas = h("canvas", { width: size, height: size });
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#fff"; // JPEG has no transparency
        ctx.fillRect(0, 0, size, size);
        ctx.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, size, size);
        URL.revokeObjectURL(url);
        resolve(canvas.toDataURL("image/jpeg", 0.85));
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("この画像は読み込めませんでした。"));
      };
      img.src = url;
    });
  }

  function avatarControl(item, changed) {
    const face = h("div", { class: "avatar-circle" });
    const paint = () => {
      face.removeAttribute("style");
      app.applyAvatar(face, item);
      changed();
    };
    app.applyAvatar(face, item);
    const file = h("input", {
      type: "file",
      accept: "image/*",
      class: "hidden",
      onchange: async () => {
        if (!file.files[0]) return;
        try {
          item.avatar_image = await squareImage(file.files[0]);
          paint();
        } catch (err) {
          app.toast(err.message);
        }
        file.value = "";
      },
    });
    return h(
      "div",
      { class: "btn-row" },
      face,
      h("input", {
        type: "text",
        class: "studio-letter",
        maxlength: 2,
        value: item.avatar_text,
        placeholder: "文字",
        "aria-label": "アイコンの文字",
        oninput: (e) => {
          item.avatar_text = e.target.value;
          paint();
        },
      }),
      h("input", {
        type: "color",
        class: "studio-color",
        value: item.avatar_color.toLowerCase(),
        "aria-label": "アイコンの色",
        oninput: (e) => {
          item.avatar_color = e.target.value;
          paint();
        },
      }),
      button("画像を選ぶ", () => file.click()),
      button("画像を外す", () => {
        item.avatar_image = "";
        paint();
      }),
      file
    );
  }

  function dialoguesControl(item, field, changed) {
    const box = h("div", { class: "stack" });
    function draw() {
      const list = item[field.key];
      box.replaceChildren(
        ...list.map((pair, i) =>
          h(
            "div",
            { class: "studio-pair" },
            ["user", "assistant"].map((side) =>
              h("textarea", {
                rows: 2,
                value: pair[side],
                placeholder: side === "user" ? "あなたの発言" : "キャラの返事",
                "aria-label": `会話の見本${i + 1}：${side === "user" ? "あなたの発言" : "キャラの返事"}`,
                oninput: (e) => {
                  pair[side] = e.target.value;
                  changed();
                },
              })
            ),
            button("消す", () => {
              list.splice(i, 1);
              draw();
              changed();
            })
          )
        ),
        button("＋ 見本を足す", () => {
          list.push({ user: "", assistant: "" });
          draw();
          changed();
        })
      );
    }
    draw();
    return box;
  }

  function control(field, item, project, changed) {
    const value = item[field.key];
    const set = (v) => {
      item[field.key] = v;
      changed();
    };
    switch (field.kind) {
      case "avatar":
        return avatarControl(item, changed);
      case "dialogues":
        return dialoguesControl(item, field, changed);
      case "area":
        return h("textarea", { rows: 4, value, oninput: (e) => set(e.target.value) });
      case "lines":
        return h("textarea", {
          rows: 3,
          value: value.join("\n"),
          oninput: (e) => set(e.target.value.split("\n").filter((line) => line.trim())),
        });
      case "number":
        return h("input", {
          type: "number",
          min: field.min,
          max: field.max,
          value,
          oninput: (e) => set(Math.min(field.max, Math.max(field.min, Math.round(Number(e.target.value)) || field.min))),
        });
      case "select":
        return h(
          "select",
          { onchange: (e) => set(e.target.value) },
          field.options.map(([v, label]) => h("option", { value: v, selected: v === value }, label))
        );
      case "character":
        return h(
          "select",
          { onchange: (e) => set(e.target.value) },
          h("option", { value: "" }, "選んでください"),
          project.characters.map((c) =>
            h("option", { value: c.id, selected: c.id === value }, c.name || "名前なし")
          )
        );
      case "members":
        return h(
          "div",
          { class: "btn-row" },
          project.characters.length
            ? project.characters.map((c) =>
                checkbox(c.name || "名前なし", value.includes(c.id), (on) =>
                  set(on ? [...item.members, c.id] : item.members.filter((id) => id !== c.id))
                )
              )
            : h("span", { class: "muted" }, "先に「キャラ」でメンバーになる人を作ってください。")
        );
      default:
        return h("input", { type: "text", value, oninput: (e) => set(e.target.value) });
    }
  }

  function checkbox(label, checked, onchange) {
    return h(
      "label",
      { class: "studio-check" },
      h("input", { type: "checkbox", checked, onchange: (e) => onchange(e.target.checked) }),
      label
    );
  }

  let fieldSeq = 0;
  function form(fields, item, project, changed) {
    return fields.map((field) => {
      if (field.kind === "check") {
        return checkbox(field.label, item[field.key], (on) => {
          item[field.key] = on;
          changed(field.key);
        });
      }
      const node = control(field, item, project, () => changed(field.key));
      const id = `studio-field-${++fieldSeq}`;
      const single = /^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName);
      if (single) node.id = id;
      else {
        node.setAttribute("role", "group");
        node.setAttribute("aria-label", field.label);
      }
      return h(
        "div",
        { class: "form-field" },
        h(single ? "label" : "strong", single ? { for: id } : { class: "studio-label" }, field.label),
        field.hint ? h("small", { class: "muted" }, field.hint) : null,
        node
      );
    });
  }

  /** A list of folded cards; the form of a card is built when it is first opened. */
  function cards({ list, fields, project, changed, title, addLabel, empty, create }) {
    const box = h("div", { class: "stack" });
    function card(item, open) {
      const name = h("span", {}, title(item));
      const body = h("div", { class: "studio-card-body" });
      const node = h(
        "details",
        {
          class: "studio-card",
          ontoggle: () => {
            if (!node.open || body.childElementCount) return;
            body.append(
              ...form(fields, item, project, () => {
                name.textContent = title(item);
                changed();
              }),
              button(
                "削除",
                () => {
                  list.splice(list.indexOf(item), 1);
                  draw();
                  changed();
                },
                "btn-danger"
              )
            );
          },
        },
        h("summary", {}, name),
        body
      );
      if (open) node.open = true;
      return node;
    }
    function draw(opened = null) {
      box.replaceChildren(
        ...(list.length ? list.map((item) => card(item, item === opened)) : [h("p", { class: "muted" }, empty)]),
        button(addLabel, () => {
          const item = create ? create() : blank(fields);
          list.push(item);
          draw(item);
          changed();
        })
      );
    }
    draw();
    return box;
  }

  function loreCards(list, project, changed, empty) {
    return cards({
      list,
      fields: schema.fields.lore,
      project,
      changed,
      title: (e) =>
        `${e.title || "タイトルなし"}${e.category === schema.memory_category ? "（会話の記憶）" : ""}`,
      addLabel: "＋ 知識を足す",
      empty,
      create: () => ({ ...blank(schema.fields.lore), category: "背景設定" }),
    });
  }

  // ------------------------------------------------------------------
  // Editor
  // ------------------------------------------------------------------
  async function openEditor(id) {
    const loaded = await json(`/api/studio/projects/${id}`);
    const project = loaded.data;
    let revision = loaded.revision;
    let timer = null;
    let dirty = false;
    let saving = null;
    let conflict = false;
    let tab = "world";
    const selected = { characters: project.characters[0]?.id, groups: project.groups[0]?.id };
    const talk = { target: null, history: [], busy: false };

    const { body, card, close } = app.openModal({
      title: "キャラ工房",
      className: "studio",
      beforeClose: () => {
        if (!dirty && !saving) return true;
        save().then(
          () => close(true),
          () => {
            if (confirm("最後の変更を保存できていません。このまま閉じますか？")) close(true);
          }
        );
        return false;
      },
      onClose: () => {
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", onHide);
        openHome();
      },
    });
    const status = h("span", { class: "muted studio-status", role: "status" }, "自動で保存されます");
    card.querySelector(".modal-header h2").after(status);
    const tabs = h("div", { class: "settings-tabs", role: "tablist", "aria-label": "工房の項目" });
    body.before(tabs);

    function changed() {
      dirty = true;
      if (conflict) return;
      status.textContent = "編集中…";
      clearTimeout(timer);
      timer = setTimeout(() => save().catch(() => {}), SAVE_DELAY);
    }

    async function save() {
      clearTimeout(timer);
      if (saving) await saving.catch(() => {});
      if (!dirty) return;
      dirty = false;
      saving = json(`/api/studio/projects/${id}`, "PUT", { revision, data: project });
      try {
        revision = (await saving).revision;
        status.className = "muted studio-status";
        status.textContent = dirty ? "編集中…" : "保存しました";
      } catch (err) {
        dirty = true;
        conflict = err.status === 409 || err.status === 404;
        status.className = "studio-status failed";
        status.textContent = `保存できていません：${err.message}`;
        throw err;
      } finally {
        saving = null;
      }
    }

    function onHide() {
      if (document.visibilityState === "hidden" && dirty && !conflict) save().catch(() => {});
    }
    document.addEventListener("visibilitychange", onHide);

    // -- people ---------------------------------------------------------
    function peopleTab(kind) {
      const word = kind === "groups" ? "グループ" : "キャラ";
      const list = project[kind];
      const person = list.find((p) => p.id === selected[kind]) || list[0];
      const picker = h("div", { class: "studio-people", role: "group", "aria-label": word });
      const drawPicker = () =>
        picker.replaceChildren(
          ...list.map((p) => {
            const face = h("span", { class: "avatar-circle small" });
            app.applyAvatar(face, p);
            return h(
              "button",
              {
                type: "button",
                class: p === person ? "active" : "",
                "aria-pressed": String(p === person),
                onclick: () => {
                  selected[kind] = p.id;
                  draw();
                },
              },
              face,
              h("span", {}, p.name || "名前なし")
            );
          }),
          button(`＋ ${word}`, () => {
            const p = newPerson(kind);
            list.push(p);
            selected[kind] = p.id;
            changed();
            draw();
            body.querySelector(".studio-main input")?.focus();
          })
        );
      drawPicker();
      const main = h("div", { class: "studio-main" });
      if (!person) {
        main.append(h("p", { class: "muted" }, `まだ${word}がいません。「＋ ${word}」で作れます。`));
      } else {
        main.append(
          ...form(schema.fields[kind], person, project, (key) => {
            if (["name", "avatar"].includes(key)) drawPicker();
            changed();
          }),
          h("h3", {}, kind === "groups" ? "このグループだけの知識" : "このキャラだけの知識"),
          loreCards(person.lore, project, changed, "本人しか知らないことや思い出を書けます。"),
          h(
            "div",
            { class: "btn-row studio-remove" },
            button("試しに話す", () => {
              if (talk.target !== person.id) Object.assign(talk, { target: person.id, history: [] });
              tab = "preview";
              draw();
            }),
            button(
              `この${word}を消す`,
              () => {
                if (!confirm(`「${person.name || "名前なし"}」を下書きから消しますか？`)) return;
                list.splice(list.indexOf(person), 1);
                project.groups.forEach((g) => (g.members = g.members.filter((m) => m !== person.id)));
                project.relations = project.relations.filter(
                  (r) => r.source !== person.id && r.target !== person.id
                );
                changed();
                draw();
              },
              "btn-danger"
            )
          )
        );
      }
      return h("div", { class: "studio-split" }, picker, main);
    }

    function relationsTab() {
      const name = (pid) => project.characters.find((c) => c.id === pid)?.name || "？";
      return [
        h("p", { class: "muted" }, "キャラどうしの仲や呼び方。A→BとB→Aは別々に書けます。"),
        cards({
          list: project.relations,
          fields: schema.fields.relations,
          project,
          changed,
          title: (r) => `${name(r.source)} → ${name(r.target)}${r.alias ? `（${r.alias}）` : ""}`,
          addLabel: "＋ 関係を足す",
          empty: "まだ関係がありません。",
          create: () => ({ ...blank(schema.fields.relations), close: true }),
        }),
      ];
    }

    // -- test chat --------------------------------------------------------
    function previewTab() {
      const people = [...project.characters, ...project.groups].filter((p) => p.name.trim());
      if (!people.length) return h("p", { class: "muted" }, "名前の入ったキャラを作ると、ここで話せます。");
      if (!people.some((p) => p.id === talk.target)) Object.assign(talk, { target: people[0].id, history: [] });
      const log = h("div", { class: "studio-log", role: "log", "aria-label": "試し会話" });
      const input = h("input", { type: "text", placeholder: "話しかけてみよう", "aria-label": "メッセージ", maxlength: 2000 });
      const send = h("button", { class: "btn-primary", type: "submit" }, "送信");
      const error = h("div", { class: "notice error hidden", role: "alert" });

      function drawLog() {
        log.replaceChildren(
          ...(talk.history.length
            ? talk.history.map((t) =>
                h("div", { class: `studio-line ${t.role}` }, t.speaker ? h("small", {}, t.speaker) : null, h("div", {}, t.text))
              )
            : [h("p", { class: "muted" }, "ここでの会話は、履歴にも記憶にも残りません。")]),
          talk.busy ? h("p", { class: "muted" }, "考え中…") : ""
        );
        send.disabled = talk.busy;
        log.scrollTop = log.scrollHeight;
      }

      const target = h(
        "select",
        {
          "aria-label": "話す相手",
          onchange: () => {
            Object.assign(talk, { target: target.value, history: [] });
            draw();
          },
        },
        people.map((p) => h("option", { value: p.id, selected: p.id === talk.target }, p.name))
      );
      const composer = h(
        "form",
        {
          class: "studio-composer",
          onsubmit: async (e) => {
            e.preventDefault();
            const text = input.value.trim();
            if (!text || talk.busy) return;
            const history = talk.history; // replaced when the talk is restarted
            const turn = { role: "user", text };
            history.push(turn);
            input.value = "";
            error.classList.add("hidden");
            talk.busy = true;
            drawLog();
            try {
              const noImage = (p) => ({ ...p, avatar_image: "" });
              const data = {
                ...project,
                characters: project.characters.map(noImage),
                groups: project.groups.map(noImage),
              };
              const { lines } = await json("/api/studio/preview", "POST", { data, target: talk.target, history });
              if (!lines.length) throw new Error("返事が空でした。もう一度送ってみてください。");
              history.push(...lines.map((l) => ({ role: "assistant", ...l })));
            } catch (err) {
              history.splice(history.indexOf(turn), 1);
              if (talk.history === history && !input.value) input.value = text;
              error.textContent = err.message;
              error.classList.remove("hidden");
            }
            talk.busy = false;
            if (log.isConnected) drawLog();
            else if (tab === "preview") draw();
          },
        },
        input,
        send
      );
      drawLog();
      return h(
        "div",
        { class: "studio-preview" },
        h(
          "div",
          { class: "btn-row" },
          target,
          button("最初から", () => {
            talk.history = [];
            draw();
          })
        ),
        log,
        error,
        composer
      );
    }

    // -- export and install --------------------------------------------------
    function finishTab() {
      const box = h("div", { class: "stack" }, h("p", { class: "muted" }, "確認中…"));
      (async () => {
        await save();
        const info = await json(`/api/studio/projects/${id}/check`);
        if (info.problems.length) {
          box.replaceChildren(
            notice("warn", h("strong", {}, "ここを直すと仕上げられます"), h("ul", {}, info.problems.map((p) => h("li", {}, p))))
          );
          return;
        }
        const include = { memories: false, user_name: false };
        const result = h("div", { role: "status" });
        async function act(btn, label, work) {
          btn.disabled = true;
          result.replaceChildren(h("span", { class: "muted" }, label));
          try {
            result.replaceChildren(notice("", await work()));
          } catch (err) {
            result.replaceChildren(notice("error", err.message));
          }
          btn.disabled = false;
        }
        const exportBtn = button(
          "ZIPを保存",
          () =>
            act(exportBtn, "作成中…", async () => {
              await download(`/api/studio/projects/${id}/export?${new URLSearchParams(include)}`, {}, "world.zip");
              return "ZIPを保存しました。";
            }),
          "btn-primary"
        );
        const installBtn = button(
          "トークに追加する",
          () =>
            act(installBtn, "追加中…", async () => {
              const done = await json(`/api/studio/projects/${id}/install`, "POST");
              return `追加しました：${[...done.characters, ...done.groups].join("、")}`;
            }),
          "btn-primary"
        );
        box.replaceChildren(
          h(
            "section",
            { class: "panel-card stack" },
            h("h3", {}, "自分のトークで使う"),
            info.overwrites.length
              ? notice(
                  "warn",
                  h("div", {}, `同じ名前がすでにいるので、設定が上書きされます：${info.overwrites.join("、")}`),
                  h("div", {}, "グループのメンバーは下書きのとおりになります。会話の履歴と、自分で足した知識は消えません。")
                )
              : null,
            installBtn
          ),
          h(
            "section",
            { class: "panel-card stack" },
            h("h3", {}, "ZIPで書き出す"),
            h("p", { class: "muted" }, "人物設定などに書いた文章はそのまま入ります。"),
            info.memories || info.user_name
              ? h("p", { class: "muted" }, "ほかの人に渡すなら、下のチェックは外したままがおすすめ。")
              : null,
            info.memories
              ? checkbox(`会話から保存した記憶も入れる（${info.memories}件）`, false, (on) => (include.memories = on))
              : null,
            info.user_name
              ? checkbox(`自分の呼び名も入れる（${info.user_name}）`, false, (on) => (include.user_name = on))
              : null,
            exportBtn
          ),
          result
        );
      })().catch((err) => box.replaceChildren(notice("error", err.message)));
      return box;
    }

    function draw() {
      tabs.replaceChildren(
        ...TABS.map(([key, label]) =>
          h(
            "button",
            {
              type: "button",
              role: "tab",
              class: `tab-btn ${key === tab ? "active" : ""}`,
              "aria-selected": String(key === tab),
              onclick: () => {
                tab = key;
                draw();
                tabs.querySelector(".active").focus();
              },
            },
            label
          )
        )
      );
      tabs.querySelector(".active").scrollIntoView({ block: "nearest", inline: "nearest" });
      const content = {
        world: () => form(schema.fields.world, project.world, project, changed),
        characters: () => peopleTab("characters"),
        groups: () => peopleTab("groups"),
        data_rag: () => [
          h("p", { class: "muted" }, "場所や決まりごとなど、全員が知っていること。"),
          loreCards(project.data_rag, project, changed, "まだ知識がありません。"),
        ],
        relations: relationsTab,
        preview: previewTab,
        finish: finishTab,
      }[tab]();
      body.replaceChildren(...[content].flat());
      body.scrollTop = 0;
    }
    draw();
  }

  // ------------------------------------------------------------------
  // Start screen
  // ------------------------------------------------------------------
  async function openHome() {
    const { body, close } = app.openModal({ title: "キャラ工房", className: "compact" });
    const status = h("div", { role: "status" });
    const failed = (err) => status.replaceChildren(notice("error", err.message));
    const guard = (work) => () => work().catch(failed);

    async function edit(id) {
      await openEditor(id);
      close(true); // moves the focus back to the page behind
      document.querySelector(".modal-card.studio .tab-btn.active")?.focus();
    }
    const start = async (character_ids) => edit((await json("/api/studio/projects", "POST", { character_ids })).id);

    const drafts = h("div", { class: "stack" });
    async function refresh() {
      const { projects } = await json("/api/studio/projects");
      drafts.replaceChildren(
        ...(projects.length
          ? projects.map((p) =>
              h(
                "div",
                { class: "studio-draft" },
                h(
                  "button",
                  { type: "button", onclick: guard(() => edit(p.id)) },
                  h("strong", {}, p.name || "名前のないワールド"),
                  h("small", { class: "muted" }, `キャラ${p.characters}人・${p.updated_at.replace("T", " ").slice(0, 16)}`)
                ),
                h(
                  "button",
                  {
                    type: "button",
                    class: "btn-danger",
                    "aria-label": `${p.name || "名前のないワールド"}の下書きを削除`,
                    onclick: guard(async () => {
                      if (!confirm(`下書き「${p.name || "名前のないワールド"}」を削除しますか？\nトークに追加したキャラは消えません。`)) return;
                      await json(`/api/studio/projects/${p.id}`, "DELETE");
                      await refresh();
                    }),
                  },
                  "削除"
                )
              )
            )
          : [h("p", { class: "muted" }, "まだ下書きはありません。")])
      );
    }

    const picked = new Set();
    const fromInstalled = button(
      "選んだキャラで下書きを作る",
      guard(async () => {
        if (!picked.size) throw new Error("キャラかグループを選んでください。");
        await start([...picked]);
      })
    );

    const confirmBox = h("div", {});
    const fileInput = h("input", {
      type: "file",
      accept: ".zip,application/zip",
      "aria-label": "ワールドのZIP",
      onchange: guard(async () => {
        confirmBox.replaceChildren();
        status.replaceChildren();
        const file = fileInput.files[0];
        if (!file) return;
        const info = await uploadZip("/api/studio/import/inspect", file);
        if (fileInput.files[0] !== file) return;
        const all = [...info.characters, ...info.groups];
        const old = all.filter((c) => c.exists).map((c) => c.name);
        const install = button("トークに追加する", async () => {
          install.disabled = true;
          try {
            const done = await uploadZip("/api/studio/import/install", file);
            confirmBox.replaceChildren();
            fileInput.value = "";
            status.replaceChildren(notice("", `追加しました：${[...done.characters, ...done.groups].join("、")}`));
          } catch (err) {
            failed(err);
          }
          install.disabled = false;
        }, "btn-primary");
        confirmBox.replaceChildren(
          notice(
            old.length ? "warn" : "",
            h("div", {}, `${info.worlds.join("、")}：${all.map((c) => c.name).join("、") || "キャラなし"}`),
            old.length
              ? h("div", {}, `同じ名前がすでにいるので、追加すると設定が上書きされます：${old.join("、")}（会話の履歴は消えません）`)
              : null,
            h(
              "div",
              { class: "btn-row" },
              install,
              button(
                "下書きとして開く",
                guard(async () => edit((await uploadZip("/api/studio/import/draft", file)).id))
              )
            )
          )
        );
      }),
    });

    body.append(
      h("section", { class: "panel-card stack" }, h("h3", {}, "下書き"), drafts, button("＋ 新しく作る", guard(() => start([])), "btn-primary")),
      h(
        "section",
        { class: "panel-card stack" },
        h("h3", {}, "いまいるキャラから作る"),
        h("p", { class: "muted" }, "コピーして編集します。グループを選ぶとメンバーも一緒に入ります。"),
        h(
          "div",
          { class: "studio-picks" },
          app.state.characters.map((c) =>
            checkbox(c.name, false, (on) => (on ? picked.add(c.id) : picked.delete(c.id)))
          )
        ),
        fromInstalled
      ),
      h(
        "section",
        { class: "panel-card stack" },
        h("h3", {}, "ZIPを読み込む"),
        h("p", { class: "muted" }, "工房で書き出したワールドのZIPを読み込めます。"),
        fileInput,
        confirmBox
      ),
      status
    );
    try {
      schema = schema || (await json("/api/studio/schema"));
      await refresh();
    } catch (err) {
      failed(err);
    }
  }

  app.registerTool({ order: 25, icon: "🎨", label: "キャラ工房", hint: "キャラやワールドを作る・配る", open: openHome });
})();
