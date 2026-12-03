"""World Pack Store dialog for searching and installing worlds/characters in OrcaTalk PC."""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pc_app.api_client import MomoRestClient
from pc_app.theme import BORDER_SUBTLE, MOMO_PINK, MOMO_PINK_DARK, TEXT_MAIN, TEXT_SUB


class WorldStoreDialog(QDialog):
    """Dialog for browsing, searching, and installing World Packs from OrcaTalk-worlds."""

    installed_changed = Signal(dict)

    def __init__(
        self,
        rest: MomoRestClient,
        default_repo_url: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.rest = rest
        self.setWindowTitle("🌐 World Pack Store — ワールド＆キャラ追加")
        self.resize(740, 580)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Repo URL bar
        repo_row = QHBoxLayout()
        repo_lbl = QLabel("Repo:")
        repo_lbl.setStyleSheet(f"font-weight: 700; color: {TEXT_MAIN};")
        self.repo_edit = QLineEdit(default_repo_url)
        self.repo_edit.setPlaceholderText("https://raw.githubusercontent.com/.../manifest.json")
        self.btn_refresh = QPushButton("再読込")
        self.btn_refresh.clicked.connect(lambda: self.load_catalog(refresh=True))
        repo_row.addWidget(repo_lbl)
        repo_row.addWidget(self.repo_edit, 1)
        repo_row.addWidget(self.btn_refresh)
        root.addLayout(repo_row)

        # Search + Language filter
        filter_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("作品名・ワールド・キャラクター・タグを検索...")
        self.search_edit.setClearButtonEnabled(True)
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("全言語", "all")
        self.lang_combo.addItem("JA", "JA")
        self.lang_combo.addItem("EN", "EN")
        filter_row.addWidget(self.search_edit, 1)
        filter_row.addWidget(self.lang_combo)
        root.addLayout(filter_row)

        self.status_lbl = QLabel("カタログを読み込み中...")
        self.status_lbl.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        root.addWidget(self.status_lbl)

        # Scrollable catalog list
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(10)
        scroll.setWidget(self.list_host)
        root.addWidget(scroll, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close_btn = QPushButton("閉じる")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(lambda: self.load_catalog(refresh=False))
        self.search_edit.textChanged.connect(self._search_timer.start)
        self.lang_combo.currentIndexChanged.connect(lambda: self.load_catalog(refresh=False))

        QTimer.singleShot(50, lambda: self.load_catalog(refresh=False))

    def _clear_list(self) -> None:
        while self.list_lay.count():
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def load_catalog(self, refresh: bool = False) -> None:
        self.status_lbl.setText("カタログを取得中...")
        repo_url = self.repo_edit.text().strip() or None
        q = self.search_edit.text().strip()
        lang = str(self.lang_combo.currentData() or "all")
        try:
            data = self.rest.get_world_catalog(q=q, lang=lang, repo_url=repo_url, refresh=refresh)
        except Exception as exc:
            self._clear_list()
            self.status_lbl.setText(f"カタログ取得に失敗しました: {exc}")
            return

        if not self.repo_edit.text().strip() and data.get("repo_url"):
            self.repo_edit.setText(str(data["repo_url"]))
        self._render_catalog(data)

    def _render_catalog(self, data: dict[str, Any]) -> None:
        self._clear_list()
        worlds = data.get("worlds") or []
        installed = set(data.get("installed_names") or [])
        if not worlds:
            self.status_lbl.setText("一致するワールド・キャラクターが見つかりませんでした。")
            self.list_lay.addStretch(1)
            return

        self.status_lbl.setText(f"{len(worlds)} 件のワールドが見つかりました")
        for w in worlds:
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
            )
            clay = QVBoxLayout(card)
            clay.setContentsMargins(12, 10, 12, 10)
            clay.setSpacing(8)

            # World header
            wh = QHBoxLayout()
            title = QLabel(f"[{w.get('language', w.get('lang', ''))}] {w.get('name', '')}")
            title.setStyleSheet(f"font-size: 14px; font-weight: 800; color: {TEXT_MAIN}; border: none;")
            wh.addWidget(title, 1)
            w_btn = QPushButton("ワールド一括追加")
            w_btn.setStyleSheet(
                f"QPushButton {{ background: {MOMO_PINK}; color: #fff; border: none; border-radius: 6px; padding: 5px 10px; font-weight: 700; }}"
                f"QPushButton:hover {{ background: {MOMO_PINK_DARK}; }}"
            )
            w_btn.clicked.connect(
                lambda _checked=False, p=w["path"], b=w_btn: self._install("world", p, b)
            )
            wh.addWidget(w_btn)
            clay.addLayout(wh)

            if w.get("description"):
                desc = QLabel(str(w["description"]))
                desc.setWordWrap(True)
                desc.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px; border: none;")
                clay.addWidget(desc)

            for g in w.get("groups") or []:
                g_row = QHBoxLayout()
                g_lbl = QLabel(f"👥 {g.get('name', '')} — {g.get('subtitle', '')}")
                g_lbl.setStyleSheet(f"font-weight: 700; color: {TEXT_MAIN}; border: none;")
                g_row.addWidget(g_lbl, 1)
                g_done = g.get("name") in installed
                g_btn = QPushButton("追加済み ✓" if g_done else "グループ追加")
                g_btn.clicked.connect(
                    lambda _checked=False, p=g["path"], b=g_btn: self._install("group", p, b)
                )
                g_row.addWidget(g_btn)
                clay.addLayout(g_row)

                for c in g.get("characters") or []:
                    self._add_char_row(clay, c, installed)

            for c in w.get("characters") or []:
                self._add_char_row(clay, c, installed)

            self.list_lay.addWidget(card)
        self.list_lay.addStretch(1)

    def _add_char_row(
        self, parent_lay: QVBoxLayout, c: dict[str, Any], installed: set[str]
    ) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(16, 0, 0, 0)
        lbl = QLabel(f"• {c.get('name', '')}  ({c.get('subtitle', '')})")
        lbl.setStyleSheet(f"color: {TEXT_MAIN}; font-size: 12.5px; border: none;")
        row.addWidget(lbl, 1)
        c_done = c.get("name") in installed
        btn = QPushButton("追加済み ✓" if c_done else "追加")
        btn.clicked.connect(
            lambda _checked=False, p=c["path"], b=btn: self._install("character", p, b)
        )
        row.addWidget(btn)
        parent_lay.addLayout(row)

    def _install(self, item_type: str, path: str, btn: QPushButton) -> None:
        repo_url = self.repo_edit.text().strip() or None
        btn.setEnabled(False)
        btn.setText("追加中...")
        try:
            res = self.rest.install_world_item(
                item_type=item_type, path=path, repo_url=repo_url
            )
            btn.setText("追加済み ✓")
            self.status_lbl.setText(f"追加完了: {res.get('world', '')} ({item_type})")
            self.installed_changed.emit(res)
        except Exception as exc:
            btn.setEnabled(True)
            btn.setText("追加")
            QMessageBox.warning(self, "追加エラー", f"ワールドデータの追加に失敗しました:\n{exc}")
