"""Native PySide6 5-tab Settings, Schedule, Character/RP, Hybrid RAG, LLM, and Debug Dialog."""

from __future__ import annotations

import base64
from typing import Any, Optional

from PySide6.QtCore import QBuffer, QIODevice, Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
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
    QVBoxLayout,
    QWidget,
)

from pc_app.api_client import OrcaRestClient
from pc_app.icons import make_icon
from pc_app.theme import DIALOG_COMMON_QSS, ACCENT_BORDER, ACCENT_DARK, TEXT_MAIN, set_button_role
from pc_app.widgets import AvatarWidget


class SettingsDialog(QDialog):
    """Unified 5-tab Settings and Debug control panel for OrcaTalk PC."""

    state_changed = Signal()
    proactive_requested = Signal(str)

    def __init__(
        self,
        rest: OrcaRestClient,
        state: dict[str, Any],
        initial_tab: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.rest = rest
        self.state = state
        self._editing_lore_id: Optional[int] = None
        self._pending_avatar_image: str = ""
        self._avatar_color: str = "#2391A6"
        self._slot_rows: dict[str, list[dict[str, Any]]] = {}

        self.setWindowTitle("OrcaTalk 設定・RAG・デバッグパネル")
        self.resize(900, 700)
        self.setStyleSheet(DIALOG_COMMON_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(10)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        self._tab_schedule = QWidget()
        self._tab_character = QWidget()
        self._tab_rag = QWidget()
        self._tab_llm = QWidget()
        self._tab_debug = QWidget()

        self.tabs.addTab(self._wrap_scroll(self._tab_schedule), make_icon("refresh", ACCENT_DARK, 14), "スケジュール")
        self.tabs.addTab(self._wrap_scroll(self._tab_character), make_icon("users", ACCENT_DARK, 14), "キャラ・RP")
        self.tabs.addTab(self._wrap_scroll(self._tab_rag), make_icon("bookmark", ACCENT_DARK, 14), "背景知識RAG")
        self.tabs.addTab(self._wrap_scroll(self._tab_llm), make_icon("settings", ACCENT_DARK, 14), "LLM設定")
        self.tabs.addTab(self._wrap_scroll(self._tab_debug), make_icon("bolt", ACCENT_DARK, 14), "デバッグ")

        self._build_schedule_tab()
        self._build_character_tab()
        self._build_rag_tab()
        self._build_llm_tab()
        self._build_debug_tab()

        self.refresh_from_state()
        self.tabs.setCurrentIndex(initial_tab)

    @staticmethod
    def _wrap_scroll(inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def refresh_from_state(self) -> None:
        self._populate_schedule_tab()
        self._populate_character_tab()
        self._populate_rag_tab()
        self._populate_llm_tab()
        self._populate_debug_tab()

    # ------------------------------------------------------------------
    # 1. Schedule & Proactive Tab
    # ------------------------------------------------------------------
    def _build_schedule_tab(self) -> None:
        lay = QVBoxLayout(self._tab_schedule)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        sched_group = QGroupBox("曜日×時間帯別 活動スケジュール（論理1日 05:00〜29:00）")
        sched_lay = QVBoxLayout(sched_group)
        sched_lay.setSpacing(8)
        self._sched_containers: dict[str, QVBoxLayout] = {}

        for key, title in (
            ("weekday", "月〜金（平日）"),
            ("saturday", "土曜日"),
            ("sunday", "日曜日（24:00〜29:00 = 日曜深夜・月曜未明）"),
        ):
            head = QHBoxLayout()
            lbl = QLabel(title)
            lbl.setStyleSheet("font-weight: 800; font-size: 13px; color: #1E293B;")
            add_btn = QPushButton("＋ 時間帯追加")
            set_button_role(add_btn, "secondary")
            add_btn.clicked.connect(lambda _=False, k=key: self._add_schedule_slot(k))
            head.addWidget(lbl)
            head.addStretch(1)
            head.addWidget(add_btn)
            sched_lay.addLayout(head)

            box_lay = QVBoxLayout()
            box_lay.setSpacing(5)
            self._sched_containers[key] = box_lay
            sched_lay.addLayout(box_lay)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("デフォルトに戻す")
        set_button_role(reset_btn, "secondary")
        reset_btn.clicked.connect(self._reset_schedules)
        save_btn = QPushButton("スケジュール保存")
        set_button_role(save_btn, "primary")
        save_btn.clicked.connect(self._save_schedules)
        btn_row.addStretch(1)
        btn_row.addWidget(reset_btn)
        btn_row.addWidget(save_btn)
        sched_lay.addLayout(btn_row)
        lay.addWidget(sched_group)

        pro_group = QGroupBox("自発メッセージ（能動チャット）＆ラリー設定")
        form = QFormLayout(pro_group)
        form.setSpacing(9)
        self._pro_enabled = QCheckBox("自発メッセージを有効にする")
        self._rally_min = QSpinBox()
        self._rally_min.setRange(1, 60)
        self._pro_interval = QSpinBox()
        self._pro_interval.setRange(10, 3600)
        self._pro_interval.setSuffix(" 秒")
        self._pro_cooldown = QSpinBox()
        self._pro_cooldown.setRange(5, 720)
        self._prob_high = QDoubleSpinBox()
        self._prob_high.setDecimals(3)
        self._prob_high.setRange(0.0, 1.0)
        self._prob_high.setSingleStep(0.01)
        self._prob_med = QDoubleSpinBox()
        self._prob_med.setDecimals(3)
        self._prob_med.setRange(0.0, 1.0)
        self._prob_med.setSingleStep(0.005)
        self._prob_low = QDoubleSpinBox()
        self._prob_low.setDecimals(3)
        self._prob_low.setRange(0.0, 1.0)
        self._prob_low.setSingleStep(0.005)
        self._prob_follow = QDoubleSpinBox()
        self._prob_follow.setDecimals(3)
        self._prob_follow.setRange(0.0, 1.0)
        self._prob_follow.setSingleStep(0.01)

        form.addRow(self._pro_enabled)
        form.addRow("ラリー判定ウィンドウ（分）:", self._rally_min)
        form.addRow("自発チェック間隔（秒）:", self._pro_interval)
        form.addRow("クールダウン（分）:", self._pro_cooldown)
        form.addRow("High 当選確率:", self._prob_high)
        form.addRow("Medium 当選確率:", self._prob_med)
        form.addRow("Low 当選確率:", self._prob_low)
        form.addRow("長期未返信時の催促・心配確率（6h〜）:", self._prob_follow)

        save_pro = QPushButton("能動・ラリー設定を保存")
        set_button_role(save_pro, "primary")
        save_pro.clicked.connect(self._save_proactive_settings)
        form.addRow(save_pro)
        lay.addWidget(pro_group)
        lay.addStretch(1)

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _populate_schedule_tab(self) -> None:
        schedules = self.state.get("schedules") or {}
        self._slot_rows = {}
        for key in ("weekday", "saturday", "sunday"):
            container = self._sched_containers[key]
            self._clear_layout(container)
            self._slot_rows[key] = []
            for slot in schedules.get(key, []):
                self._append_slot_widget(key, slot)

        s = self.state.get("settings") or {}
        self._pro_enabled.setChecked(bool(s.get("proactive_enabled", True)))
        self._rally_min.setValue(int(s.get("rally_window_minutes", 10)))
        interval_sec = s.get("proactive_check_interval_seconds")
        if interval_sec is None:
            interval_sec = int(float(s.get("proactive_check_interval_minutes", 0.5)) * 60)
        self._pro_interval.setValue(max(10, min(3600, int(interval_sec))))
        self._pro_cooldown.setValue(int(s.get("proactive_cooldown_minutes", 90)))
        self._prob_high.setValue(float(s.get("proactive_prob_high", 0.04)))
        self._prob_med.setValue(float(s.get("proactive_prob_medium", 0.015)))
        self._prob_low.setValue(float(s.get("proactive_prob_low", 0.005)))
        self._prob_follow.setValue(float(s.get("proactive_followup_prob", 0.18)))

    def _append_slot_widget(self, key: str, slot: dict[str, Any]) -> None:
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        start_ed = QLineEdit(str(slot.get("start", "09:00")))
        start_ed.setFixedWidth(64)
        end_ed = QLineEdit(str(slot.get("end", "12:00")))
        end_ed.setFixedWidth(64)
        level_cb = QComboBox()
        level_cb.addItems(["High", "Medium", "Low"])
        level_cb.setCurrentText(str(slot.get("level", "Medium")))
        level_cb.setFixedWidth(92)
        label_ed = QLineEdit(str(slot.get("label", "")))
        label_ed.setFixedWidth(115)
        ctx_ed = QLineEdit(str(slot.get("context", "")))
        del_btn = QPushButton("✕")
        del_btn.setFixedWidth(32)

        entry = {
            "widget": row_widget,
            "start": start_ed,
            "end": end_ed,
            "level": level_cb,
            "label": label_ed,
            "context": ctx_ed,
        }
        del_btn.clicked.connect(lambda: self._remove_slot_widget(key, entry))

        row.addWidget(start_ed)
        row.addWidget(QLabel("〜"))
        row.addWidget(end_ed)
        row.addWidget(level_cb)
        row.addWidget(label_ed)
        row.addWidget(ctx_ed, stretch=1)
        row.addWidget(del_btn)

        self._slot_rows[key].append(entry)
        self._sched_containers[key].addWidget(row_widget)

    def _add_schedule_slot(self, key: str) -> None:
        self._append_slot_widget(
            key,
            {"start": "12:00", "end": "13:00", "level": "Medium", "label": "新規", "context": ""},
        )

    def _remove_slot_widget(self, key: str, entry: dict[str, Any]) -> None:
        if entry in self._slot_rows.get(key, []):
            self._slot_rows[key].remove(entry)
            entry["widget"].deleteLater()

    def _save_schedules(self) -> None:
        payload: dict[str, list[dict[str, str]]] = {}
        for key, rows in self._slot_rows.items():
            payload[key] = [
                {
                    "start": r["start"].text().strip(),
                    "end": r["end"].text().strip(),
                    "level": r["level"].currentText(),
                    "label": r["label"].text().strip(),
                    "context": r["context"].text().strip(),
                }
                for r in rows
            ]
        res = self.rest.update_schedules(payload)
        self.state["schedules"] = res["schedules"]
        self.state["status"] = res["status"]
        self.state_changed.emit()
        QMessageBox.information(self, "保存完了", "スケジュールを保存しました。")

    def _reset_schedules(self) -> None:
        res = self.rest.reset_schedules()
        self.state["schedules"] = res["schedules"]
        self.state["status"] = res["status"]
        self._populate_schedule_tab()
        self.state_changed.emit()
        QMessageBox.information(self, "初期化", "デフォルトスケジュールに戻しました。")

    def _save_proactive_settings(self) -> None:
        interval_sec = self._pro_interval.value()
        res = self.rest.update_settings(
            {
                "proactive_enabled": self._pro_enabled.isChecked(),
                "rally_window_minutes": self._rally_min.value(),
                "proactive_check_interval_seconds": interval_sec,
                "proactive_check_interval_minutes": round(interval_sec / 60.0, 2),
                "proactive_cooldown_minutes": self._pro_cooldown.value(),
                "proactive_prob_high": round(self._prob_high.value(), 3),
                "proactive_prob_medium": round(self._prob_med.value(), 3),
                "proactive_prob_low": round(self._prob_low.value(), 3),
                "proactive_followup_prob": round(self._prob_follow.value(), 3),
            }
        )
        self.state["settings"] = res["settings"]
        self.state["status"] = res["status"]
        self.state_changed.emit()
        QMessageBox.information(self, "保存完了", "能動・ラリー設定を保存しました。")

    # ------------------------------------------------------------------
    # 2. Character & Roleplay Tab
    # ------------------------------------------------------------------
    def _build_character_tab(self) -> None:
        lay = QVBoxLayout(self._tab_character)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)
        group = QGroupBox("キャラクター・ロールプレイ設定")
        form = QFormLayout(group)
        form.setSpacing(9)

        self._char_name = QLineEdit()
        self._char_subtitle = QLineEdit()
        self._char_user_name = QLineEdit()
        self._char_rel = QLineEdit()
        self._char_mood = QLineEdit()
        self._char_scenario = QLineEdit()
        self._char_memory = QComboBox()
        self._char_memory.addItem("自動（人格の説明から判定）", "auto")
        self._char_memory.addItem("ふつう（古いことほど、ぼやける）", "normal")
        self._char_memory.addItem("完全記憶（要約せず、言葉も日時も正確）", "perfect")
        self._char_avatar_text = QLineEdit()
        self._char_avatar_text.setMaxLength(2)
        self._char_avatar_text.setFixedWidth(68)
        self._char_avatar_text.textChanged.connect(lambda _: self._refresh_avatar_preview())

        av_row = QHBoxLayout()
        av_row.setSpacing(8)
        self._char_avatar_preview = AvatarWidget(size=48, ring_color=ACCENT_BORDER)
        self._char_color_btn = QPushButton("背景色選択")
        set_button_role(self._char_color_btn, "secondary")
        self._char_color_btn.clicked.connect(self._pick_avatar_color)
        self._char_img_btn = QPushButton("画像を選択")
        set_button_role(self._char_img_btn, "secondary")
        self._char_img_btn.clicked.connect(self._pick_avatar_image)
        self._char_img_clear = QPushButton("画像解除")
        set_button_role(self._char_img_clear, "secondary")
        self._char_img_clear.clicked.connect(self._clear_avatar_image)
        av_row.addWidget(self._char_avatar_preview)
        av_row.addWidget(self._char_avatar_text)
        av_row.addWidget(self._char_color_btn)
        av_row.addWidget(self._char_img_btn)
        av_row.addWidget(self._char_img_clear)
        av_row.addStretch(1)

        self._char_persona = QPlainTextEdit()
        self._char_persona.setFixedHeight(95)
        self._char_speech_style = QPlainTextEdit()
        self._char_speech_style.setFixedHeight(85)
        self._char_speech_style.setPlaceholderText("一人称・二人称・語尾（敬語/タメ口）・口癖など")
        self._char_ng_rules = QPlainTextEdit()
        self._char_ng_rules.setFixedHeight(85)
        self._char_ng_rules.setPlaceholderText("キャラ崩壊防止ルール・絶対に反転させない事実/設定")
        self._char_author_note = QPlainTextEdit()
        self._char_author_note.setFixedHeight(65)
        self._char_author_note.setPlaceholderText("返信生成直前に差し込む短いリマインダー")
        self._char_seeds = QPlainTextEdit()
        self._char_seeds.setFixedHeight(80)
        self._char_examples = QPlainTextEdit()
        self._char_examples.setFixedHeight(110)
        self._char_examples.setPlaceholderText("形式: ユーザー発言 => キャラ返信（改行は \\n で入力、空行で区切る）")

        form.addRow("キャラクター名:", self._char_name)
        form.addRow("ひとこと:", self._char_subtitle)
        form.addRow("ユーザーへの呼び名:", self._char_user_name)
        form.addRow("関係性ステージ:", self._char_rel)
        form.addRow("現在の気分:", self._char_mood)
        form.addRow("現在のシチュエーション:", self._char_scenario)
        form.addRow("記憶力（過去の会話）:", self._char_memory)
        form.addRow("アイコン設定:", av_row)
        form.addRow("人格・背景プロンプト:", self._char_persona)
        form.addRow("口調・話し方ルール:", self._char_speech_style)
        form.addRow("厳守事項・NGルール:", self._char_ng_rules)
        form.addRow("直前リマインダー:", self._char_author_note)
        form.addRow("話題シード（1行1件）:", self._char_seeds)
        form.addRow("会話サンプル（Few-shot）:", self._char_examples)

        btn_row = QHBoxLayout()
        new_btn = QPushButton("＋ 新規キャラ作成")
        set_button_role(new_btn, "secondary")
        new_btn.clicked.connect(self._create_character)
        del_btn = QPushButton("このキャラを削除")
        set_button_role(del_btn, "danger")
        del_btn.clicked.connect(self._delete_character)
        save_btn = QPushButton("キャラクター設定を保存")
        set_button_role(save_btn, "primary")
        save_btn.clicked.connect(self._save_character)
        btn_row.addWidget(new_btn)
        btn_row.addWidget(del_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(save_btn)
        form.addRow(btn_row)

        lay.addWidget(group)
        lay.addStretch(1)

    def _refresh_avatar_preview(self) -> None:
        if not hasattr(self, "_char_avatar_preview"):
            return
        self._char_avatar_preview.set_character(
            {
                "name": self._char_name.text().strip() or "?",
                "avatar_text": self._char_avatar_text.text().strip(),
                "avatar_color": self._avatar_color,
                "avatar_image": self._pending_avatar_image,
            }
        )

    def _populate_character_tab(self) -> None:
        c = self.state.get("active_character") or {}
        self._char_name.setText(c.get("name", ""))
        self._char_subtitle.setText(c.get("subtitle", ""))
        self._char_user_name.setText(c.get("user_name", "あなた"))
        self._char_rel.setText(c.get("relationship_stage", ""))
        self._char_mood.setText(c.get("current_mood", ""))
        self._char_scenario.setText(c.get("current_scenario", ""))
        self._char_memory.setCurrentIndex(
            max(0, self._char_memory.findData(c.get("memory_mode", "auto")))
        )
        self._char_memory.setEnabled(not c.get("is_group"))  # groups use each member's own
        self._char_avatar_text.setText(c.get("avatar_text", ""))
        self._avatar_color = c.get("avatar_color", "#2391A6")
        self._pending_avatar_image = c.get("avatar_image", "")
        self._refresh_avatar_preview()
        self._char_persona.setPlainText(c.get("persona", ""))
        self._char_speech_style.setPlainText(c.get("speech_style", ""))
        self._char_ng_rules.setPlainText(c.get("ng_rules", ""))
        self._char_author_note.setPlainText(c.get("author_note", ""))
        self._char_seeds.setPlainText("\n".join(c.get("topic_seeds") or []))

        ex_lines = []
        for ex in c.get("example_dialogues") or []:
            u = ex.get("user", "").replace("\n", "\\n")
            a = ex.get("assistant", "").replace("\n", "\\n")
            if u and a:
                ex_lines.append(f"{u} => {a}")
        self._char_examples.setPlainText("\n".join(ex_lines))

    def _pick_avatar_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._avatar_color), self, "アイコン背景色")
        if col.isValid():
            self._avatar_color = col.name()
            self._refresh_avatar_preview()

    def _pick_avatar_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "アイコン画像を選択", "", "Images (*.png *.jpg *.jpeg *.webp)"
        )
        if not path:
            return
        pix = QPixmap(path)
        if pix.isNull():
            return
        scaled = pix.scaled(160, 160, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        scaled.save(buf, "JPEG", 82)
        b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
        self._pending_avatar_image = f"data:image/jpeg;base64,{b64}"
        self._refresh_avatar_preview()
        QMessageBox.information(self, "読み込み完了", "画像を読み込みました（保存ボタンで反映）。")

    def _clear_avatar_image(self) -> None:
        self._pending_avatar_image = ""
        self._refresh_avatar_preview()

    def _save_character(self) -> None:
        c = self.state.get("active_character") or {}
        examples = []
        for line in self._char_examples.toPlainText().splitlines():
            if "=>" not in line:
                continue
            u, a = line.split("=>", 1)
            u_clean = u.strip().replace("\\n", "\n")
            a_clean = a.strip().replace("\\n", "\n")
            if u_clean and a_clean:
                examples.append({"user": u_clean, "assistant": a_clean})

        if not self._char_persona.toPlainText().strip():
            QMessageBox.warning(self, "入力エラー", "人格・背景プロンプトは空にできません。")
            return

        payload = {
            "name": self._char_name.text().strip() or c.get("name", ""),
            "subtitle": self._char_subtitle.text().strip(),
            "user_name": self._char_user_name.text().strip() or "あなた",
            "relationship_stage": self._char_rel.text().strip(),
            "current_mood": self._char_mood.text().strip(),
            "current_scenario": self._char_scenario.text().strip(),
            "memory_mode": self._char_memory.currentData(),
            "avatar_text": self._char_avatar_text.text().strip(),
            "avatar_color": self._avatar_color,
            "avatar_image": self._pending_avatar_image,
            "persona": self._char_persona.toPlainText().strip(),
            "speech_style": self._char_speech_style.toPlainText().strip(),
            "ng_rules": self._char_ng_rules.toPlainText().strip(),
            "author_note": self._char_author_note.toPlainText().strip(),
            "topic_seeds": [s.strip() for s in self._char_seeds.toPlainText().splitlines() if s.strip()],
            "example_dialogues": examples,
        }
        res = self.rest.update_character(int(c["id"]), payload)
        self.state["active_character"] = res["character"]
        self.state["characters"] = self.rest.list_characters()["characters"]
        self.state_changed.emit()
        QMessageBox.information(self, "保存完了", "キャラクター設定を保存しました。")

    def _create_character(self) -> None:
        name, ok = QInputDialog.getText(self, "新規キャラクター", "キャラクター名を入力:")
        if not ok or not name.strip():
            return
        res = self.rest.create_character(
            {
                "name": name.strip(),
                "subtitle": "よろしくね！",
                "user_name": "あなた",
                "persona": f"{name.strip()}として親しみやすいチャット口調で自然に会話する。",
                "activate": True,
            }
        )
        boot = self.rest.bootstrap()
        self.state.update(boot)
        self.refresh_from_state()
        self.state_changed.emit()
        QMessageBox.information(self, "作成完了", f"「{res['character']['name']}」を作成しました。")

    def _delete_character(self) -> None:
        c = self.state.get("active_character") or {}
        if len(self.state.get("characters") or []) <= 1:
            QMessageBox.warning(self, "削除不可", "最後のキャラクターは削除できません。")
            return
        if QMessageBox.question(self, "確認", f"「{c.get('name')}」を削除しますか？") != QMessageBox.StandardButton.Yes:
            return
        self.rest.delete_character(int(c["id"]))
        boot = self.rest.bootstrap()
        self.state.update(boot)
        self.refresh_from_state()
        self.state_changed.emit()

    # ------------------------------------------------------------------
    # 3. Hybrid RAG Lorebook Tab
    # ------------------------------------------------------------------
    def _build_rag_tab(self) -> None:
        lay = QVBoxLayout(self._tab_rag)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        cfg = QGroupBox("RAG（背景知識・記憶検索）設定")
        cfg_form = QFormLayout(cfg)
        cfg_form.setSpacing(9)
        self._rag_enabled = QCheckBox("RAGを有効にする")
        self._rag_topk = QSpinBox()
        self._rag_topk.setRange(1, 10)
        self._rag_minscore = QDoubleSpinBox()
        self._rag_minscore.setRange(0.0, 1.0)
        self._rag_minscore.setSingleStep(0.01)
        self._rag_emb = QCheckBox("llama-server Embeddings併用（--embedding起動時）")
        self._memory_recall = QCheckBox("長期記憶: 履歴の外の古い会話も思い出す")
        self._memory_summary = QCheckBox("会話が止まっている間に、古い会話をAIで要約する（完全記憶のキャラには、要約せず索引だけ付ける）")
        self._memory_recall.toggled.connect(self._memory_summary.setEnabled)
        self._share_group_mem = QCheckBox("グループチャットの内容を個人チャットにも引き継ぐ")
        self._attachments_enabled = QCheckBox("キャラからの添付ファイル送信（.md / .txt）を有効にする")
        self._cross_char_enabled = QCheckBox("キャラ同士の相談・会話・データ共有を有効にする")
        save_rag_cfg = QPushButton("RAG設定を保存")
        set_button_role(save_rag_cfg, "primary")
        save_rag_cfg.clicked.connect(self._save_rag_settings)
        cfg_form.addRow(self._rag_enabled)
        cfg_form.addRow("検索 Top-K:", self._rag_topk)
        cfg_form.addRow("最小スコア閾値:", self._rag_minscore)
        cfg_form.addRow(self._rag_emb)
        cfg_form.addRow(self._memory_recall)
        cfg_form.addRow(self._memory_summary)
        cfg_form.addRow(self._share_group_mem)
        cfg_form.addRow(self._attachments_enabled)
        cfg_form.addRow(self._cross_char_enabled)
        cfg_form.addRow(save_rag_cfg)
        lay.addWidget(cfg)

        test_box = QGroupBox("RAG検索テスト")
        test_lay = QVBoxLayout(test_box)
        q_row = QHBoxLayout()
        self._rag_test_q = QLineEdit()
        self._rag_test_q.setPlaceholderText("例: 駅前カフェのチーズケーキ")
        test_btn = QPushButton("検索テスト")
        test_btn.clicked.connect(self._run_rag_search_test)
        q_row.addWidget(self._rag_test_q, stretch=1)
        q_row.addWidget(test_btn)
        self._rag_test_out = QPlainTextEdit()
        self._rag_test_out.setReadOnly(True)
        self._rag_test_out.setFixedHeight(90)
        test_lay.addLayout(q_row)
        test_lay.addWidget(self._rag_test_out)
        lay.addWidget(test_box)

        lore_box = QGroupBox("背景知識（Lore）管理")
        lore_lay = QVBoxLayout(lore_box)
        self._lore_list = QListWidget()
        self._lore_list.setFixedHeight(130)
        self._lore_list.currentRowChanged.connect(self._on_lore_selected)
        lore_lay.addWidget(self._lore_list)

        lore_form = QFormLayout()
        self._lore_title = QLineEdit()
        self._lore_cat = QLineEdit("背景設定")
        self._lore_kw = QLineEdit()
        self._lore_prio = QSpinBox()
        self._lore_prio.setRange(1, 10)
        self._lore_prio.setValue(5)
        self._lore_always = QCheckBox("常時プロンプトに含める")
        self._lore_active = QCheckBox("有効")
        self._lore_active.setChecked(True)
        self._lore_content = QPlainTextEdit()
        self._lore_content.setFixedHeight(85)

        lore_form.addRow("タイトル:", self._lore_title)
        lore_form.addRow("カテゴリ:", self._lore_cat)
        lore_form.addRow("キーワード(カンマ区切り):", self._lore_kw)
        lore_form.addRow("優先度 (1-10):", self._lore_prio)
        lore_form.addRow(self._lore_always)
        lore_form.addRow(self._lore_active)
        lore_form.addRow("内容:", self._lore_content)
        lore_lay.addLayout(lore_form)

        lore_btns = QHBoxLayout()
        new_lore_btn = QPushButton("新規フォームクリア")
        set_button_role(new_lore_btn, "secondary")
        new_lore_btn.clicked.connect(self._clear_lore_form)
        del_lore_btn = QPushButton("選択を削除")
        set_button_role(del_lore_btn, "danger")
        del_lore_btn.clicked.connect(self._delete_lore)
        save_lore_btn = QPushButton("背景知識を保存 / 追加")
        set_button_role(save_lore_btn, "primary")
        save_lore_btn.clicked.connect(self._save_lore)
        lore_btns.addWidget(new_lore_btn)
        lore_btns.addWidget(del_lore_btn)
        lore_btns.addStretch(1)
        lore_btns.addWidget(save_lore_btn)
        lore_lay.addLayout(lore_btns)

        lay.addWidget(lore_box)
        lay.addStretch(1)

    def _populate_rag_tab(self) -> None:
        s = self.state.get("settings") or {}
        self._rag_enabled.setChecked(bool(s.get("rag_enabled", True)))
        self._rag_topk.setValue(int(s.get("rag_top_k", 3)))
        self._rag_minscore.setValue(float(s.get("rag_min_score", 0.12)))
        self._rag_emb.setChecked(bool(s.get("rag_use_embeddings", False)))
        self._memory_recall.setChecked(bool(s.get("memory_recall_enabled", True)))
        self._memory_summary.setChecked(bool(s.get("memory_summary_enabled", True)))
        self._memory_summary.setEnabled(self._memory_recall.isChecked())
        self._share_group_mem.setChecked(bool(s.get("share_group_memory_to_solo", True)))
        self._attachments_enabled.setChecked(bool(s.get("attachments_enabled", True)))
        self._cross_char_enabled.setChecked(bool(s.get("cross_char_interaction_enabled", True)))

        self._lore_list.clear()
        for item in self.state.get("lore") or []:
            tag = "[常時]" if item.get("always_include") else f"[P{item.get('priority', 5)}]"
            li = QListWidgetItem(f"{tag} {item['title']} ({item.get('category', '')})")
            li.setData(Qt.ItemDataRole.UserRole, item["id"])
            self._lore_list.addItem(li)

    def _on_lore_selected(self, row: int) -> None:
        if row < 0:
            return
        item_widget = self._lore_list.item(row)
        lore_id = item_widget.data(Qt.ItemDataRole.UserRole)
        entry = next((x for x in (self.state.get("lore") or []) if x["id"] == lore_id), None)
        if not entry:
            return
        self._editing_lore_id = lore_id
        self._lore_title.setText(entry["title"])
        self._lore_cat.setText(entry.get("category", ""))
        self._lore_kw.setText(entry.get("keywords", ""))
        self._lore_prio.setValue(int(entry.get("priority", 5)))
        self._lore_always.setChecked(bool(entry.get("always_include")))
        self._lore_active.setChecked(bool(entry.get("enabled", True)))
        self._lore_content.setPlainText(entry["content"])

    def _clear_lore_form(self) -> None:
        self._editing_lore_id = None
        self._lore_list.clearSelection()
        self._lore_title.clear()
        self._lore_cat.setText("背景設定")
        self._lore_kw.clear()
        self._lore_prio.setValue(5)
        self._lore_always.setChecked(False)
        self._lore_active.setChecked(True)
        self._lore_content.clear()

    def _save_rag_settings(self) -> None:
        res = self.rest.update_settings(
            {
                "rag_enabled": self._rag_enabled.isChecked(),
                "rag_top_k": self._rag_topk.value(),
                "rag_min_score": round(self._rag_minscore.value(), 3),
                "rag_use_embeddings": self._rag_emb.isChecked(),
                "memory_recall_enabled": self._memory_recall.isChecked(),
                "memory_summary_enabled": self._memory_summary.isChecked(),
                "share_group_memory_to_solo": self._share_group_mem.isChecked(),
                "attachments_enabled": self._attachments_enabled.isChecked(),
                "cross_char_interaction_enabled": self._cross_char_enabled.isChecked(),
            }
        )
        self.state["settings"] = res["settings"]
        self.state_changed.emit()
        QMessageBox.information(self, "保存完了", "RAG設定を保存しました。")

    def _run_rag_search_test(self) -> None:
        cid = int((self.state.get("active_character") or {})["id"])
        q = self._rag_test_q.text().strip()
        res = self.rest.search_lore(cid, q)
        hits = res.get("hits") or []
        if not hits:
            self._rag_test_out.setPlainText("ヒットした背景知識はありません。")
            return
        lines = [f"[{h['score']}] {h['title']} ({h['reason']}): {h['content']}" for h in hits]
        self._rag_test_out.setPlainText("\n".join(lines))

    def _save_lore(self) -> None:
        cid = int((self.state.get("active_character") or {})["id"])
        title = self._lore_title.text().strip()
        content = self._lore_content.toPlainText().strip()
        if not title or not content:
            QMessageBox.warning(self, "入力エラー", "タイトルと内容を入力してください。")
            return
        payload = {
            "character_id": cid,
            "title": title,
            "category": self._lore_cat.text().strip() or "背景設定",
            "keywords": self._lore_kw.text().strip(),
            "content": content,
            "priority": self._lore_prio.value(),
            "always_include": self._lore_always.isChecked(),
            "enabled": self._lore_active.isChecked(),
        }
        if self._editing_lore_id is not None:
            self.rest.update_lore(self._editing_lore_id, payload)
        else:
            self.rest.create_lore(payload)
        self.state["lore"] = self.rest.list_lore(cid)["lore"]
        self._clear_lore_form()
        self._populate_rag_tab()
        self.state_changed.emit()

    def _delete_lore(self) -> None:
        if self._editing_lore_id is None:
            return
        cid = int((self.state.get("active_character") or {})["id"])
        self.rest.delete_lore(self._editing_lore_id)
        self.state["lore"] = self.rest.list_lore(cid)["lore"]
        self._clear_lore_form()
        self._populate_rag_tab()
        self.state_changed.emit()

    # ------------------------------------------------------------------
    # 4. LLM Settings Tab
    # ------------------------------------------------------------------
    def _build_llm_tab(self) -> None:
        lay = QVBoxLayout(self._tab_llm)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)
        group = QGroupBox("llama-server 接続＆サンプラー設定")
        form = QFormLayout(group)
        form.setSpacing(9)

        self._llm_url = QLineEdit()
        self._llm_key = QLineEdit()
        self._llm_model = QLineEdit()
        self._llm_temp = QDoubleSpinBox()
        self._llm_temp.setRange(0.0, 2.0)
        self._llm_temp.setSingleStep(0.05)
        self._llm_minp = QDoubleSpinBox()
        self._llm_minp.setRange(0.0, 1.0)
        self._llm_minp.setSingleStep(0.01)
        self._llm_rep = QDoubleSpinBox()
        self._llm_rep.setRange(1.0, 2.0)
        self._llm_rep.setSingleStep(0.05)
        self._llm_pres = QDoubleSpinBox()
        self._llm_pres.setRange(0.0, 2.0)
        self._llm_pres.setSingleStep(0.05)
        self._llm_topp = QDoubleSpinBox()
        self._llm_topp.setRange(0.0, 1.0)
        self._llm_topp.setSingleStep(0.05)
        self._llm_topk = QSpinBox()
        self._llm_topk.setRange(0, 200)
        self._llm_maxtok = QSpinBox()
        self._llm_maxtok.setRange(64, 4096)
        self._llm_hist = QSpinBox()
        self._llm_hist.setRange(6, 100)

        form.addRow("Base URL:", self._llm_url)
        form.addRow("API Key:", self._llm_key)
        form.addRow("モデル名 (空欄可):", self._llm_model)
        form.addRow("temperature (既定 0.85):", self._llm_temp)
        form.addRow("min_p (既定 0.05):", self._llm_minp)
        form.addRow("repeat_penalty (既定 1.05):", self._llm_rep)
        form.addRow("presence_penalty (既定 0.35):", self._llm_pres)
        form.addRow("top_p (既定 0.95):", self._llm_topp)
        form.addRow("top_k (既定 64):", self._llm_topk)
        form.addRow("max_tokens:", self._llm_maxtok)
        form.addRow("直近履歴送信数:", self._llm_hist)

        row = QHBoxLayout()
        test_btn = QPushButton("llama-server 接続テスト")
        test_btn.setIcon(make_icon("refresh", TEXT_MAIN, 14))
        set_button_role(test_btn, "secondary")
        test_btn.clicked.connect(self._test_llm)
        save_btn = QPushButton("LLM設定を保存")
        set_button_role(save_btn, "primary")
        save_btn.clicked.connect(self._save_llm)
        row.addWidget(test_btn)
        row.addStretch(1)
        row.addWidget(save_btn)
        form.addRow(row)

        self._llm_test_lbl = QLabel("")
        form.addRow(self._llm_test_lbl)

        lay.addWidget(group)
        lay.addStretch(1)

    def _populate_llm_tab(self) -> None:
        s = self.state.get("settings") or {}
        self._llm_url.setText(str(s.get("llm_base_url", "http://localhost:8080/v1")))
        self._llm_key.setText(str(s.get("llm_api_key", "sk-local")))
        self._llm_model.setText(str(s.get("llm_model", "")))
        self._llm_temp.setValue(float(s.get("temperature", 0.72)))
        self._llm_minp.setValue(float(s.get("min_p", 0.08)))
        self._llm_rep.setValue(float(s.get("repeat_penalty", 1.08)))
        self._llm_pres.setValue(float(s.get("presence_penalty", 0.2)))
        self._llm_topp.setValue(float(s.get("top_p", 0.90)))
        self._llm_topk.setValue(int(s.get("top_k", 40)))
        self._llm_maxtok.setValue(int(s.get("max_tokens", 256)))
        self._llm_hist.setValue(int(s.get("history_limit", 20)))

    def _save_llm(self) -> None:
        res = self.rest.update_settings(
            {
                "llm_base_url": self._llm_url.text().strip(),
                "llm_api_key": self._llm_key.text().strip(),
                "llm_model": self._llm_model.text().strip(),
                "temperature": round(self._llm_temp.value(), 3),
                "min_p": round(self._llm_minp.value(), 3),
                "repeat_penalty": round(self._llm_rep.value(), 3),
                "presence_penalty": round(self._llm_pres.value(), 3),
                "top_p": round(self._llm_topp.value(), 3),
                "top_k": self._llm_topk.value(),
                "max_tokens": self._llm_maxtok.value(),
                "history_limit": self._llm_hist.value(),
            }
        )
        self.state["settings"] = res["settings"]
        self.state_changed.emit()
        QMessageBox.information(self, "保存完了", "LLM設定を保存しました。")

    def _test_llm(self) -> None:
        res = self.rest.test_llm()
        if res.get("ok"):
            models = ", ".join(res.get("models") or []) or "ロード済み"
            self._llm_test_lbl.setStyleSheet("color: #059669; font-weight: 700;")
            self._llm_test_lbl.setText(f"✅ {res['message']} ({res['latency_ms']}ms) | {models}")
        else:
            self._llm_test_lbl.setStyleSheet("color: #DC2626; font-weight: 700;")
            self._llm_test_lbl.setText(f"❌ {res.get('message')}")

    # ------------------------------------------------------------------
    # 5. Debug Tab
    # ------------------------------------------------------------------
    def _build_debug_tab(self) -> None:
        lay = QVBoxLayout(self._tab_debug)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(12)

        ctrl = QGroupBox("デバッグ高速化・強制テスト")
        form = QFormLayout(ctrl)
        form.setSpacing(9)
        self._dbg_fast = QCheckBox("デバッグ高速化モード（既読待ち最大約3秒に短縮）")
        self._dbg_time = QLineEdit()
        self._dbg_time.setPlaceholderText("空欄＝実時刻 / 例: Mon 10:00, Sun 02:00")

        presets = QHBoxLayout()
        for label, val in (
            ("平日日中(Low)", "Mon 10:00"),
            ("平日夜(High)", "Wed 20:00"),
            ("土曜深夜(High)", "Sun 02:00"),
            ("日曜深夜(Low)", "Mon 02:00"),
            ("実時刻に戻す", ""),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, v=val: self._dbg_time.setText(v))
            presets.addWidget(b)

        btns = QHBoxLayout()
        save_dbg = QPushButton("デバッグ設定を反映")
        set_button_role(save_dbg, "primary")
        save_dbg.clicked.connect(self._save_debug)
        fire_init = QPushButton("自発メッセージを今すぐ強制発火")
        fire_init.setIcon(make_icon("bolt", TEXT_MAIN, 14))
        set_button_role(fire_init, "secondary")
        fire_init.clicked.connect(lambda: self.proactive_requested.emit("initial"))
        fire_follow = QPushButton("追撃メッセージテスト")
        set_button_role(fire_follow, "secondary")
        fire_follow.clicked.connect(lambda: self.proactive_requested.emit("followup"))
        btns.addWidget(save_dbg)
        btns.addWidget(fire_init)
        btns.addWidget(fire_follow)

        form.addRow(self._dbg_fast)
        form.addRow("時刻オーバーライド:", self._dbg_time)
        form.addRow(presets)
        form.addRow(btns)
        lay.addWidget(ctrl)

        self._dbg_status_lbl = QLabel("")
        self._dbg_status_lbl.setWordWrap(True)
        status_box = QGroupBox("現在のリアルタイム判定")
        status_lay = QVBoxLayout(status_box)
        status_lay.addWidget(self._dbg_status_lbl)
        lay.addWidget(status_box)

        log_box = QGroupBox("エンジンイベントログ")
        log_lay = QVBoxLayout(log_box)
        refresh_btn = QPushButton("ログ更新")
        refresh_btn.clicked.connect(self._refresh_logs)
        self._dbg_logs = QPlainTextEdit()
        self._dbg_logs.setReadOnly(True)
        self._dbg_logs.setFixedHeight(200)
        self._dbg_logs.setStyleSheet("background: #0F172A; color: #E2E8F0; font-family: Consolas, monospace; font-size: 11px;")
        log_lay.addWidget(refresh_btn, alignment=Qt.AlignmentFlag.AlignRight)
        log_lay.addWidget(self._dbg_logs)
        lay.addWidget(log_box)

    def _populate_debug_tab(self) -> None:
        s = self.state.get("settings") or {}
        st = self.state.get("status") or {}
        sched = st.get("schedule") or {}
        self._dbg_fast.setChecked(bool(s.get("debug_fast_mode", False)))
        self._dbg_time.setText(str(s.get("debug_time_override", "")))
        q = st.get("generation_queue") or {}
        self._dbg_status_lbl.setText(
            f"時刻: {sched.get('date_str', '')} ({sched.get('weekday_ja', '')}) {sched.get('time_str', '')} | "
            f"スロット: {sched.get('slot_label', '')} | レベル: {sched.get('level', '')}\n"
            f"コンテキスト: {sched.get('context_text', '')}\n"
            f"自発確率: {int(round(float(st.get('proactive_probability', 0)) * 100))}% | "
            f"未返信数: {st.get('proactive_unanswered_count', 0)} | "
            f"クールダウン残: {st.get('cooldown_remaining_minutes', 0)}分 | "
            f"生成キュー: 実行中 {q.get('active_count', 0)} / 待機 {q.get('pending_count', 0)}"
        )
        logs = self.state.get("debug_logs") or []
        self._dbg_logs.setPlainText(
            "\n".join(f"[{l['ts']}] {l['event']} {l.get('detail', {})}" for l in reversed(logs))
        )

    def _save_debug(self) -> None:
        res = self.rest.update_settings(
            {
                "debug_fast_mode": self._dbg_fast.isChecked(),
                "debug_time_override": self._dbg_time.text().strip(),
            }
        )
        self.state["settings"] = res["settings"]
        self.state["status"] = res["status"]
        self._populate_debug_tab()
        self.state_changed.emit()

    def _refresh_logs(self) -> None:
        self.state["debug_logs"] = self.rest.get_debug_logs().get("logs", [])
        self._populate_debug_tab()
