"""Custom PySide6 widgets for OrcaTalk: Avatar, ElidedLabel, Sidebar row, Bubble, Typing."""

from __future__ import annotations

import base64
from typing import Any, Optional

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from backend.stamps import stamp_of
from pc_app.features.speech import can_speak
from pc_app.features.stamps import ReactionBar, own_reaction, reaction_menu, stamp_pixmap
from pc_app.icons import make_icon, make_pixmap
from pc_app.theme import (
    BORDER_SUBTLE,
    ACCENT,
    ACCENT_DARK,
    ACCENT_SOFT,
    BADGE_RED,
    USER_BUBBLE_END,
    USER_BUBBLE_START,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_STRONG,
    TEXT_SUB,
)


def _decode_avatar_pixmap(data_url: str, size: int, ring_color: str = "") -> Optional[QPixmap]:
    if not data_url:
        return None
    raw_b64 = data_url.split(",", 1)[-1] if "," in data_url else data_url
    try:
        raw = base64.b64decode(raw_b64)
    except Exception:
        return None
    pix = QPixmap()
    if not pix.loadFromData(raw):
        return None

    scale = 2
    hi = size * scale
    inset = 2 * scale if ring_color else 0
    inner = hi - inset * 2

    scaled = pix.scaled(
        inner,
        inner,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    out = QPixmap(hi, hi)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if ring_color:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ring_color))
        painter.drawEllipse(0, 0, hi, hi)

    path = QPainterPath()
    path.addEllipse(inset, inset, inner, inner)
    painter.setClipPath(path)
    x = (scaled.width() - inner) // 2
    y = (scaled.height() - inner) // 2
    painter.drawPixmap(inset - x, inset - y, scaled)
    painter.end()
    out.setDevicePixelRatio(scale)
    return out


class ElidedLabel(QLabel):
    """Single-line label that elides long text cleanly without pushing parent width."""

    def __init__(
        self, text: str = "", fit_content: bool = False, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(text, parent)
        horiz = QSizePolicy.Policy.Maximum if fit_content else QSizePolicy.Policy.Ignored
        self.setSizePolicy(horiz, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)

    def minimumSizeHint(self) -> QSize:
        sh = super().minimumSizeHint()
        return QSize(0, sh.height())

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        metrics = self.fontMetrics()
        elided = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0, self.width()))
        painter.setPen(self.palette().windowText().color())
        painter.setFont(self.font())
        painter.drawText(self.rect(), int(self.alignment()) | Qt.AlignmentFlag.AlignVCenter, elided)


