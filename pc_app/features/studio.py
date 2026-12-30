"""Character studio: write characters and worlds, try them out, share them as a ZIP."""

from __future__ import annotations

import base64
import copy
import secrets
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pc_app.features.common import BusyRunner, hint_label
from pc_app.theme import DIALOG_COMMON_QSS, set_button_role
from pc_app.widgets import AvatarWidget

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow

_ZIP_FILTER = "OrcaTalk ワールド (*.zip)"
_SAVE_DELAY_MS = 800
_PREVIEW_TIMEOUT = 600.0
_EMPTY: dict[str, Any] = {"lines": [], "dialogues": [], "members": [], "check": False, "number": 5}

Changed = Callable[[str], None]


def blank(fields: list[dict[str, Any]]) -> dict[str, Any]:
    return {f["key"]: copy.copy(_EMPTY.get(f["kind"], "")) for f in fields if f["kind"] != "avatar"}


def new_person(fields: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **blank(fields),
        "id": secrets.token_hex(4),
        "avatar_text": "",
        "avatar_color": "#2391A6",
        "avatar_image": "",
        "lore": [],
    }


def square_image(path: str) -> str:
    """The middle of a picture as a small JPEG data URL, or "" when it cannot be read."""
    image = QImage(path)
    if image.isNull():
        return ""
    side = min(image.width(), image.height())
    image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side).scaled(
        256, 256, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    canvas = QImage(image.size(), QImage.Format.Format_RGB32)
    canvas.fill(QColor("white"))  # JPEG has no transparency
    painter = QPainter(canvas)
    painter.drawImage(0, 0, image)
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    canvas.save(buf, "JPEG", 85)
    return "data:image/jpeg;base64," + base64.b64encode(bytes(buf.data())).decode("ascii")


def _button(label: str, on_click: Callable[[], Any], role: str = "") -> QPushButton:
    btn = QPushButton(label)
    btn.setAutoDefault(False)
    if role:
        set_button_role(btn, role)
    btn.clicked.connect(lambda _checked=False: on_click())
    return btn


def _row(*widgets: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    for w in widgets:
        row.addWidget(w)
    row.addStretch()
    return row


def _clear(layout: Any) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


def _scroll(inner: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    area.setWidget(inner)
    return area


class _WheelGuard(QObject):
    """Scrolling the page must not change a field that happens to be under the pointer."""

    def eventFilter(self, widget: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel and not widget.hasFocus():  # type: ignore[attr-defined]
            event.ignore()
            return True
        return False


# ----------------------------------------------------------------------
# Form fields. Each control writes straight into ``item`` and calls changed(key).
# ----------------------------------------------------------------------
class AvatarField(QWidget):
    def __init__(self, item: dict[str, Any], changed: Callable[[], None]) -> None:
        super().__init__()
        self._item, self._changed = item, changed
        self._face = AvatarWidget(size=44)
        self._face.set_character(item)
        letter = QLineEdit(item["avatar_text"])
        letter.setMaxLength(2)
        letter.setFixedWidth(64)
        letter.setPlaceholderText("文字")
        letter.setAccessibleName("アイコンの文字")
        letter.textChanged.connect(lambda t: self._set("avatar_text", t))
        row = _row(
            self._face,
            letter,
            _button("色...", self._pick_color),
            _button("画像を選ぶ...", self._pick_image),
            _button("画像を外す", lambda: self._set("avatar_image", "")),
        )
        row.setContentsMargins(0, 0, 0, 0)
        self.setLayout(row)

    def _set(self, key: str, value: str) -> None:
        self._item[key] = value
        self._face.set_character(self._item)
        self._changed()

    def _pick_color(self) -> None:
        color = QColorDialog.getColor(QColor(self._item["avatar_color"]), self, "アイコンの色")
        if color.isValid():
            self._set("avatar_color", color.name())

    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "アイコン画像を選択", "", "画像 (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        image = square_image(path)
        if image:
            self._set("avatar_image", image)
        else:
            QMessageBox.warning(self, "画像", "この画像は読み込めませんでした。")


class DialoguesField(QWidget):
    def __init__(self, pairs: list[dict[str, str]], changed: Callable[[], None]) -> None:
        super().__init__()
        self._pairs, self._changed = pairs, changed
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._draw()

    def _draw(self) -> None:
        _clear(self._lay)
        for pair in self._pairs:
            row = QHBoxLayout()
            for side, label in (("user", "あなたの発言"), ("assistant", "キャラの返事")):
                edit = QPlainTextEdit(pair[side])
                edit.setPlaceholderText(label)
                edit.setAccessibleName(label)
                edit.setTabChangesFocus(True)
                edit.setFixedHeight(56)
                edit.textChanged.connect(lambda e=edit, p=pair, s=side: self._set(p, s, e.toPlainText()))
                row.addWidget(edit)
            row.addWidget(_button("消す", lambda p=pair: self._remove(p)))
            self._lay.addLayout(row)
        self._lay.addLayout(_row(_button("＋ 見本を足す", self._add)))

    def _set(self, pair: dict[str, str], side: str, text: str) -> None:
        pair[side] = text
        self._changed()

    def _add(self) -> None:
        self._pairs.append({"user": "", "assistant": ""})
        self._draw()
        self._changed()

    def _remove(self, pair: dict[str, str]) -> None:
        self._pairs[:] = [p for p in self._pairs if p is not pair]
        self._draw()
        self._changed()


class Form(QWidget):
    def __init__(
        self, fields: list[dict[str, Any]], item: dict[str, Any], project: dict[str, Any], changed: Changed
    ) -> None:
        super().__init__()
        self._item, self._project, self._changed = item, project, changed
        self._wheel = _WheelGuard(self)
        self.controls: dict[str, QWidget] = {}
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(8, 2, 10, 2)
        self.lay.setSpacing(5)
        for field in fields:
            control = self._control(field)
            control.setAccessibleName(field["label"])
            self.controls[field["key"]] = control
            if field["kind"] != "check":
                label = QLabel(field["label"])
                label.setStyleSheet("font-weight: 700; font-size: 12.5px;")
                self.lay.addWidget(label)
                if field["hint"]:
                    self.lay.addWidget(hint_label(field["hint"]))
            self.lay.addWidget(control)
            self.lay.addSpacing(6)

    def _set(self, key: str, value: Any) -> None:
        self._item[key] = value
        self._changed(key)

    def _control(self, field: dict[str, Any]) -> QWidget:
        key, kind = field["key"], field["kind"]
        if kind == "avatar":
            return AvatarField(self._item, lambda: self._changed(key))
        value = self._item[key]
        if kind == "dialogues":
            return DialoguesField(value, lambda: self._changed(key))
        if kind == "members":
            return self._members(key, value)
        if kind == "check":
            box = QCheckBox(field["label"])
            box.setChecked(value)
            box.toggled.connect(lambda on: self._set(key, on))
            return box
        if kind in ("area", "lines"):
            area = QPlainTextEdit(value if kind == "area" else "\n".join(value))
            area.setTabChangesFocus(True)
            area.setFixedHeight(92 if kind == "area" else 70)

            def store() -> None:
                text = area.toPlainText()
                self._set(key, text if kind == "area" else [t for t in text.split("\n") if t.strip()])

            area.textChanged.connect(store)
            return area
        if kind == "number":
            spin = QSpinBox()
            spin.setRange(field["min"], field["max"])
            spin.setValue(value)
            spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            spin.installEventFilter(self._wheel)
            spin.valueChanged.connect(lambda n: self._set(key, n))
            return spin
        if kind in ("select", "character"):
            combo = QComboBox()
            options = field.get("options") or [
                ["", "選んでください"],
                *([c["id"], c["name"] or "名前なし"] for c in self._project["characters"]),
            ]
            for data, label in options:
                combo.addItem(label, data)
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            combo.installEventFilter(self._wheel)
            combo.currentIndexChanged.connect(lambda _i: self._set(key, combo.currentData()))
            return combo
        line = QLineEdit(value)
        line.setCursorPosition(0)
        line.textChanged.connect(lambda t: self._set(key, t))
        return line

    def _members(self, key: str, value: list[str]) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        for c in self._project["characters"]:
            check = QCheckBox(c["name"] or "名前なし")
            check.setChecked(c["id"] in value)

            def toggle(on: bool, cid: str = c["id"]) -> None:
                others = [m for m in self._item[key] if m != cid]
                self._set(key, [*others, cid] if on else others)

            check.toggled.connect(toggle)
            lay.addWidget(check)
        if not self._project["characters"]:
            lay.addWidget(hint_label("先に「キャラ」でメンバーになる人を作ってください。"))
        return box


class ListEditor(QWidget):
    """Entries of a list with the form of the selected one next to or below them."""

    def __init__(
        self,
        entries: list[dict[str, Any]],
        fields: list[dict[str, Any]],
        project: dict[str, Any],
        changed: Changed,
        *,
        word: str,
        title: Callable[[dict[str, Any]], str],
        create: Callable[[], dict[str, Any]],
        beside: bool = True,
        tail: Optional[Callable[[dict[str, Any]], QWidget]] = None,
        removed: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__()
        self._entries, self._fields, self._project, self._changed = entries, fields, project, changed
        self._word, self._title, self._create = word, title, create
        self._beside, self._tail, self._removed = beside, tail, removed
        self.form: Optional[Form] = None

        self.list = QListWidget()
        self.list.setAccessibleName(word)
        self.add_btn = _button(f"＋ {word}", self.add)
        self.remove_btn = _button("削除", self.remove, "danger")
        side = QVBoxLayout()
        side.addWidget(self.list)
        side.addLayout(_row(self.add_btn, self.remove_btn))
        lay = QHBoxLayout(self) if beside else QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if beside:
            self.list.setFixedWidth(210)
        else:
            self.list.setFixedHeight(104)
        lay.addLayout(side)
        self._detail = QVBoxLayout()
        lay.addLayout(self._detail, 1)

        for entry in entries:
            self.list.addItem(QListWidgetItem(title(entry)))
        self.list.currentRowChanged.connect(self._show)
        # A nested list starts closed; a page starts with its first entry.
        if entries and beside:
            self.list.setCurrentRow(0)
        else:
            self._show(-1)

    def _show(self, row: int) -> None:
        _clear(self._detail)
        self.form = None
        self.remove_btn.setEnabled(row >= 0)
        if row < 0:
            if self._beside:
                self._detail.addWidget(hint_label(f"「＋ {self._word}」で作れます。"))
                self._detail.addStretch()
            return
        entry = self._entries[row]

        def changed(key: str) -> None:
            self.list.item(self._row_of(entry)).setText(self._title(entry))
            self._changed(key)

        self.form = Form(self._fields, entry, self._project, changed)
        if self._tail is not None:
            self.form.lay.addWidget(self._tail(entry))
        if self._beside:
            self.form.lay.addStretch()
            self._detail.addWidget(_scroll(self.form))
        else:
            self._detail.addWidget(self.form)

    def _row_of(self, entry: dict[str, Any]) -> int:
        return next(i for i, e in enumerate(self._entries) if e is entry)

    def add(self) -> None:
        entry = self._create()
        self._entries.append(entry)
        self.list.addItem(QListWidgetItem(self._title(entry)))
        self.list.setCurrentRow(len(self._entries) - 1)
        self._changed("")
        if self.form is not None:
            next(iter(self.form.controls.values())).setFocus()

    def remove(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        entry = self._entries[row]
        question = f"{self._word}「{self._title(entry)}」を下書きから消しますか？"
        if QMessageBox.question(self, "削除", question) != QMessageBox.StandardButton.Yes:
            return
        del self._entries[row]
        self.list.blockSignals(True)
        self.list.takeItem(row)
        self.list.blockSignals(False)
        if self._removed is not None:
            self._removed(entry)
        self._show(self.list.currentRow())
        self._changed("")


# ----------------------------------------------------------------------
# Editor
# ----------------------------------------------------------------------
class StudioEditor(QDialog):
    def __init__(self, parent: QWidget, rest: Any, schema: dict[str, Any], loaded: dict[str, Any]) -> None:
        super().__init__(parent)
        self.rest = rest
        self.fields = schema["fields"]
        self._memory_category = schema["memory_category"]
        self.project_id = int(loaded["id"])
        self.project: dict[str, Any] = loaded["data"]
        self._revision = int(loaded["revision"])
        self._dirty = False
        self._conflict = False
        self._after_save: list[Callable[[], None]] = []
        self._talk_target = ""
        self.talk: list[dict[str, str]] = []
        self.log: Optional[QTextBrowser] = None

        self.setWindowTitle("キャラ工房")
        self.resize(900, 700)
        self.setStyleSheet(DIALOG_COMMON_QSS)
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.save_status = hint_label("自動で保存されます")
        self.status = hint_label("")
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.save_status)
        root.addWidget(self.status)
        # Saving goes on while the user types; a test reply may take long, so it can be left.
        self._saver = BusyRunner(self, self.save_status, block=False)
        self.talker = BusyRunner(self, self.status, block=False)
        self.runner = BusyRunner(self, self.status)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_SAVE_DELAY_MS)
        self._timer.timeout.connect(self.save)

        self._pages: list[tuple[QWidget, Callable[[], QWidget]]] = []
        for label, build in (
            ("ワールド", self._world_page),
            ("キャラ", lambda: self._people_page("characters")),
            ("グループ", lambda: self._people_page("groups")),
            ("共通の知識", self._lore_page),
            ("関係", self._relations_page),
            ("試し会話", self._preview_page),
            ("仕上げ", self._finish_page),
        ):
            page = QWidget()
            QVBoxLayout(page)
            self._pages.append((page, build))
            self.tabs.addTab(page, label)
        self.tabs.currentChanged.connect(self._open_page)
        self._open_page(0)

    def _open_page(self, index: int) -> None:
        """Pages show each other's names, so they are built again whenever they are opened."""
        self.log = None
        self.status.setText("")
        for page, _build in self._pages:
            _clear(page.layout())
        page, build = self._pages[index]
        page.layout().addWidget(build())

    # -- saving ----------------------------------------------------------
    def changed(self, _key: str = "") -> None:
        self._dirty = True
        if not self._conflict:
            self._timer.start()

    def save(self, then: Optional[Callable[[], None]] = None) -> None:
        if then is not None:
            self._after_save.append(then)
        self._timer.stop()
        if self._saver.busy:
            return  # _saved continues
        if not self._dirty:
            callbacks, self._after_save = self._after_save, []
            for fn in callbacks:
                fn()
            return
        self._dirty = False
        body = {"revision": self._revision, "data": copy.deepcopy(self.project)}
        self._saver.run(
            "保存中...",
            lambda: self.rest.call("PUT", f"/api/studio/projects/{self.project_id}", body),
            self._saved,
            self._save_failed,
        )

    def _saved(self, res: dict[str, Any]) -> None:
        self._revision = int(res["revision"])
        self.save_status.setText("保存しました")
        self.save()

    def _save_failed(self, error: Exception) -> None:
        self._dirty = True
        status = getattr(getattr(error, "response", None), "status_code", 0)
        self._conflict = status in (404, 409)
        self.save_status.setText(f"保存できていません：{error}")
        callbacks, self._after_save = self._after_save, []
        if self._close in callbacks and (
            QMessageBox.question(self, "キャラ工房", "最後の変更を保存できていません。このまま閉じますか？")
            == QMessageBox.StandardButton.Yes
        ):
            self._close()

    def _close(self) -> None:
        self._timer.stop()
        super().reject()

    def reject(self) -> None:
        if not self.runner.busy:
            self.save(self._close)

    def closeEvent(self, event: Any) -> None:
        event.ignore()
        self.reject()

    # -- pages -------------------------------------------------------------
    def _world_page(self) -> QWidget:
        form = Form(self.fields["world"], self.project["world"], self.project, self.changed)
        form.lay.addStretch()
        return _scroll(form)

    def _people_page(self, kind: str) -> QWidget:
        word = "グループ" if kind == "groups" else "キャラ"

        def tail(person: dict[str, Any]) -> QWidget:
            box = QGroupBox(f"この{word}だけの知識")
            QVBoxLayout(box).addWidget(self._lore_editor(person["lore"], beside=False))
            return box

        def removed(person: dict[str, Any]) -> None:
            for g in self.project["groups"]:
                g["members"] = [m for m in g["members"] if m != person["id"]]
            self.project["relations"] = [
                r for r in self.project["relations"] if person["id"] not in (r["source"], r["target"])
            ]

        self.editor = ListEditor(
            self.project[kind],
            self.fields[kind],
            self.project,
            self.changed,
            word=word,
            title=lambda p: p["name"] or "名前なし",
            create=lambda: new_person(self.fields[kind]),
            tail=tail,
            removed=removed,
        )
        return self.editor

    def _lore_editor(self, entries: list[dict[str, Any]], beside: bool = True) -> ListEditor:
        def title(e: dict[str, Any]) -> str:
            mark = "（会話の記憶）" if e["category"] == self._memory_category else ""
            return (e["title"] or "タイトルなし") + mark

        return ListEditor(
            entries,
            self.fields["lore"],
            self.project,
            self.changed,
            word="知識",
            title=title,
            create=lambda: {**blank(self.fields["lore"]), "category": "背景設定"},
            beside=beside,
        )

    def _lore_page(self) -> QWidget:
        self.editor = self._lore_editor(self.project["data_rag"])
        return self._with_hint("場所や決まりごとなど、全員が知っていること。", self.editor)

    def _relations_page(self) -> QWidget:
        def title(r: dict[str, Any]) -> str:
            names = {c["id"]: c["name"] for c in self.project["characters"]}
            return f"{names.get(r['source']) or '？'} → {names.get(r['target']) or '？'}"

        self.editor = ListEditor(
            self.project["relations"],
            self.fields["relations"],
            self.project,
            self.changed,
            word="関係",
            title=title,
            create=lambda: {**blank(self.fields["relations"]), "close": True},
        )
        return self._with_hint("キャラどうしの仲や呼び方。A→BとB→Aは別々に書けます。", self.editor)

    @staticmethod
    def _with_hint(text: str, widget: QWidget) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(hint_label(text))
        lay.addWidget(widget, 1)
        return page

    # -- test chat -----------------------------------------------------------
    def _preview_page(self) -> QWidget:
        people = [p for p in self.project["characters"] + self.project["groups"] if p["name"].strip()]
        if not people:
            return hint_label("名前の入ったキャラを作ると、ここで話せます。")
        if self._talk_target not in [p["id"] for p in people]:
            self._talk_target, self.talk = people[0]["id"], []
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self.target = QComboBox()
        self.target.setAccessibleName("話す相手")
        for p in people:
            self.target.addItem(p["name"], p["id"])
        self.target.setCurrentIndex(self.target.findData(self._talk_target))
        self.target.currentIndexChanged.connect(lambda _i: self.restart_talk())
        lay.addLayout(_row(self.target, _button("最初から", self.restart_talk)))
        self.log = QTextBrowser()
        self.log.setAccessibleName("試し会話")
        self.log.setStyleSheet("background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; padding: 8px;")
        lay.addWidget(self.log, 1)
        self.input = QLineEdit()
        self.input.setPlaceholderText("話しかけてみましょう")
        self.input.setMaxLength(2000)
        self.input.returnPressed.connect(self.send)
        self.send_btn = _button("送信", self.send, "primary")
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        self._draw_talk()
        return page

    def restart_talk(self) -> None:
        self._talk_target, self.talk = self.target.currentData(), []
        self._draw_talk()

    def _draw_talk(self) -> None:
        if self.log is None:  # another page is open
            return
        self.send_btn.setEnabled(not self.talker.busy)
        self.log.clear()
        if not self.talk:
            self.log.setPlainText("ここでの会話は、履歴にも記憶にも残りません。")
        for turn in self.talk:
            self.log.append("")
            self.log.setTextColor(QColor("#64748B"))
            self.log.append(turn.get("speaker") or "あなた")
            self.log.setTextColor(QColor("#1E293B"))
            self.log.insertPlainText(f"\n{turn['text']}")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def send(self) -> None:
        text = self.input.text().strip()
        if not text or self.talker.busy:
            return
        talk = self.talk  # replaced when the talk is restarted
        talk.append({"role": "user", "text": text})
        self.input.clear()
        no_image = lambda people: [{**p, "avatar_image": ""} for p in people]
        body = {
            "data": copy.deepcopy(
                {
                    **self.project,
                    "characters": no_image(self.project["characters"]),
                    "groups": no_image(self.project["groups"]),
                }
            ),
            "target": self._talk_target,
            "history": talk[-200:],
        }

        def call() -> list[dict[str, str]]:
            lines = self.rest.call("POST", "/api/studio/preview", body, timeout=_PREVIEW_TIMEOUT)["lines"]
            if not lines:
                raise RuntimeError("返事が空でした。もう一度送ってみてください。")
            return lines

        def done(lines: list[dict[str, str]]) -> None:
            talk.extend({"role": "assistant", **line} for line in lines)
            self._draw_talk()

        def failed(_error: Exception) -> None:
            talk.pop()
            if self.log is not None and self.talk is talk and not self.input.text():
                self.input.setText(text)
            self._draw_talk()

        self.talker.run("考え中...", call, done, failed)
        self._draw_talk()

    # -- export and install ----------------------------------------------------
    def _finish_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self.finish_info: Optional[dict[str, Any]] = None

        def show(info: dict[str, Any]) -> None:
            self.finish_info = info
            if info["problems"]:
                box = QGroupBox("ここを直すと仕上げられます")
                QVBoxLayout(box).addWidget(hint_label("\n".join(f"・{p}" for p in info["problems"])))
                lay.addWidget(box)
                lay.addStretch()
                return
            use = QGroupBox("自分のトークで使う")
            use_lay = QVBoxLayout(use)
            if info["overwrites"]:
                use_lay.addWidget(
                    hint_label(
                        f"同じ名前がすでにいるので、設定が上書きされます：{'、'.join(info['overwrites'])}\n"
                        "グループのメンバーは下書きのとおりになります。会話の履歴と、自分で足した知識は消えません。"
                    )
                )
            use_lay.addLayout(_row(_button("トークに追加する", self.install, "primary")))
            lay.addWidget(use)

            share = QGroupBox("ZIPで書き出す")
            share_lay = QVBoxLayout(share)
            share_lay.addWidget(hint_label("人物設定などに書いた文章はそのまま入ります。"))
            self.with_memories = QCheckBox(f"会話から保存した記憶も入れる（{info['memories']}件）")
            self.with_memories.setVisible(bool(info["memories"]))
            self.with_user_name = QCheckBox(f"自分の呼び名も入れる（{info['user_name']}）")
            self.with_user_name.setVisible(bool(info["user_name"]))
            if info["memories"] or info["user_name"]:
                share_lay.addWidget(hint_label("ほかの人に渡すなら、下のチェックは外したままがおすすめです。"))
            share_lay.addWidget(self.with_memories)
            share_lay.addWidget(self.with_user_name)
            share_lay.addLayout(_row(_button("ZIPを保存...", self._choose_export_target, "primary")))
            lay.addWidget(share)
            lay.addStretch()

        def check() -> None:
            self.runner.run(
                "確認中...", lambda: self.rest.call("GET", f"/api/studio/projects/{self.project_id}/check"), show
            )

        self.save(check)
        return page

    def _choose_export_target(self) -> None:
        name = f"{self.project['world']['name'].strip()}-{datetime.now():%Y%m%d}.zip"
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "_")
        path, _ = QFileDialog.getSaveFileName(self, "ZIPを保存", name, _ZIP_FILTER)
        if path:
            self.export(Path(path))

    def export(self, path: Path) -> None:
        params = {
            "memories": self.with_memories.isChecked(),
            "user_name": self.with_user_name.isChecked(),
        }
        self.runner.run(
            "作成中...",
            lambda: self.rest.download(
                "GET", f"/api/studio/projects/{self.project_id}/export", path, params=params
            ),
            lambda _res: self.status.setText(f"保存しました: {path}"),
        )

    def install(self) -> None:
        self.runner.run(
            "追加中...",
            lambda: self.rest.call("POST", f"/api/studio/projects/{self.project_id}/install", timeout=300.0),
            lambda done: self.status.setText(f"追加しました：{'、'.join(done['characters'] + done['groups'])}"),
        )


# ----------------------------------------------------------------------
# Start screen
# ----------------------------------------------------------------------
class StudioHome(QDialog):
    def __init__(self, window: "OrcaMainWindow") -> None:
        super().__init__(window)
        self.rest = window.rest
        self._schema: Optional[dict[str, Any]] = None
        self.editor: Optional[StudioEditor] = None
        self.setWindowTitle("キャラ工房")
        self.setMinimumWidth(520)
        self.setStyleSheet(DIALOG_COMMON_QSS)
        root = QVBoxLayout(self)
        root.setSpacing(12)

        drafts = QGroupBox("下書き")
        lay = QVBoxLayout(drafts)
        self.drafts = QListWidget()
        self.drafts.setAccessibleName("下書き")
        self.drafts.setFixedHeight(130)
        self.drafts.itemActivated.connect(lambda _i: self.edit_selected())
        lay.addWidget(self.drafts)
        lay.addLayout(
            _row(
                _button("＋ 新しく作る", lambda: self.create([]), "primary"),
                _button("開く", self.edit_selected),
                _button("削除", self.delete_selected, "danger"),
            )
        )
        root.addWidget(drafts)

        installed = QGroupBox("いまいるキャラから作る")
        lay = QVBoxLayout(installed)
        lay.addWidget(hint_label("コピーして編集します。グループを選ぶとメンバーも一緒に入ります。"))
        self.installed = QListWidget()
        self.installed.setAccessibleName("いまいるキャラ")
        self.installed.setFixedHeight(130)
        for c in window.state.get("characters") or []:
            item = QListWidgetItem(c["name"])
            item.setData(Qt.ItemDataRole.UserRole, int(c["id"]))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.installed.addItem(item)
        lay.addWidget(self.installed)
        lay.addLayout(_row(_button("選んだキャラで下書きを作る", self.create_from_installed)))
        root.addWidget(installed)

        pack = QGroupBox("ZIPを読み込む")
        lay = QVBoxLayout(pack)
        lay.addWidget(hint_label("工房で書き出したワールドのZIPを読み込めます。"))
        lay.addLayout(_row(_button("ZIPを選ぶ...", self._choose_pack)))
        root.addWidget(pack)

        self.status = hint_label("")
        root.addWidget(self.status)
        self.runner = BusyRunner(self, self.status)
        self.refresh()

    def refresh(self) -> None:
        def call() -> list[dict[str, Any]]:
            self._schema = self._schema or self.rest.call("GET", "/api/studio/schema")
            return self.rest.call("GET", "/api/studio/projects")["projects"]

        def show(projects: list[dict[str, Any]]) -> None:
            self.drafts.clear()
            for p in projects:
                when = p["updated_at"].replace("T", " ")[:16]
                item = QListWidgetItem(f"{p['name'] or '名前のないワールド'}　（キャラ{p['characters']}人・{when}）")
                item.setData(Qt.ItemDataRole.UserRole, p["id"])
                self.drafts.addItem(item)
            self.drafts.setCurrentRow(0)

        self.runner.run("読み込み中...", call, show)

    # -- drafts ----------------------------------------------------------
    def open_editor(self, loaded: dict[str, Any]) -> None:
        assert self._schema is not None
        self.editor = StudioEditor(self, self.rest, self._schema, loaded)
        self.editor.finished.connect(lambda _r: self.refresh())
        self.editor.open()

    def edit_selected(self) -> None:
        item = self.drafts.currentItem()
        if item is not None:
            pid = item.data(Qt.ItemDataRole.UserRole)
            self.runner.run(
                "開いています...", lambda: self.rest.call("GET", f"/api/studio/projects/{pid}"), self.open_editor
            )

    def create(self, character_ids: list[int]) -> None:
        body = {"character_ids": character_ids}
        self.runner.run("作成中...", lambda: self.rest.call("POST", "/api/studio/projects", body), self.open_editor)

    def create_from_installed(self) -> None:
        items = [self.installed.item(i) for i in range(self.installed.count())]
        picked = [i.data(Qt.ItemDataRole.UserRole) for i in items if i.checkState() == Qt.CheckState.Checked]
        if picked:
            self.create(picked)
        else:
            self.status.setText("キャラかグループを選んでください。")

    def delete_selected(self) -> None:
        item = self.drafts.currentItem()
        if item is None:
            return
        question = f"下書き「{item.text()}」を削除しますか？\nトークに追加したキャラは消えません。"
        if QMessageBox.question(self, "下書きの削除", question) != QMessageBox.StandardButton.Yes:
            return
        pid = item.data(Qt.ItemDataRole.UserRole)
        self.runner.run(
            "削除中...", lambda: self.rest.call("DELETE", f"/api/studio/projects/{pid}"), lambda _r: self.refresh()
        )

    # -- packs ---------------------------------------------------------------
    def _choose_pack(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "ZIPを選択", "", _ZIP_FILTER)
        if path:
            self.inspect_pack(Path(path))

    def inspect_pack(self, path: Path) -> None:
        def ask(info: dict[str, Any]) -> None:
            everyone = info["characters"] + info["groups"]
            text = f"{'、'.join(info['worlds'])}\n\n{'、'.join(c['name'] for c in everyone) or 'キャラなし'}"
            old = [c["name"] for c in everyone if c["exists"]]
            if old:
                text += (
                    f"\n\n同じ名前がすでにいるので、追加すると設定が上書きされます：{'、'.join(old)}"
                    "\n（会話の履歴は消えません）"
                )
            choice = self.ask_import(text)
            if choice == "install":
                self.runner.run("追加中...", lambda: self.rest.upload("/api/studio/import/install", path), added)
            elif choice == "draft":
                self.runner.run(
                    "読み込み中...", lambda: self.rest.upload("/api/studio/import/draft", path), self.open_editor
                )

        def added(done: dict[str, Any]) -> None:
            self.status.setText(f"追加しました：{'、'.join(done['characters'] + done['groups'])}")

        self.runner.run("中身を確認中...", lambda: self.rest.upload("/api/studio/import/inspect", path), ask)

    def ask_import(self, text: str) -> str:
        box = QMessageBox(QMessageBox.Icon.Question, "ワールドの読み込み", text, parent=self)
        install = box.addButton("トークに追加する", QMessageBox.ButtonRole.AcceptRole)
        draft = box.addButton("下書きとして開く", QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return {install: "install", draft: "draft"}.get(box.clickedButton(), "")

    def reject(self) -> None:
        if not self.runner.busy:
            super().reject()


def open_dialog(window: "OrcaMainWindow") -> None:
    StudioHome(window).exec()
