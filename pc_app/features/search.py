"""Message search results below the character list."""

from __future__ import annotations

import html
import re
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from pc_app.theme import ACCENT_DARK, ACCENT_SOFT, BORDER_SUBTLE, TEXT_MAIN, TEXT_SUB

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow

_MORE = -1


def highlight(text: str, terms: list[str]) -> str:
    """Escape ``text`` for rich text and mark every occurrence of the search words."""
    if not terms:
        return html.escape(text)
    pattern = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.IGNORECASE)
    out, pos = [], 0
    for m in pattern.finditer(text):
        out.append(html.escape(text[pos : m.start()]))
        out.append(f'<span style="background:#FDE68A;color:#0F172A;">{html.escape(m.group())}</span>')
        pos = m.end()
    return "".join(out) + html.escape(text[pos:])


class SearchPanel(QWidget):
    def __init__(self, window: "OrcaMainWindow") -> None:
        super().__init__()
        self.win = window
        self._terms: list[str] = []
        self._last_id: int | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.title = QLabel("メッセージ")
        self.title.setStyleSheet(
            f"background: #FFFFFF; color: {TEXT_SUB}; font-size: 11.5px; font-weight: 700; "
            f"padding: 8px 14px 4px; border-top: 1px solid {BORDER_SUBTLE};"
        )
        lay.addWidget(self.title)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            f"""
            QListWidget {{ border: none; padding: 2px 8px; background: #FFFFFF; outline: none; }}
            QListWidget::item {{ border-radius: 10px; }}
            QListWidget::item:hover, QListWidget::item:selected {{ background: {ACCENT_SOFT}; }}
            """
        )
        self.list.itemClicked.connect(self._activate)
        self.list.itemActivated.connect(self._activate)
        lay.addWidget(self.list)
        self.hide()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.search)

    def set_query(self, text: str) -> None:
        self._query = text.strip()
        self.list.clear()
        self.title.setText("メッセージ")
        self.setVisible(bool(self._query))
        if self._query:
            self._timer.start()
        else:
            self._timer.stop()

    def search(self, before_id: int | None = None) -> None:
        try:
            res = self.win.rest.search_messages(self._query, before_id=before_id)
        except Exception as exc:
            self.title.setText(f"検索できませんでした: {exc}")
            return
        self._terms = res["terms"]
        if not res["results"] and before_id is None:
            self.title.setText("一致するメッセージはありません")
        for r in res["results"]:
            self._add_row(r)
        if res["has_more"]:
            self._last_id = int(res["results"][-1]["id"])
            item = QListWidgetItem("さらに表示")
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setData(Qt.ItemDataRole.UserRole, (_MORE, _MORE))
            self.list.addItem(item)

    def _add_row(self, r: dict[str, Any]) -> None:
        who = "自分" if r["role"] == "user" else (r["sender_name"] or r["character_name"])
        when = f"{r['created_at'][:10].replace('-', '/')} {r['created_at'][11:16]}"
        label = QLabel(
            f'<div style="color:{ACCENT_DARK};font-size:11px;"><b>{html.escape(r["character_name"])}</b>'
            f'<span style="color:{TEXT_SUB};">　{when}</span></div>'
            f'<div style="color:{TEXT_MAIN};font-size:12px;">{html.escape(who)}: '
            f"{highlight(r['snippet'], self._terms)}</div>"
        )
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        label.setStyleSheet("background: transparent; padding: 5px 8px;")
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, (int(r["character_id"]), int(r["id"])))
        width = max(180, self.list.viewport().width() - 8)
        item.setSizeHint(QSize(0, min(74, label.heightForWidth(width) + 4)))
        self.list.addItem(item)
        self.list.setItemWidget(item, label)

    def _activate(self, item: QListWidgetItem) -> None:
        character_id, message_id = item.data(Qt.ItemDataRole.UserRole)
        if message_id == _MORE:
            self.list.takeItem(self.list.row(item))
            self.search(before_id=self._last_id)
            return
        try:
            self.win.history.open_message(character_id, message_id)
        except Exception as exc:
            self.win._show_error_banner(str(exc))