class AvatarWidget(QLabel):
    """Circular character avatar showing either custom photo or colored initials."""

    def __init__(self, size: int = 38, ring_color: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._size = size
        self._ring_color = ring_color
        self._character: Optional[dict[str, Any]] = None
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_ring(self, ring_color: str) -> None:
        self._ring_color = ring_color
        if self._character is not None:
            self.set_character(self._character)

    def set_character(self, character: Optional[dict[str, Any]]) -> None:
        self._character = character
        if not character:
            self.setPixmap(QPixmap())
            self.setText("?")
            return
        img_data = character.get("avatar_image") or ""
        pix = _decode_avatar_pixmap(img_data, self._size, ring_color=self._ring_color)
        if pix is not None:
            self.setPixmap(pix)
            self.setStyleSheet("border: none; background: transparent;")
            return

        self.setPixmap(QPixmap())
        color = character.get("avatar_color") or ACCENT
        text = character.get("avatar_text") or (character.get("name", "?")[:1])
        self.setText(text)
        font_px = max(12, int(self._size * 0.42))
        border_css = f"2px solid {self._ring_color}" if self._ring_color else "2px solid #FFFFFF"
        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: {color};
                color: #FFFFFF;
                border-radius: {self._size // 2}px;
                border: {border_css};
                font-weight: 800;
                font-size: {font_px}px;
            }}
            """
        )


def _format_hhmm(iso_str: str) -> str:
    if not iso_str:
        return ""
    if "T" in iso_str and len(iso_str) >= 16:
        return iso_str[11:16]
    return iso_str[:5]


def _format_bytes(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    return f"{size_bytes / 1024.0:.1f} KB"


class CharacterListItemWidget(QWidget):
    """Polished, non-overflowing sidebar row for each character or group room."""

    def __init__(
        self,
        character: dict[str, Any],
        selected: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setFixedHeight(66)
        self.setStyleSheet("background: transparent; border: none;")

        root = QHBoxLayout(self)
        root.setContentsMargins(4, 7, 10, 7)
        root.setSpacing(10)

        # Left active accent bar
        accent = QFrame()
        accent.setFixedSize(3, 38)
        accent_color = ACCENT_DARK if selected else "transparent"
        accent.setStyleSheet(f"background: {accent_color}; border: none; border-radius: 2px;")
        root.addWidget(accent, alignment=Qt.AlignmentFlag.AlignVCenter)

        avatar = AvatarWidget(size=42, ring_color="#B3DCE3" if selected else "")
        avatar.set_character(character)
        root.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 1, 0, 1)
        text_col.setSpacing(3)

        # Top line: Name + compact role/status pills + timestamp
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(5)

        name_lbl = ElidedLabel(str(character.get("name", "")))
        name_lbl.setFixedHeight(20)
        name_color = ACCENT_DARK if selected else TEXT_STRONG
        name_lbl.setStyleSheet(
            f"background: transparent; border: none; color: {name_color}; font-size: 13px; font-weight: 700;"
        )
        top_row.addWidget(name_lbl, stretch=1)

        if character.get("is_group"):
            m_count = len(character.get("member_ids") or [])
            grp_pill = QLabel(f"{m_count}人")
            grp_pill.setFixedHeight(17)
            grp_pill.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            grp_pill.setStyleSheet(
                "background: #EEF2FF; color: #4F46E5; border: none; border-radius: 6px; "
                "padding: 0px 5px; font-size: 10px; font-weight: 700;"
            )
            top_row.addWidget(grp_pill)

        if character.get("is_favorite"):
            star_lbl = QLabel()
            star_lbl.setFixedSize(13, 13)
            star_lbl.setPixmap(make_pixmap("star", "#F59E0B", 13))
            star_lbl.setStyleSheet("background: transparent; border: none;")
            top_row.addWidget(star_lbl)

        if character.get("is_muted"):
            mute_lbl = QLabel()
            mute_lbl.setFixedSize(13, 13)
            mute_lbl.setPixmap(make_pixmap("mute", TEXT_MUTED, 13))
            mute_lbl.setStyleSheet("background: transparent; border: none;")
            top_row.addWidget(mute_lbl)

        last_msg = character.get("last_message") or {}
        ts_str = _format_hhmm(last_msg.get("created_at", ""))
        if ts_str:
            ts_lbl = QLabel(ts_str)
            ts_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            ts_lbl.setStyleSheet(
                f"background: transparent; border: none; color: {TEXT_MUTED}; font-size: 10.5px; font-weight: 600;"
            )
            top_row.addWidget(ts_lbl)

        # Bottom line: Preview + Rose unread count pill
        bot_row = QHBoxLayout()
        bot_row.setContentsMargins(0, 0, 0, 0)
        bot_row.setSpacing(6)

        is_typing = bool(character.get("is_typing"))
        if is_typing:
            preview = "入力中..."
        elif last_msg.get("content"):
            sname = (last_msg.get("sender_name") or "").strip()
            preview = (
                f"{sname}: {last_msg['content']}" if sname else last_msg["content"]
            ).replace("\n", " ")
        else:
            preview = (character.get("subtitle") or "").replace("\n", " ")

        prev_lbl = ElidedLabel(preview)
        prev_lbl.setFixedHeight(18)
        prev_color = ACCENT_DARK if is_typing else TEXT_SUB
        prev_weight = "700" if is_typing else "400"
        prev_lbl.setStyleSheet(
            f"background: transparent; border: none; color: {prev_color}; font-size: 11.5px; font-weight: {prev_weight};"
        )
        bot_row.addWidget(prev_lbl, stretch=1)

        unread = int(character.get("unread_count") or 0)
        if unread > 0:
            badge = QLabel(str(unread if unread <= 99 else "99+"))
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setMinimumWidth(20)
            badge.setFixedHeight(19)
            badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            badge.setStyleSheet(
                f"background: {BADGE_RED}; color: #FFFFFF; border: none; border-radius: 9px; "
                "padding: 0px 6px; font-size: 10px; font-weight: 800;"
            )
            bot_row.addWidget(badge)

        text_col.addLayout(top_row)
        text_col.addLayout(bot_row)
        root.addLayout(text_col, stretch=1)


class MessageBubbleRow(QWidget):
    """Chat bubble row with crisp proportions and RAG/Copy actions."""

    save_to_rag_requested = Signal(dict)
    attachment_open_requested = Signal(dict)
    attachment_save_requested = Signal(dict)
    speak_requested = Signal(dict)
    reaction_requested = Signal(int, str)  # message id, emoji ("" removes it)

    def __init__(
        self,
        message: dict[str, Any],
        character: Optional[dict[str, Any]],
        grouped: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.message = dict(message)
        self.msg_id = int(message["id"])
        self.speak_btn: Optional[QPushButton] = None
        self.setStyleSheet("background: transparent; border: none;")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        is_user = message.get("role") == "user"
        stamp = stamp_of(message)
        self.reactions = ReactionBar(self.message, self._react)

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 3, 12, 3)
        root.setSpacing(9)

        if is_user:
            root.addStretch(1)

            meta_col = QVBoxLayout()
            meta_col.setSpacing(1)
            meta_col.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)

            self.read_label = QLabel("既読")
            self.read_label.setStyleSheet(
                "background: transparent; border: none; color: #17748A; font-size: 10px; font-weight: 700;"
            )
            self.read_label.setVisible(bool(message.get("is_read")))

            time_label = QLabel(_format_hhmm(message.get("created_at", "")))
            time_label.setStyleSheet(
                f"background: transparent; border: none; color: {TEXT_SUB}; font-size: 10px;"
            )

            meta_col.addWidget(self.read_label)
            meta_col.addWidget(time_label)
            root.addLayout(meta_col)

            if stamp:
                bubble: QWidget = self._make_stamp(stamp, message["content"])
            else:
                bubble = self._make_bubble_frame(message["content"], is_user=True, grouped=False)
            own_col = QVBoxLayout()
            own_col.setSpacing(3)
            own_col.addWidget(bubble, alignment=Qt.AlignmentFlag.AlignRight)
            own_col.addWidget(self.reactions, alignment=Qt.AlignmentFlag.AlignRight)
            root.addLayout(own_col)
        else:
            speaker_char = character
            if message.get("sender_name"):
                speaker_char = {
                    "id": message.get("sender_character_id") or 0,
                    "name": message.get("sender_name"),
                    "avatar_text": message.get("sender_avatar_text") or message.get("sender_name", "?")[:1],
                    "avatar_color": message.get("sender_avatar_color") or ACCENT,
                    "avatar_image": message.get("sender_avatar_image") or "",
                }

            if not grouped:
                avatar = AvatarWidget(size=36)
                avatar.set_character(speaker_char)
                root.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignTop)
            else:
                spacer = QWidget()
                spacer.setFixedWidth(36)
                spacer.setStyleSheet("background: transparent; border: none;")
                root.addWidget(spacer)

            content_col = QVBoxLayout()
            content_col.setSpacing(3)
            if not grouped:
                name_lbl = QLabel((speaker_char or {}).get("name", "Character"))
                name_lbl.setStyleSheet(
                    f"background: transparent; border: none; color: {TEXT_SUB}; font-size: 11.5px; font-weight: 700; margin-left: 2px;"
                )
                content_col.addWidget(name_lbl)

            bubble_row = QHBoxLayout()
            bubble_row.setSpacing(7)
            att = (message.get("metadata") or {}).get("attachment")
            if isinstance(att, dict) and att.get("id") and att.get("filename"):
                bubble = self._make_attachment_frame(att, grouped=grouped)
            elif stamp:
                bubble = self._make_stamp(stamp, message["content"])
            else:
                bubble = self._make_bubble_frame(message["content"], is_user=False, grouped=grouped)
            bubble_row.addWidget(bubble)

            meta_col = QVBoxLayout()
            meta_col.setSpacing(2)
            meta_col.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)

            rag_btn = QPushButton("記憶")
            rag_btn.setIcon(make_icon("bookmark", TEXT_MUTED, 11))
            rag_btn.setIconSize(QSize(11, 11))
            rag_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            rag_btn.setToolTip("この発言を背景知識(RAG)に保存")
            action_css = f"""
                QPushButton {{
                    border: none;
                    background: transparent;
                    color: {TEXT_MUTED};
                    font-size: 10px;
                    font-weight: 700;
                    padding: 2px 5px;
                    border-radius: 5px;
                }}
                QPushButton:hover {{
                    color: {ACCENT_DARK};
                    background: {ACCENT_SOFT};
                }}
                """
            rag_btn.setStyleSheet(action_css)
            rag_btn.clicked.connect(lambda: self.save_to_rag_requested.emit(self.message))

            time_label = QLabel(_format_hhmm(message.get("created_at", "")))
            time_label.setStyleSheet(
                f"background: transparent; border: none; color: {TEXT_SUB}; font-size: 10px;"
            )

            actions = QHBoxLayout()
            actions.setSpacing(0)
            if stamp:
                rag_btn.deleteLater()  # there is nothing to remember in a picture
            else:
                actions.addWidget(rag_btn)
            if can_speak(message):
                self.speak_btn = QPushButton()
                self.speak_btn.setIconSize(QSize(13, 13))
                self.speak_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                self.speak_btn.setStyleSheet(action_css)
                self.speak_btn.clicked.connect(lambda: self.speak_requested.emit(self.message))
                self.set_speaking(False)
                actions.addWidget(self.speak_btn)
            self.react_btn = QPushButton("☺")
            self.react_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.react_btn.setToolTip("リアクション")
            self.react_btn.setAccessibleName("リアクション")
            self.react_btn.setStyleSheet(action_css.replace("font-size: 10px", "font-size: 14px"))
            self.react_btn.clicked.connect(
                lambda: reaction_menu(self, self._react).popup(
                    self.react_btn.mapToGlobal(QPoint(0, self.react_btn.height()))
                )
            )
            actions.addWidget(self.react_btn)
            actions.addStretch(1)
            meta_col.addLayout(actions)
            meta_col.addWidget(time_label)
            bubble_row.addLayout(meta_col)
            content_col.addLayout(bubble_row)
            content_col.addWidget(self.reactions, alignment=Qt.AlignmentFlag.AlignLeft)

            root.addLayout(content_col)
            root.addStretch(1)

    def _react(self, emoji: str) -> None:
        """Picking the same emoji again takes the reaction back."""
        self.reaction_requested.emit(self.msg_id, "" if own_reaction(self.message) == emoji else emoji)

    def set_reactions(self, reactions: list[dict[str, Any]]) -> None:
        self.message["reactions"] = reactions
        self.reactions.refresh()

    @staticmethod
    def _make_stamp(stamp_id: str, text: str) -> QLabel:
        label = QLabel()
        label.setPixmap(stamp_pixmap(stamp_id, 132))
        label.setAccessibleName(text)
        label.setStyleSheet("background: transparent; border: none;")
        return label

    def set_speaking(self, on: bool) -> None:
        if self.speak_btn is not None:
            label = "読み上げを止める" if on else "読み上げる"
            self.speak_btn.setIcon(make_icon("stop", ACCENT_DARK, 13) if on else make_icon("speaker", TEXT_MUTED, 13))
            self.speak_btn.setToolTip(label)
            self.speak_btn.setAccessibleName(label)

    def flash(self) -> None:
        """Highlight the row for a moment, after jumping to it."""
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("flashRow")
        self.setStyleSheet("#flashRow { background: #FDE68A; border: none; border-radius: 12px; }")
        QTimer.singleShot(2200, self, self._end_flash)

    def _end_flash(self) -> None:
        self.setStyleSheet("background: transparent; border: none;")

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        copy_act = menu.addAction(make_icon("copy", TEXT_MAIN, 14), "メッセージをコピー")
        rag_act = None
        if self.message.get("role") != "user":
            rag_act = menu.addAction(make_icon("bookmark", ACCENT_DARK, 14), "背景知識(RAG)に保存")
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen == copy_act:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(str(self.message.get("content") or ""))
        elif rag_act is not None and chosen == rag_act:
            self.save_to_rag_requested.emit(self.message)

    @staticmethod
    def _make_bubble_frame(text: str, *, is_user: bool, grouped: bool) -> QFrame:
        frame = QFrame()
        frame.setMaximumWidth(500)
        frame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        if is_user:
            frame.setStyleSheet(
                f"""
                QFrame {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {USER_BUBBLE_START}, stop:1 {USER_BUBBLE_END});
                    border: none;
                    border-radius: 18px;
                    border-bottom-right-radius: 5px;
                }}
                """
            )
            text_color = "#FFFFFF"
        else:
            top_left = "18px" if grouped else "5px"
            frame.setStyleSheet(
                f"""
                QFrame {{
                    background-color: #FFFFFF;
                    border: 1px solid {BORDER_SUBTLE};
                    border-radius: 18px;
                    border-top-left-radius: {top_left};
                }}
                """
            )
            text_color = TEXT_MAIN

        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 10, 14, 10)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setMaximumWidth(468)
        lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        font = lbl.font()
        font.setPixelSize(14)
        lbl.setFont(font)
        lbl.setStyleSheet(
            f"border: none; background: transparent; color: {text_color}; font-size: 14px;"
        )

        # Compute natural single-line advance so multi-sentence bubbles expand
        # cleanly up to ~440px wide instead of wrapping prematurely into narrow columns.
        fm = QFontMetrics(font)
        lines = (text or "").splitlines() or [""]
        max_line_w = max(fm.horizontalAdvance(line) for line in lines)
        cap_w = 440
        if max_line_w > 180:
            lbl.setMinimumWidth(min(max_line_w + 6, cap_w))

        lay.addWidget(lbl)
        return frame

    def _make_attachment_frame(self, att: dict[str, Any], *, grouped: bool) -> QFrame:
        frame = QFrame()
        frame.setMinimumWidth(260)
        frame.setMaximumWidth(420)
        frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        top_left = "18px" if grouped else "5px"
        frame.setStyleSheet(
            f"""
            QFrame {{
                background-color: #FFFFFF;
                border: 1px solid #CBD5E1;
                border-radius: 16px;
                border-top-left-radius: {top_left};
            }}
            """
        )
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(13, 11, 13, 11)
        lay.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(9)
        ext = str(att.get("ext") or ".md").lstrip(".").upper()
        badge_colors = {
            "MD": "#4A90E2",
            "TXT": "#10B981",
            "CSV": "#F59E0B",
            "JSON": "#8B5CF6",
        }
        badge_col = badge_colors.get(ext, TEXT_SUB)
        badge = QLabel(ext)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedWidth(42)
        badge.setStyleSheet(
            f"border: none; background: {badge_col}; color: #FFFFFF; border-radius: 7px; padding: 4px 6px; font-size: 11px; font-weight: 800;"
        )
        top.addWidget(badge)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(1)
        fname_lbl = ElidedLabel(str(att.get("filename") or "memo.md"))
        fname_lbl.setStyleSheet(
            f"border: none; background: transparent; color: {TEXT_STRONG}; font-size: 13px; font-weight: 800;"
        )
        size_lbl = QLabel(_format_bytes(int(att.get("size_bytes") or 0)))
        size_lbl.setStyleSheet(
            f"border: none; background: transparent; color: {TEXT_SUB}; font-size: 11px;"
        )
        meta_col.addWidget(fname_lbl)
        meta_col.addWidget(size_lbl)
        top.addLayout(meta_col, stretch=1)
        lay.addLayout(top)

        preview_text = (att.get("summary") or att.get("preview") or "").strip()
        if preview_text:
            prev_lbl = QLabel(preview_text)
            prev_lbl.setWordWrap(True)
            prev_lbl.setMaximumWidth(390)
            prev_lbl.setStyleSheet(
                "border: none; background: transparent; color: #475569; font-size: 12px;"
            )
            lay.addWidget(prev_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(7)
        open_btn = QPushButton("開く")
        open_btn.setIcon(make_icon("file", "#1D4ED8", 13))
        open_btn.setIconSize(QSize(13, 13))
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.setStyleSheet(
            """
            QPushButton {
                background: #EFF6FF;
                color: #1D4ED8;
                border: 1px solid #BFDBFE;
                border-radius: 8px;
                padding: 5px 11px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover { background: #DBEAFE; }
            """
        )
        open_btn.clicked.connect(lambda: self.attachment_open_requested.emit(dict(att)))

        save_btn = QPushButton("保存")
        save_btn.setIcon(make_icon("download", "#334155", 13))
        save_btn.setIconSize(QSize(13, 13))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(
            """
            QPushButton {
                background: #F8FAFC;
                color: #334155;
                border: 1px solid #CBD5E1;
                border-radius: 8px;
                padding: 5px 11px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover { background: #F1F5F9; }
            """
        )
        save_btn.clicked.connect(lambda: self.attachment_save_requested.emit(dict(att)))
        btn_row.addWidget(open_btn)
        btn_row.addWidget(save_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)
        return frame

    def set_read(self, is_read: bool) -> None:
        self.message["is_read"] = is_read
        if hasattr(self, "read_label"):
            self.read_label.setVisible(is_read)


class TypingIndicatorRow(QWidget):
    """Animated '入力中...' 3-dot OrcaTalk indicator."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent; border: none;")
        self._step = 0
        self._timer = QTimer(self)
        self._timer.setInterval(320)
        self._timer.timeout.connect(self._tick)

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 4, 12, 8)
        root.setSpacing(9)

        self.avatar = AvatarWidget(size=36)
        root.addWidget(self.avatar, alignment=Qt.AlignmentFlag.AlignCenter)

        bubble = QFrame()
        bubble.setStyleSheet(
            f"""
            QFrame {{
                background-color: #FFFFFF;
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 18px;
                border-top-left-radius: 5px;
            }}
            """
        )
        lay = QHBoxLayout(bubble)
        lay.setContentsMargins(13, 8, 13, 8)
        lay.setSpacing(7)

        self.label = QLabel("入力中")
        self.label.setStyleSheet(
            f"border: none; background: transparent; color: {TEXT_SUB}; font-size: 12px; font-weight: 700;"
        )
        self.dots = QLabel("● ○ ○")
        self.dots.setStyleSheet(
            f"border: none; background: transparent; color: {ACCENT_DARK}; font-size: 12px; font-weight: 800;"
        )
        lay.addWidget(self.label)
        lay.addWidget(self.dots)

        root.addWidget(bubble)
        root.addStretch(1)
        self.hide()

    def set_character(self, character: Optional[dict[str, Any]]) -> None:
        self.avatar.set_character(character)
        if character and character.get("name"):
            self.label.setText(f"{character['name']} が入力中")
        else:
            self.label.setText("入力中")

    def set_speaker(self, speaker: Optional[dict[str, Any]], fallback: Optional[dict[str, Any]]) -> None:
        target = speaker or fallback
        self.avatar.set_character(target)
        if speaker and speaker.get("name"):
            self.label.setText(f"{speaker['name']} が入力中")
        else:
            self.label.setText("入力中")

    def start(self) -> None:
        self._step = 0
        self._tick()
        self._timer.start()
        self.show()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        frames = ["● ○ ○", "○ ● ○", "○ ○ ●"]
        self.dots.setText(frames[self._step % len(frames)])
        self._step += 1
