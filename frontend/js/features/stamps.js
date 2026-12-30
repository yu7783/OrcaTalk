/** Stamps in the composer and the timeline, and reactions on bubbles. */
(() => {
  const app = window.OrcaApp;
  const { h, request } = app;

  let catalog = null;
  let popup = null;

  async function loadCatalog() {
    catalog = catalog || (await (await request("/api/stamps")).json());
    return catalog;
  }

  // One popup at a time, next to the button that opened it.
  function closePopup(refocus = false) {
    if (!popup) return;
    const { node, opener } = popup;
    popup = null;
    node.remove();
    opener.setAttribute("aria-expanded", "false");
    if (refocus) opener.focus();
  }

  function openPopup(opener, className, label, items) {
    const again = popup?.opener === opener;
    closePopup();
    if (again) return;
    const node = h("div", { class: `stamp-popup ${className}`, role: "dialog", "aria-label": label }, items);
    document.body.appendChild(node);
    const at = opener.getBoundingClientRect();
    const size = node.getBoundingClientRect();
    node.style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - size.width - 8))}px`;
    node.style.top = `${at.top - size.height - 8 > 8 ? at.top - size.height - 8 : at.bottom + 8}px`;
    popup = { node, opener };
    opener.setAttribute("aria-expanded", "true");
    node.querySelector("button")?.focus();
  }

  document.addEventListener("click", (e) => {
    if (popup && !popup.node.contains(e.target) && !popup.opener.contains(e.target)) closePopup();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && popup) {
      e.stopPropagation();
      closePopup(true);
    }
  }, true);
  window.addEventListener("resize", () => closePopup());

  // ------------------------------------------------------------------
  // Reactions
  // ------------------------------------------------------------------
  async function react(msg, emoji) {
    const mine = (msg.reactions || []).find((r) => r.reactor_id === 0);
    const remove = mine?.emoji === emoji;
    try {
      const resp = await request(`/api/messages/${msg.id}/reaction`, {
        method: remove ? "DELETE" : "PUT",
        ...(remove ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ emoji }) }),
      });
      update(msg.id, (await resp.json()).reactions);
    } catch (err) {
      app.toast(err.message);
    }
  }

  function paint(msg, box) {
    const byEmoji = new Map();
    (msg.reactions || []).forEach((r) => byEmoji.set(r.emoji, [...(byEmoji.get(r.emoji) || []), r]));
    box.replaceChildren(
      ...[...byEmoji].map(([emoji, people]) => {
        const mine = people.some((r) => r.reactor_id === 0);
        const names = people.map((r) => (r.reactor_id === 0 ? "あなた" : r.name || "？")).join("、");
        const label = `${emoji} ${names}`;
        const inner = [emoji, people.length > 1 ? ` ${people.length}` : ""];
        return msg.role === "assistant"
          ? h(
              "button",
              {
                type: "button",
                class: `reaction ${mine ? "mine" : ""}`,
                title: names,
                "aria-label": label,
                "aria-pressed": String(mine),
                onclick: () => react(msg, emoji),
              },
              inner
            )
          : h("span", { class: "reaction", title: names, role: "img", "aria-label": label }, inner);
      })
    );
    box.classList.toggle("hidden", !byEmoji.size);
  }

  function update(messageId, reactions) {
    const msg = app.state.messages.find((m) => m.id === messageId);
    if (!msg) return;
    msg.reactions = reactions;
    const box = app.dom.chatMessages.querySelector(`.msg-row[data-msg-id="${messageId}"] .reactions`);
    if (!box) return;
    const { chatScroll } = app.dom;
    const atBottom = chatScroll.scrollHeight - chatScroll.scrollTop - chatScroll.clientHeight < 40;
    paint(msg, box);
    if (atBottom) chatScroll.scrollTo({ top: chatScroll.scrollHeight, behavior: "instant" });
  }

  app.on("ws:reaction_updated", (data) => update(data.message_id, data.reactions));

  async function pickReaction(opener, msg) {
    try {
      await loadCatalog();
    } catch (err) {
      app.toast(err.message);
      return;
    }
    openPopup(
      opener,
      "reaction-picker",
      "リアクション",
      catalog.reactions.map((emoji) =>
        h(
          "button",
          {
            type: "button",
            onclick: () => {
              closePopup(true);
              react(msg, emoji);
            },
          },
          emoji
        )
      )
    );
  }

  app.addMessageDecorator((msg, { col, bubble, meta }) => {
    const saveBtn = meta.querySelector(".save-rag-btn");
    const stamp = msg.metadata?.stamp;
    if (stamp && /^[a-z]+$/.test(stamp)) {
      const label = msg.content.replace(/^\[スタンプ\]\s*/, "");
      const img = h("img", { src: `/stamps/${stamp}.svg`, alt: `スタンプ：${label}`, width: 132, height: 132 });
      img.addEventListener("error", () => {
        bubble.classList.remove("stamp-bubble");
        bubble.textContent = msg.content;
      });
      bubble.classList.add("stamp-bubble");
      bubble.replaceChildren(img);
    }
    if (msg.role === "assistant") {
      const btn = h(
        "button",
        {
          type: "button",
          class: "react-btn",
          title: "リアクション",
          "aria-label": "リアクション",
          "aria-expanded": "false",
          onclick: () => pickReaction(btn, msg),
        },
        "☺"
      );
      let actions = meta.querySelector(".msg-actions");
      if (!actions) {
        actions = h("div", { class: "msg-actions" });
        saveBtn.replaceWith(actions);
        actions.append(saveBtn);
      }
      actions.append(btn);
      if (stamp) saveBtn.remove();
    }
    const box = h("div", { class: "reactions" });
    paint(msg, box);
    col.appendChild(box);
  });

  // ------------------------------------------------------------------
  // Composer
  // ------------------------------------------------------------------
  async function send(stamp) {
    window.OrcaSound.unlock();
    closePopup();
    const chat = app.state.activeCharacter;
    if (!chat) return;
    try {
      if (app.state.viewingPast) await app.returnToLatest();
      await request("/api/messages", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ character_id: chat.id, stamp }),
      });
    } catch (err) {
      app.toast(`送信できませんでした: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const input = document.getElementById("message-input");
    const btn = h(
      "button",
      {
        type: "button",
        class: "stamp-btn",
        title: "スタンプ",
        "aria-label": "スタンプ",
        "aria-expanded": "false",
        onclick: async () => {
          try {
            await loadCatalog();
          } catch (err) {
            app.toast(err.message);
            return;
          }
          openPopup(
            btn,
            "stamp-picker",
            "スタンプ",
            catalog.stamps.map(({ id, label }) =>
              h(
                "button",
                { type: "button", title: label, onclick: () => send(id) },
                h("img", { src: `/stamps/${id}.svg`, alt: label, width: 72, height: 72 })
              )
            )
          );
        },
      },
      h("img", { src: "/stamps/yay.svg", alt: "", width: 28, height: 28 })
    );
    input.before(btn);
  });
})();
