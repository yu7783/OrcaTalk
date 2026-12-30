/** Backup, restore and chat export. */
(() => {
  const app = window.OrcaApp;
  const { h } = app;

  async function download(url, options, fallbackName) {
    const resp = await fetch(url, options);
    if (!resp.ok) throw new Error(await errorText(resp));
    const match = /filename\*=UTF-8''([^;]+)/.exec(resp.headers.get("Content-Disposition") || "");
    app.downloadBlob(match ? decodeURIComponent(match[1]) : fallbackName, await resp.blob());
  }

  async function errorText(resp) {
    const body = await resp.json().catch(() => ({}));
    if (resp.status === 403) return "復元は、OrcaTalkが動いているPCからだけ行えます。";
    return typeof body.detail === "string" ? body.detail : `HTTP ${resp.status}`;
  }

  async function upload(url, file) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/zip" },
      body: file,
    });
    if (!resp.ok) throw new Error(await errorText(resp));
    return resp.json();
  }

  function describe(info) {
    const c = info.counts || {};
    const when = String(info.created_at || "").replace("T", " ").slice(0, 16);
    return `${when} のバックアップ：メッセージ ${c.messages ?? 0}件、キャラ ${c.characters ?? 0}人、グループ ${c.groups ?? 0}、知識 ${c.lore ?? 0}件、添付 ${c.attachments ?? 0}件`;
  }

  function open() {
    let busy = false;
    const { body } = app.openModal({
      title: "バックアップ・書き出し",
      className: "compact",
      beforeClose: () => !busy,
    });
    const status = h("div", { class: "muted", role: "status" });

    // Runs one action at a time and shows what it is doing.
    async function run(button, label, action) {
      if (busy) return;
      busy = true;
      const text = button.textContent;
      button.disabled = true;
      button.textContent = label;
      status.className = "muted";
      status.textContent = "";
      try {
        await action();
      } catch (err) {
        status.className = "notice error";
        status.textContent = err.message;
      } finally {
        busy = false;
        button.disabled = false;
        button.textContent = text;
      }
    }

    const saveBtn = h("button", { class: "btn-primary", type: "button" }, "バックアップを保存");
    saveBtn.addEventListener("click", () =>
      run(saveBtn, "作成中...", async () => {
        await download("/api/backup", { method: "POST" }, "OrcaTalk-backup.zip");
        status.textContent = "バックアップを保存しました。";
      })
    );

    const fileInput = h("input", { type: "file", accept: ".zip,application/zip", "aria-label": "バックアップファイル" });
    const confirmBox = h("div", {});
    fileInput.addEventListener("change", async () => {
      confirmBox.replaceChildren();
      status.textContent = "";
      const file = fileInput.files?.[0];
      if (!file) return;
      try {
        const info = await upload("/api/backup/inspect", file);
        if (fileInput.files?.[0] !== file) return;
        const restoreBtn = h("button", { class: "btn-danger", type: "button" }, "今のデータと入れ替える");
        restoreBtn.addEventListener("click", () =>
          run(restoreBtn, "復元中...", async () => {
            const res = await upload("/api/backup/restore", file);
            confirmBox.replaceChildren();
            fileInput.value = "";
            status.className = "notice";
            status.textContent = `復元しました。入れ替える前のデータは data/backups/${res.safety_copy} に残しています。`;
          })
        );
        confirmBox.append(
          h(
            "div",
            { class: "notice warn stack" },
            h("div", {}, describe(info)),
            h("div", {}, "今の会話・キャラ・設定は、このバックアップの内容にすべて置き換わります。"),
            restoreBtn
          )
        );
      } catch (err) {
        status.className = "notice error";
        status.textContent = err.message;
      }
    });

    const target = h(
      "select",
      { "aria-label": "書き出すトーク" },
      h("option", { value: "" }, "すべてのトーク（ZIP）"),
      app.state.characters.map((c) => h("option", { value: String(c.id) }, c.name))
    );
    target.value = String(app.state.activeCharacter?.id ?? "");
    const exportButton = (format, label) => {
      const btn = h("button", { class: "btn-secondary", type: "button" }, label);
      btn.addEventListener("click", () =>
        run(btn, "書き出し中...", async () => {
          const params = new URLSearchParams({ format });
          if (target.value) params.set("character_id", target.value);
          await download(`/api/export?${params}`, {}, `talk.${format}`);
          status.textContent = "トークを書き出しました。";
        })
      );
      return btn;
    };

    body.append(
      h(
        "section",
        { class: "panel-card stack" },
        h("h3", {}, "バックアップ"),
        h("p", { class: "muted" }, "会話・キャラ・知識・設定・添付ファイルを1つのZIPに保存します。APIキーと、ペアリングしたスマホの情報は入りません。"),
        h("div", { class: "btn-row" }, saveBtn)
      ),
      h(
        "section",
        { class: "panel-card stack" },
        h("h3", {}, "復元"),
        h("p", { class: "muted" }, "接続先・APIキー・スマホの接続設定は、このPCのものがそのまま残ります。"),
        fileInput,
        confirmBox
      ),
      h(
        "section",
        { class: "panel-card stack" },
        h("h3", {}, "トークを読める形で書き出す"),
        h("div", { class: "form-field" }, target),
        h("div", { class: "btn-row" }, exportButton("html", "HTMLで保存"), exportButton("txt", "テキストで保存"))
      ),
      status
    );
  }

  app.registerTool({ order: 30, icon: "💾", label: "バックアップ・書き出し", hint: "保存・復元、HTMLやテキストへ", open });
})();
