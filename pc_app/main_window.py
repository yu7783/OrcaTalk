"""Native PySide6 desktop main window for OrcaTalk."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeyEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSystemTrayIcon,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pc_app.api_client import OrcaRestClient, WebSocketWorker
from pc_app.autostart import is_autostart_enabled, set_autostart_enabled
from pc_app.features import TOOLS
from pc_app.features.history import HistoryBrowser
from pc_app.features.search import SearchPanel
from pc_app.features.speech import SpeechPlayer
from pc_app.features.stamps import open_above, stamp_menu, stamp_pixmap
from pc_app.icons import make_icon
from pc_app.pairing_dialog import PairingDialog
from pc_app.server_runner import get_lan_ips
from pc_app.settings_dialog import SettingsDialog
from pc_app.world_store_dialog import WorldStoreDialog
from pc_app.theme import (
    BORDER_INPUT,
    BORDER_SUBTLE,
    CHAT_CANVAS,
    DIALOG_COMMON_QSS,
    MENU_QSS,
    ACCENT,
    ACCENT_BORDER,
    ACCENT_DARK,
    ACCENT_HOVER,
    ACCENT_SOFT,
    SIDEBAR_BG,
    SLIM_SCROLLBAR_QSS,
    SURFACE_MUTED,
    TEXT_MAIN,
    TEXT_MUTED,
    TEXT_STRONG,
    TEXT_SUB,
    set_button_role,
)
from pc_app.widgets import (
    AvatarWidget,
    CharacterListItemWidget,
    ElidedLabel,
    MessageBubbleRow,
    TypingIndicatorRow,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ICON_ICO_PATH = _PROJECT_ROOT / "assets" / "icons" / "orcatalk.ico"
_ICON_PNG_PATH = _PROJECT_ROOT / "assets" / "icons" / "orcatalk_icon_256.png"


def _create_tray_icon() -> QIcon:
    icon = QIcon()
    if _ICON_ICO_PATH.exists():
        icon.addFile(str(_ICON_ICO_PATH))
    if _ICON_PNG_PATH.exists():
        icon.addFile(str(_ICON_PNG_PATH))
    if not icon.isNull():
        return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(ACCENT))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(14, 16, 36, 26, 8, 8)
    painter.setBrush(QColor(ACCENT))
    painter.drawEllipse(20, 26, 5, 5)
    painter.drawEllipse(29, 26, 5, 5)
    painter.drawEllipse(38, 26, 5, 5)
    painter.end()
    return QIcon(pix)


def _play_native_chime() -> None:
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_OK)
    except Exception:
        pass


def _format_date_jp(date_str: str) -> str:
    parts = (date_str or "").split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        return f"{int(parts[0])}年{int(parts[1])}月{int(parts[2])}日"
    return date_str


class ChatComposerEdit(QPlainTextEdit):
    """Auto-expanding multiline composer where Enter sends and Shift+Enter inserts a newline."""

    def __init__(self, on_submit: Any, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_submit = on_submit
        self.setPlaceholderText("メッセージを入力... (Enterで送信 / Shift+Enterで改行)")
        self.setFixedHeight(44)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet(
            f"""
            QPlainTextEdit {{
                background: {SURFACE_MUTED};
                border: 1.5px solid {BORDER_INPUT};
                border-radius: 16px;
                padding: 9px 14px;
                font-size: 14px;
                color: {TEXT_MAIN};
            }}
            QPlainTextEdit:focus {{
                border: 1.5px solid {ACCENT};
                background: #FFFFFF;
            }}
            """
        )
        self.textChanged.connect(self._adjust_height)

    def _adjust_height(self) -> None:
        doc = self.document()
        doc.setTextWidth(max(120, self.viewport().width()))
        doc_h = int(doc.size().height())
        lines = max(1, self.toPlainText().count("\n") + 1)
        target = max(44, min(112, max(doc_h + 18, lines * 22 + 20)))
        if abs(self.height() - target) > 2:
            self.setFixedHeight(target)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._adjust_height()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ):
            event.accept()
            self._on_submit()
            return
        super().keyPressEvent(event)


class OrcaMainWindow(QMainWindow):
    """Native PC OrcaTalk application window."""

    _llm_status_signal = Signal(dict)
    hub_event = Signal(dict)  # every hub event, after the window itself has handled it

    def __init__(
        self,
        hub_url: str = "http://127.0.0.1:8000",
        ws_url: str = "ws://127.0.0.1:8000/ws",
        start_ws: bool = True,
        llm_runner: Optional[Any] = None,
        minimize_to_tray: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.rest = OrcaRestClient(hub_url)
        self._llm_runner = llm_runner
        self._llm_poll_busy = False
        self._minimize_to_tray = minimize_to_tray
        self._force_quit = False
        self._tray_hint_shown = False
        self._char_filter = "all"
        self.state: dict[str, Any] = {
            "active_character": None,
            "characters": [],
            "messages": [],
            "settings": {},
            "schedules": {},
            "lore": [],
            "status": {},
            "debug_logs": [],
            "remote": {},
        }
        self._bubble_widgets: dict[int, MessageBubbleRow] = {}
        self._empty_state_widget: Optional[QWidget] = None
        self._sound_enabled = True
        self._data_epoch: Optional[int] = None
        self._settings_dialog: Optional[SettingsDialog] = None
        self._lan_ip_str = "PCのIPアドレス"

        self.setWindowTitle("OrcaTalk Desktop")
        self.resize(1100, 740)
        self.setMinimumSize(820, 560)
        self._app_icon = _create_tray_icon()
        self.setWindowIcon(self._app_icon)
        self.setStyleSheet(SLIM_SCROLLBAR_QSS + MENU_QSS)

        self._build_ui()
        self.speech = SpeechPlayer(self)
        self.speech.current_changed.connect(self._mark_speaking)
        self.speech.failed.connect(self._show_error_banner)
        self._setup_tray()
        self.bootstrap()

        self.ws_worker: Optional[WebSocketWorker] = None
        if start_ws:
            self.ws_worker = WebSocketWorker(ws_url, self)
            self.ws_worker.connected_changed.connect(self._on_ws_connected)
            self.ws_worker.event_received.connect(self._on_ws_event)
            self.ws_worker.start()

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(30000)
        self._status_timer.timeout.connect(self._refresh_status_only)
        self._status_timer.start()

        self._llm_timer = QTimer(self)
        self._llm_timer.setInterval(2500)
        if self._llm_runner is not None:
            self._llm_status_signal.connect(self._apply_llm_status)
            self._llm_timer.timeout.connect(self._poll_llm_status)
            QTimer.singleShot(150, self._poll_llm_status)
            self._llm_timer.start()

        self._error_hide_timer = QTimer(self)
        self._error_hide_timer.setInterval(12000)
        self._error_hide_timer.setSingleShot(True)
        self._error_hide_timer.timeout.connect(self.error_bar.hide)
        self._last_error_tray_ts: float = 0.0

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # Left Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(298)
        sidebar.setStyleSheet(
            f"#sidebar {{ background: {SIDEBAR_BG}; border-right: 1px solid {BORDER_SUBTLE}; }}"
        )
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(0, 0, 0, 0)
        sb_lay.setSpacing(0)

        # Brand Header
        brand_bar = QFrame()
        brand_bar.setObjectName("brandBar")
        brand_bar.setFixedHeight(60)
        brand_bar.setStyleSheet(
            f"#brandBar {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {ACCENT}, stop:1 {ACCENT_DARK}); border: none; }}"
        )
        brand_lay = QHBoxLayout(brand_bar)
        brand_lay.setContentsMargins(14, 0, 12, 0)
        brand_lay.setSpacing(9)
        if _ICON_PNG_PATH.exists():
            brand_icon_lbl = QLabel()
            brand_icon_lbl.setFixedSize(28, 28)
            brand_pix = QPixmap(str(_ICON_PNG_PATH)).scaled(
                28,
                28,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            brand_icon_lbl.setPixmap(brand_pix)
            brand_icon_lbl.setStyleSheet("background: transparent; border: none;")
            brand_lay.addWidget(brand_icon_lbl)
        brand_lbl = QLabel("OrcaTalk")
        brand_lbl.setStyleSheet(
            "color: #FFFFFF; font-size: 16.5px; font-weight: 800; letter-spacing: 0.4px; background: transparent; border: none;"
        )
        brand_lay.addWidget(brand_lbl)
        brand_lay.addStretch(1)

        emoji_btn_css = """
            QPushButton {
                background: rgba(255, 255, 255, 0.22);
                border: 1px solid rgba(255, 255, 255, 0.35);
                border-radius: 16px;
                color: #FFFFFF;
                font-size: 14px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.34);
            }
        """
        self.btn_world_store = QPushButton("🌐")
        self.btn_world_store.setFixedSize(32, 32)
        self.btn_world_store.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_world_store.setToolTip("ワールド＆キャラを追加 (World Store)")
        self.btn_world_store.setStyleSheet(emoji_btn_css)
        self.btn_world_store.clicked.connect(self._open_world_store)
        brand_lay.addWidget(self.btn_world_store)

        self.btn_tools = QPushButton("🧰")
        self.btn_tools.setFixedSize(32, 32)
        self.btn_tools.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tools.setToolTip("ツール")
        self.btn_tools.setStyleSheet(emoji_btn_css)
        self.btn_tools.clicked.connect(self._open_tools_menu)
        brand_lay.addWidget(self.btn_tools)

        self.btn_add_menu = QPushButton()
        self.btn_add_menu.setIcon(make_icon("plus", "#FFFFFF", 16))
        self.btn_add_menu.setIconSize(QSize(16, 16))
        self.btn_add_menu.setFixedSize(32, 32)
        self.btn_add_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_menu.setToolTip("キャラクター・グループを追加")
        self.btn_add_menu.setStyleSheet(
            """
            QPushButton {
                background: rgba(255, 255, 255, 0.22);
                border: 1px solid rgba(255, 255, 255, 0.35);
                border-radius: 16px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.34);
            }
            """
        )
        self.btn_add_menu.clicked.connect(self._open_add_menu)
        brand_lay.addWidget(self.btn_add_menu)
        sb_lay.addWidget(brand_bar)

        # Search + Filter Bar
        search_wrap = QWidget()
        search_wrap.setStyleSheet("background: #FFFFFF;")
        sw_lay = QVBoxLayout(search_wrap)
        sw_lay.setContentsMargins(10, 10, 10, 6)
        sw_lay.setSpacing(7)

        self.char_search = QLineEdit()
        self.char_search.setPlaceholderText("キャラ・メッセージを検索")
        self.char_search.setClearButtonEnabled(True)
        self.char_search.addAction(
            make_icon("search", TEXT_MUTED, 14), QLineEdit.ActionPosition.LeadingPosition
        )
        self.char_search.setStyleSheet(
            f"""
            QLineEdit {{
                padding: 7px 10px;
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 15px;
                background: {SURFACE_MUTED};
                font-size: 12px;
                color: {TEXT_MAIN};
            }}
            QLineEdit:focus {{
                border: 1.5px solid {ACCENT};
                background: #FFFFFF;
            }}
            """
        )
        self.char_search.textChanged.connect(self._on_search_changed)
        sw_lay.addWidget(self.char_search)

        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(5)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        pill_css = f"""
            QPushButton {{
                background: {SURFACE_MUTED};
                color: {TEXT_SUB};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 11px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 700;
            }}
            QPushButton:hover:!checked {{
                background: #F1F5F9;
                color: {TEXT_MAIN};
            }}
            QPushButton:checked {{
                background: {ACCENT_SOFT};
                color: {ACCENT_DARK};
                border: 1px solid {ACCENT_BORDER};
            }}
        """
        for key, label in (
            ("all", "すべて"),
            ("solo", "個人"),
            ("group", "グループ"),
            ("favorite", "お気に入り"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.setFixedHeight(24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(pill_css)
            btn.clicked.connect(lambda _=False, k=key: self._set_char_filter(k))
            self._filter_group.addButton(btn)
            filter_row.addWidget(btn)
        filter_row.addStretch(1)
        sw_lay.addLayout(filter_row)
        sb_lay.addWidget(search_wrap)

        # Character List
        self.char_list = QListWidget()
        self.char_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.char_list.setSpacing(2)
        self.char_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.char_list.customContextMenuRequested.connect(self._show_char_context_menu)
        self.char_list.setStyleSheet(
            f"""
            QListWidget {{
                border: none;
                padding: 4px 8px;
                background: #FFFFFF;
                outline: none;
            }}
            QListWidget::item {{
                border-radius: 12px;
                padding: 0px;
                border: 1px solid transparent;
            }}
            QListWidget::item:selected {{
                background: {ACCENT_SOFT};
                border: 1px solid {ACCENT_BORDER};
            }}
            QListWidget::item:hover:!selected {{
                background: {SURFACE_MUTED};
            }}
            """
        )
        self.char_list.itemClicked.connect(self._on_character_clicked)
        sb_lay.addWidget(self.char_list, stretch=1)
        self.search_panel = SearchPanel(self)
        sb_lay.addWidget(self.search_panel, stretch=2)

        # Compact Bottom Status Dock
        lan_ips = get_lan_ips()
        self._lan_ip_str = lan_ips[0] if lan_ips else "PCのIPアドレス"
        lan_box = QFrame()
        lan_box.setObjectName("lanBox")
        lan_box.setStyleSheet(
            f"#lanBox {{ background: {SURFACE_MUTED}; border-top: 1px solid {BORDER_SUBTLE}; }}"
        )
        lan_lay = QVBoxLayout(lan_box)
        lan_lay.setContentsMargins(10, 9, 10, 10)
        lan_lay.setSpacing(6)

        self.llm_status_lbl = QLabel(
            "⏳ AIモデル起動中…（そのまま閲覧OK）" if self._llm_runner is not None else "⚪ AI外部接続モード"
        )
        self.llm_status_lbl.setWordWrap(True)
        self.llm_status_lbl.setStyleSheet(
            "font-size: 11px; color: #92400E; background: #FEF3C7; border: 1px solid #FDE68A; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
            if self._llm_runner is not None
            else f"font-size: 11px; color: #475569; background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
        )

        self.remote_status_btn = QPushButton("自宅Wi-Fiのみ (外出先OFF)")
        self.remote_status_btn.setIcon(make_icon("wifi", "#475569", 14))
        self.remote_status_btn.setIconSize(QSize(14, 14))
        self.remote_status_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remote_status_btn.setToolTip(
            f"Android接続先: {self._lan_ip_str}:8000\nクリックして外出先HTTPS設定を開く"
        )
        self.remote_status_btn.setStyleSheet(
            f"QPushButton {{ text-align: left; font-size: 11px; color: #475569; background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 5px 9px; font-weight: 700; }}"
            "QPushButton:hover { background: #F1F5F9; }"
        )
        self.remote_status_btn.clicked.connect(self._open_pairing_dialog)

        pair_btn = QPushButton("スマホ接続・QRコード")
        pair_btn.setIcon(make_icon("phone", ACCENT_DARK, 15))
        pair_btn.setIconSize(QSize(15, 15))
        pair_btn.setMinimumHeight(32)
        pair_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pair_btn.clicked.connect(self._open_pairing_dialog)
        pair_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {ACCENT_SOFT};
                color: {ACCENT_DARK};
                border: 1px solid {ACCENT_BORDER};
                border-radius: 9px;
                padding: 5px 10px;
                font-size: 12px;
                font-weight: 800;
            }}
            QPushButton:hover {{
                background: #FFE4EA;
                border-color: {ACCENT};
            }}
            """
        )

        lan_lay.addWidget(self.llm_status_lbl)
        lan_lay.addWidget(self.remote_status_btn)
        lan_lay.addWidget(pair_btn)
        sb_lay.addWidget(lan_box)

        shell.addWidget(sidebar)

        # Main Chat Column
        main_col = QWidget()
        main_col.setObjectName("mainCol")
        main_col.setStyleSheet(f"#mainCol {{ background: {CHAT_CANVAS}; }}")
        main_lay = QVBoxLayout(main_col)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        # Header
        header = QFrame()
        header.setObjectName("chatHeader")
        header.setFixedHeight(60)
        header.setStyleSheet(
            f"#chatHeader {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {ACCENT}, stop:1 {ACCENT_DARK}); border: none; }}"
        )
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(16, 0, 14, 0)
        h_lay.setSpacing(10)

        self.header_avatar = AvatarWidget(size=40, ring_color="#B3FFFFFF")
        h_lay.addWidget(self.header_avatar, alignment=Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 7, 0, 7)
        title_col.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)
        self.header_name = ElidedLabel("OrcaTalk", fit_content=True)
        self.header_name.setFixedHeight(22)
        self.header_name.setStyleSheet(
            "color: #FFFFFF; font-size: 15px; font-weight: 800; background: transparent; border: none;"
        )
        self.ws_badge = QLabel("●")
        self.ws_badge.setFixedSize(12, 20)
        self.ws_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ws_badge.setToolTip("WebSocket接続状態")
        self.ws_badge.setStyleSheet(
            "color: #FCA5A5; font-size: 10px; background: transparent; border: none;"
        )
        name_row.addWidget(self.header_name)
        name_row.addWidget(self.ws_badge)
        name_row.addStretch(1)

        self.header_sub = ElidedLabel("")
        self.header_sub.setFixedHeight(16)
        self.header_sub.setStyleSheet(
            "color: rgba(255,255,255,0.92); font-size: 11px; font-weight: 500; background: transparent; border: none;"
        )
        title_col.addLayout(name_row)
        title_col.addWidget(self.header_sub)
        h_lay.addLayout(title_col, stretch=1)

        self.level_badge = QLabel("Medium")
        self.level_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.level_badge.setFixedHeight(24)
        self.level_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.level_badge.setStyleSheet(
            "background: #F59E0B; color: #FFFFFF; border: none; border-radius: 12px; padding: 2px 10px; font-size: 11px; font-weight: 800;"
        )
        h_lay.addWidget(self.level_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        header_pill_css = """
            QPushButton {
                background: rgba(255, 255, 255, 0.18);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 0.42);
                border-radius: 15px;
                padding: 4px 11px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.28);
            }
        """

        self.btn_boost = QPushButton("おしゃべり")
        self.btn_boost.setIcon(make_icon("flame", "#FFFFFF", 14))
        self.btn_boost.setIconSize(QSize(14, 14))
        self.btn_boost.setCheckable(True)
        self.btn_boost.setFixedHeight(32)
        self.btn_boost.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_boost.clicked.connect(self._open_boost_dialog)
        self.btn_boost.setStyleSheet(
            header_pill_css
            + "QPushButton:checked { background: #FB923C; color: #FFFFFF; border-color: #FED7AA; }"
        )
        h_lay.addWidget(self.btn_boost, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.btn_debug_toggle = QPushButton("デバッグ")
        self.btn_debug_toggle.setIcon(make_icon("bolt", "#FFFFFF", 14))
        self.btn_debug_toggle.setIconSize(QSize(14, 14))
        self.btn_debug_toggle.setCheckable(True)
        self.btn_debug_toggle.setFixedHeight(32)
        self.btn_debug_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_debug_toggle.clicked.connect(self._toggle_debug_mode)
        self.btn_debug_toggle.setStyleSheet(
            header_pill_css
            + "QPushButton:checked { background: #FEF08A; color: #713F12; border-color: #FDE047; }"
        )
        h_lay.addWidget(self.btn_debug_toggle, alignment=Qt.AlignmentFlag.AlignVCenter)

        circle_btn_css = """
            QPushButton {
                background: rgba(255, 255, 255, 0.20);
                border: none;
                border-radius: 16px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.32);
            }
        """

        self.btn_sound = QPushButton()
        self.btn_sound.setIcon(make_icon("bell", "#FFFFFF", 16))
        self.btn_sound.setIconSize(QSize(16, 16))
        self.btn_sound.setFixedSize(32, 32)
        self.btn_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sound.setToolTip("着信音 ON/OFF")
        self.btn_sound.clicked.connect(self._toggle_sound)
        self.btn_sound.setStyleSheet(circle_btn_css)
        h_lay.addWidget(self.btn_sound, alignment=Qt.AlignmentFlag.AlignVCenter)

        btn_settings = QPushButton("設定")
        btn_settings.setIcon(make_icon("settings", "#FFFFFF", 14))
        btn_settings.setIconSize(QSize(14, 14))
        btn_settings.setFixedHeight(32)
        btn_settings.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_settings.clicked.connect(lambda: self.open_settings(0))
        btn_settings.setStyleSheet(
            """
            QPushButton {
                background: rgba(255, 255, 255, 0.22);
                color: #FFFFFF;
                border: none;
                border-radius: 15px;
                padding: 4px 12px;
                font-size: 12px;
                font-weight: 700;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.34);
            }
            """
        )
        h_lay.addWidget(btn_settings, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.btn_room_menu = QPushButton()
        self.btn_room_menu.setIcon(make_icon("more", "#FFFFFF", 16))
        self.btn_room_menu.setIconSize(QSize(16, 16))
        self.btn_room_menu.setFixedSize(32, 32)
        self.btn_room_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_room_menu.setToolTip("ルームメニュー")
        self.btn_room_menu.clicked.connect(self._open_room_menu)
        self.btn_room_menu.setStyleSheet(circle_btn_css)
        h_lay.addWidget(self.btn_room_menu, alignment=Qt.AlignmentFlag.AlignVCenter)

        main_lay.addWidget(header)

        # Collapsible Talkative Boost Bar
        self.boost_bar = QFrame()
        self.boost_bar.setObjectName("boostBar")
        self.boost_bar.setStyleSheet("#boostBar { background: #FFF7ED; border-bottom: 1px solid #FED7AA; }")
        bb_lay = QHBoxLayout(self.boost_bar)
        bb_lay.setContentsMargins(16, 7, 16, 7)
        self.boost_status_lbl = QLabel("おしゃべりブースト中")
        self.boost_status_lbl.setStyleSheet(
            "color: #9A3412; font-size: 12px; font-weight: 700; background: transparent; border: none;"
        )
        btn_stop_boost = QPushButton("停止")
        btn_stop_boost.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_stop_boost.setStyleSheet(
            "QPushButton { background: #EA580C; color: #FFFFFF; border: none; border-radius: 7px; padding: 4px 12px; font-size: 11px; font-weight: 700; }"
        )
        btn_stop_boost.clicked.connect(self._stop_boost)
        bb_lay.addWidget(self.boost_status_lbl, stretch=1)
        bb_lay.addWidget(btn_stop_boost)
        self.boost_bar.hide()
        main_lay.addWidget(self.boost_bar)

        # Collapsible Quick Debug Bar
        self.quick_debug_bar = QFrame()
        self.quick_debug_bar.setObjectName("quickDebugBar")
        self.quick_debug_bar.setStyleSheet("#quickDebugBar { background: #FFFBEB; border-bottom: 1px solid #FDE68A; }")
        qd_lay = QHBoxLayout(self.quick_debug_bar)
        qd_lay.setContentsMargins(16, 7, 16, 7)
        qd_lay.setSpacing(6)
        self.debug_status_lbl = QLabel("デバッグ高速化モードON")
        self.debug_status_lbl.setStyleSheet(
            "color: #78350F; font-size: 12px; font-weight: 600; background: transparent; border: none;"
        )
        btn_fire = QPushButton("自発発火")
        btn_fire.setIcon(make_icon("bolt", "#FFFFFF", 12))
        btn_fire.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_fire.setStyleSheet(
            "QPushButton { background: #F59E0B; color: #FFFFFF; border: none; border-radius: 7px; padding: 4px 10px; font-size: 11px; font-weight: 700; }"
        )
        btn_fire.clicked.connect(lambda: self._trigger_proactive("initial"))
        btn_follow = QPushButton("追撃テスト")
        btn_follow.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_follow.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #92400E; border: 1px solid #F59E0B; border-radius: 7px; padding: 4px 10px; font-size: 11px; font-weight: 700; }"
        )
        btn_follow.clicked.connect(lambda: self._trigger_proactive("followup"))
        btn_logs = QPushButton("詳細ログ")
        btn_logs.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_logs.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #92400E; border: 1px solid #F59E0B; border-radius: 7px; padding: 4px 10px; font-size: 11px; font-weight: 700; }"
        )
        btn_logs.clicked.connect(lambda: self.open_settings(4))

        qd_lay.addWidget(self.debug_status_lbl, stretch=1)
        qd_lay.addWidget(btn_fire)
        qd_lay.addWidget(btn_follow)
        qd_lay.addWidget(btn_logs)
        self.quick_debug_bar.hide()
        main_lay.addWidget(self.quick_debug_bar)

        # Collapsible Non-Blocking Error Banner
        self.error_bar = QFrame()
        self.error_bar.setObjectName("errorBar")
        self.error_bar.setStyleSheet(
            "#errorBar { background: #FEF2F2; border-bottom: 1px solid #FECACA; }"
        )
        eb_lay = QHBoxLayout(self.error_bar)
        eb_lay.setContentsMargins(16, 7, 16, 7)
        eb_lay.setSpacing(8)
        self.error_status_lbl = QLabel("")
        self.error_status_lbl.setWordWrap(True)
        self.error_status_lbl.setStyleSheet(
            "color: #991B1B; font-size: 12px; font-weight: 700; background: transparent; border: none;"
        )
        btn_close_error = QPushButton("閉じる")
        btn_close_error.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close_error.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #991B1B; border: 1px solid #FCA5A5; border-radius: 7px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
        )
        btn_close_error.clicked.connect(self.error_bar.hide)
        eb_lay.addWidget(self.error_status_lbl, stretch=1)
        eb_lay.addWidget(btn_close_error)
        self.error_bar.hide()
        main_lay.addWidget(self.error_bar)

        # Chat Scroll Timeline
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("chatScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll_area.setStyleSheet(f"#chatScroll {{ background: {CHAT_CANVAS}; border: none; }}")

        self.timeline_container = QWidget()
        self.timeline_container.setObjectName("timelineContainer")
        self.timeline_container.setStyleSheet(f"#timelineContainer {{ background: {CHAT_CANVAS}; }}")
        self.timeline_layout = QVBoxLayout(self.timeline_container)
        self.timeline_layout.setContentsMargins(14, 14, 14, 14)
        self.timeline_layout.setSpacing(5)
        self.timeline_layout.addStretch(1)

        self.typing_row = TypingIndicatorRow()
        self.timeline_layout.addWidget(self.typing_row)
        self.scroll_area.setWidget(self.timeline_container)
        main_lay.addWidget(self.scroll_area, stretch=1)

        # Floating "Scroll to latest" pill anchored inside scroll_area viewport
        self.btn_scroll_latest = QPushButton(" 最新へ", self.scroll_area)
        self.btn_scroll_latest.setIcon(make_icon("arrow_down", "#FFFFFF", 13))
        self.btn_scroll_latest.setIconSize(QSize(13, 13))
        self.btn_scroll_latest.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_scroll_latest.setStyleSheet(
            f"""
            QPushButton {{
                background: {ACCENT_DARK};
                color: #FFFFFF;
                border: none;
                border-radius: 13px;
                padding: 6px 13px;
                font-size: 11.5px;
                font-weight: 800;
            }}
            QPushButton:hover {{
                background: {ACCENT_HOVER};
            }}
            """
        )
        self.btn_scroll_latest.clicked.connect(lambda: self.history.go_to_latest())
        self.btn_scroll_latest.hide()
        self.history = HistoryBrowser(self)
        self.scroll_area.installEventFilter(self)
        vsb = self.scroll_area.verticalScrollBar()
        vsb.valueChanged.connect(self._update_scroll_latest_btn)
        vsb.rangeChanged.connect(lambda _a, _b: self._update_scroll_latest_btn())

        # Composer Bar
        composer = QFrame()
        composer.setObjectName("composerBar")
        composer.setStyleSheet(
            f"#composerBar {{ background: #FFFFFF; border-top: 1px solid {BORDER_SUBTLE}; }}"
        )
        c_lay = QHBoxLayout(composer)
        c_lay.setContentsMargins(16, 10, 16, 12)
        c_lay.setSpacing(10)

        self.stamp_btn = QPushButton()
        self.stamp_btn.setIcon(QIcon(stamp_pixmap("yay", 28)))
        self.stamp_btn.setIconSize(QSize(28, 28))
        self.stamp_btn.setFixedSize(42, 42)
        self.stamp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stamp_btn.setToolTip("スタンプ")
        self.stamp_btn.setAccessibleName("スタンプ")
        self.stamp_btn.setStyleSheet(
            f"QPushButton {{ background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 21px; }}"
            f"QPushButton:hover {{ background: {ACCENT_SOFT}; }}"
        )
        self.stamp_btn.clicked.connect(lambda: open_above(stamp_menu(self, self.send_stamp), self.stamp_btn))
        self.input_edit = ChatComposerEdit(self.send_current_message)
        send_btn = QPushButton(" 送信")
        send_btn.setIcon(make_icon("send", "#FFFFFF", 15))
        send_btn.setIconSize(QSize(15, 15))
        send_btn.setFixedHeight(42)
        send_btn.setMinimumWidth(88)
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {ACCENT}, stop:1 {ACCENT_DARK});
                color: #FFFFFF;
                border: none;
                border-radius: 21px;
                padding: 0 16px;
                font-weight: 800;
                font-size: 13.5px;
            }}
            QPushButton:hover {{
                background: {ACCENT_HOVER};
            }}
            QPushButton:pressed {{
                background: #125E70;
            }}
            """
        )
        send_btn.clicked.connect(self.send_current_message)

        c_lay.addWidget(self.stamp_btn, alignment=Qt.AlignmentFlag.AlignBottom)
        c_lay.addWidget(self.input_edit, stretch=1)
        c_lay.addWidget(send_btn, alignment=Qt.AlignmentFlag.AlignBottom)
        main_lay.addWidget(composer)

        shell.addWidget(main_col, stretch=1)

    def eventFilter(self, watched: Any, event: Any) -> bool:
        if watched is self.scroll_area and event.type() == QEvent.Type.Resize:
            self._position_scroll_latest_btn()
        return super().eventFilter(watched, event)

    def _position_scroll_latest_btn(self) -> None:
        self.btn_scroll_latest.adjustSize()
        sw = self.scroll_area.viewport().width()
        sh = self.scroll_area.viewport().height()
        bw = self.btn_scroll_latest.width()
        bh = self.btn_scroll_latest.height()
        self.btn_scroll_latest.move(max(12, sw - bw - 18), max(12, sh - bh - 14))

    def _update_scroll_latest_btn(self) -> None:
        vsb = self.scroll_area.verticalScrollBar()
        gap = vsb.maximum() - vsb.value()
        show = self.history.viewing_past or (vsb.maximum() > 0 and gap > 140)
        if show:
            self._position_scroll_latest_btn()
            self.btn_scroll_latest.show()
            self.btn_scroll_latest.raise_()
        else:
            self.btn_scroll_latest.hide()

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._app_icon, self)
        self.tray.setToolTip("OrcaTalk（バックグラウンド常駐中）")
        menu = QMenu(self)
        show_act = QAction("💬 OrcaTalkを開く", self)
        show_act.triggered.connect(self._show_and_focus)
        pair_act = QAction("📱 スマホ接続・外出先設定", self)
        pair_act.triggered.connect(self._open_pairing_from_tray)
        menu.addAction(show_act)
        menu.addAction(pair_act)
        menu.addSeparator()

        self._autostart_act = QAction("📌 Windows起動時にバックグラウンド常駐", self)
        self._autostart_act.setCheckable(True)
        self._autostart_act.setChecked(is_autostart_enabled())
        self._autostart_act.triggered.connect(self._toggle_autostart)
        menu.addAction(self._autostart_act)
        menu.addSeparator()

        quit_act = QAction("⏻ 完全終了（AI・サーバーも停止）", self)
        quit_act.triggered.connect(self.quit_application)
        menu.addAction(quit_act)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_and_focus()

    def _open_pairing_from_tray(self) -> None:
        self._show_and_focus()
        self._open_pairing_dialog()

    def _toggle_autostart(self, checked: bool) -> None:
        try:
            enabled = set_autostart_enabled(checked)
            self._autostart_act.setChecked(enabled)
            self.tray.showMessage(
                "OrcaTalk 自動起動",
                "Windows起動時のバックグラウンド常駐を有効にしました。"
                if enabled
                else "Windows起動時の自動常駐を解除しました。",
                self._app_icon,
                3000,
            )
        except Exception as exc:
            self._autostart_act.setChecked(is_autostart_enabled())
            QMessageBox.warning(self, "設定エラー", f"スタートアップ登録に失敗しました: {exc}")

    def quit_application(self) -> None:
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _show_and_focus(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------
    # Menus & Filters
    # ------------------------------------------------------------------
    def _set_char_filter(self, key: str) -> None:
        self._char_filter = key
        self._render_characters()

    def _on_search_changed(self, text: str) -> None:
        self._render_characters()
        self.search_panel.set_query(text)

    def _open_world_store(self) -> None:
        default_url = (self.state.get("settings") or {}).get("world_repo_url", "")
        dlg = WorldStoreDialog(self.rest, default_repo_url=default_url, parent=self)
        dlg.installed_changed.connect(lambda _res: self.bootstrap())
        dlg.exec()

    def _open_tools_menu(self) -> None:
        menu = QMenu(self)
        for tool in TOOLS:
            menu.addAction(tool.label).triggered.connect(lambda _=False, t=tool: t.open(self))
        menu.exec(self.btn_tools.mapToGlobal(QPoint(0, self.btn_tools.height() + 4)))

    def _open_add_menu(self) -> None:
        menu = QMenu(self)
        act_store = menu.addAction(make_icon("star", "#2563EB", 14), "🌐 ワールド＆キャラを追加 (Store)")
        act_preset = menu.addAction(make_icon("star", ACCENT_DARK, 14), "プリセットキャラを追加")
        act_group = menu.addAction(make_icon("users", "#4F46E5", 14), "グループチャットを作成")
        act_custom = menu.addAction(make_icon("plus", TEXT_MAIN, 14), "オリジナルキャラを作成")
        pos = self.btn_add_menu.mapToGlobal(QPoint(0, self.btn_add_menu.height() + 4))
        chosen = menu.exec(pos)
        if chosen == act_store:
            self._open_world_store()
        elif chosen == act_preset:
            self._import_preset_character()
        elif chosen == act_group:
            self._create_group_dialog()
        elif chosen == act_custom:
            self._quick_create_character()

    def _open_room_menu(self) -> None:
        c = self.state.get("active_character")
        if not c:
            return
        menu = QMenu(self)
        self._populate_character_menu(menu, c, is_active=True)
        pos = self.btn_room_menu.mapToGlobal(QPoint(-140, self.btn_room_menu.height() + 4))
        menu.exec(pos)

    def _show_char_context_menu(self, pos: QPoint) -> None:
        item = self.char_list.itemAt(pos)
        if item is None:
            return
        cid = int(item.data(Qt.ItemDataRole.UserRole))
        c = next((x for x in (self.state.get("characters") or []) if int(x["id"]) == cid), None)
        if not c:
            return
        active_id = (self.state.get("active_character") or {}).get("id")
        menu = QMenu(self)
        self._populate_character_menu(menu, c, is_active=(cid == active_id))
        menu.exec(self.char_list.mapToGlobal(pos))

    def _populate_character_menu(self, menu: QMenu, c: dict[str, Any], *, is_active: bool) -> None:
        cid = int(c["id"])
        is_fav = bool(c.get("is_favorite"))
        is_muted = bool(c.get("is_muted"))

        fav_act = menu.addAction(
            make_icon("star" if is_fav else "star_outline", "#F59E0B", 14),
            "お気に入りから外す" if is_fav else "お気に入りに登録",
        )
        mute_act = menu.addAction(
            make_icon("bell" if is_muted else "mute", TEXT_SUB, 14),
            "通知ミュートを解除" if is_muted else "通知をミュート",
        )
        menu.addSeparator()
        edit_act = menu.addAction(make_icon("settings", TEXT_MAIN, 14), "キャラ・RP設定を編集")
        menu.addSeparator()
        clear_act = menu.addAction(make_icon("trash", "#E11D48", 14), "トーク履歴をリセット")

        fav_act.triggered.connect(lambda: self._toggle_char_flag(cid, "is_favorite", not is_fav))
        mute_act.triggered.connect(lambda: self._toggle_char_flag(cid, "is_muted", not is_muted))
        edit_act.triggered.connect(lambda: self._edit_character_from_menu(cid, is_active))
        clear_act.triggered.connect(lambda: self._clear_history(c))

    def _toggle_char_flag(self, cid: int, field: str, value: bool) -> None:
        try:
            self.rest.patch_character_flags(cid, {field: value})
            for item in self.state.get("characters") or []:
                if int(item["id"]) == cid:
                    item[field] = value
            active = self.state.get("active_character")
            if active and int(active["id"]) == cid:
                active[field] = value
            self._render_characters()
        except Exception as exc:
            QMessageBox.warning(self, "更新エラー", f"設定の更新に失敗しました:\n{exc}")

    def _edit_character_from_menu(self, cid: int, is_active: bool) -> None:
        if not is_active:
            self.open_chat(cid)
        self.open_settings(1)

    # ------------------------------------------------------------------
    # Data Sync & Rendering
    # ------------------------------------------------------------------
    def bootstrap(self) -> None:
        data = self.rest.bootstrap()
        self.state.update(data)
        self._render_characters()
        self._render_header_and_status()
        self._render_remote_status()
        self.history.show_latest(self.state["messages"])

    def _render_remote_status(self) -> None:
        if not hasattr(self, "remote_status_btn"):
            return
        rem = self.state.get("remote") or {}
        eff = (rem.get("effective_remote_url") or "").strip()
        mode = rem.get("tunnel_mode", "")
        if eff:
            if mode == "tailscale":
                label = "外出先OK (Tailscale稼働中)"
            elif mode == "named":
                label = "外出先OK (固定HTTPS稼働中)"
            elif mode == "custom":
                label = "外出先OK (外部URL設定済)"
            else:
                label = "外出先OK (HTTPS稼働中)"
            self.remote_status_btn.setText(label)
            self.remote_status_btn.setIcon(make_icon("globe", "#059669", 14))
            self.remote_status_btn.setToolTip(
                f"外出先URL: {eff}\n自宅LAN: {self._lan_ip_str}:8000\nクリックして接続管理を開く"
            )
            self.remote_status_btn.setStyleSheet(
                "QPushButton { text-align: left; font-size: 11px; color: #065F46; background: #ECFDF5; border: 1px solid #A7F3D0; border-radius: 8px; padding: 5px 9px; font-weight: 700; }"
                "QPushButton:hover { background: #D1FAE5; }"
            )
        else:
            self.remote_status_btn.setText("自宅Wi-Fiのみ (外出先OFF)")
            self.remote_status_btn.setIcon(make_icon("wifi", "#475569", 14))
            self.remote_status_btn.setToolTip(
                f"Android接続先: {self._lan_ip_str}:8000\nクリックして外出先HTTPSトンネルを起動・設定"
            )
            self.remote_status_btn.setStyleSheet(
                f"QPushButton {{ text-align: left; font-size: 11px; color: #475569; background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 5px 9px; font-weight: 700; }}"
                "QPushButton:hover { background: #F1F5F9; }"
            )

    def _render_characters(self) -> None:
        self.char_list.clear()
        active_id = (self.state.get("active_character") or {}).get("id")
        query = (self.char_search.text() if hasattr(self, "char_search") else "").strip().lower()
        for c in self.state.get("characters") or []:
            if self._char_filter == "solo" and c.get("is_group"):
                continue
            if self._char_filter == "group" and not c.get("is_group"):
                continue
            if self._char_filter == "favorite" and not c.get("is_favorite"):
                continue

            last_msg = c.get("last_message") or {}
            preview = (
                "入力中..."
                if c.get("is_typing")
                else (last_msg.get("content") or c.get("subtitle") or "")
            )
            if query and query not in c["name"].lower() and query not in preview.lower():
                continue
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, c["id"])
            item.setSizeHint(QSize(0, 66))
            is_selected = c["id"] == active_id
            row_widget = CharacterListItemWidget(c, selected=is_selected)
            self.char_list.addItem(item)
            self.char_list.setItemWidget(item, row_widget)
            if is_selected:
                self.char_list.setCurrentItem(item)
        # While searching, leave the room to the message results when no chat matches.
        self.char_list.setVisible(not query or self.char_list.count() > 0)

    def _render_header_and_status(self) -> None:
        c = self.state.get("active_character") or {}
        self.header_avatar.set_character(c)
        self.typing_row.set_character(c)
        self.header_name.setText(c.get("name", "OrcaTalk"))
        if c.get("is_group") and c.get("members"):
            m_names = "・".join(m.get("name", "") for m in c["members"])
            self.header_sub.setText(f"グループ · {m_names}")
        else:
            self.header_sub.setText(c.get("subtitle") or c.get("current_mood") or "オンライン")

        st = self.state.get("status") or {}
        sched = st.get("schedule") or {}
        level = sched.get("level", "Medium")
        color_map = {"High": "#10B981", "Medium": "#F59E0B", "Low": "#64748B"}
        self.level_badge.setText(f"{level} ({sched.get('time_str', '--:--')})")
        self.level_badge.setStyleSheet(
            f"background: {color_map.get(level, '#F59E0B')}; color: #FFFFFF; border: none; border-radius: 12px; padding: 2px 10px; font-size: 11px; font-weight: 800;"
        )

        is_boost = bool(st.get("boost_active", False))
        self.btn_boost.setChecked(is_boost)
        self.boost_bar.setVisible(is_boost)
        if is_boost:
            target_name = st.get("boost_character_name") or "全キャラ"
            rem = st.get("boost_remaining_minutes", 0)
            interval = float(st.get("boost_interval_minutes", 1.0))
            iv_label = (
                f"約{int(round(interval * 60))}秒間隔"
                if interval < 1.0
                else f"約{interval:g}分間隔"
            )
            self.boost_status_lbl.setText(
                f"おしゃべりブースト中（対象: {target_name} | 残り {rem}分 | {iv_label}）"
            )

        is_debug = bool((self.state.get("settings") or {}).get("debug_fast_mode", False))
        self.btn_debug_toggle.setChecked(is_debug)
        self.btn_debug_toggle.setIcon(
            make_icon("bolt", "#713F12" if is_debug else "#FFFFFF", 14)
        )
        self.quick_debug_bar.setVisible(is_debug)
        if is_debug:
            self.debug_status_lbl.setText(
                f"高速モードON | {sched.get('slot_label', '-')} ({level}) | クールダウン残:{st.get('cooldown_remaining_minutes', 0)}分 | 未返信:{st.get('proactive_unanswered_count', 0)}"
            )

    def _remove_empty_state(self) -> None:
        if self._empty_state_widget is not None:
            self.timeline_layout.removeWidget(self._empty_state_widget)
            self._empty_state_widget.hide()
            self._empty_state_widget.deleteLater()
            self._empty_state_widget = None

    def _show_empty_state(self, char: Optional[dict[str, Any]]) -> None:
        self._remove_empty_state()
        card = QFrame()
        card.setMaximumWidth(360)
        card.setStyleSheet(
            f"""
            QFrame {{
                background: #FFFFFF;
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 18px;
            }}
            """
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        av = AvatarWidget(size=60, ring_color=ACCENT_BORDER)
        av.set_character(char)
        lay.addWidget(av, alignment=Qt.AlignmentFlag.AlignCenter)

        nm = QLabel((char or {}).get("name", "OrcaTalk"))
        nm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nm.setStyleSheet(
            f"border: none; background: transparent; color: {TEXT_STRONG}; font-size: 16px; font-weight: 800;"
        )
        lay.addWidget(nm)

        sub = QLabel((char or {}).get("subtitle") or "オンライン")
        sub.setWordWrap(True)
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet(
            f"border: none; background: transparent; color: {TEXT_SUB}; font-size: 12px;"
        )
        lay.addWidget(sub)

        hint = QLabel("メッセージを送って会話を始めましょう")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet(
            f"border: none; background: {ACCENT_SOFT}; color: {ACCENT_DARK}; "
            "border-radius: 10px; padding: 6px 12px; margin-top: 6px; font-size: 11.5px; font-weight: 700;"
        )
        lay.addWidget(hint)

        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        w_lay = QHBoxLayout(wrap)
        w_lay.setContentsMargins(0, 36, 0, 24)
        w_lay.addStretch(1)
        w_lay.addWidget(card)
        w_lay.addStretch(1)

        self._empty_state_widget = wrap
        insert_pos = max(1, self.timeline_layout.count() - 1)
        self.timeline_layout.insertWidget(insert_pos, wrap)

    def _clear_timeline(self) -> None:
        self._bubble_widgets.clear()
        self._empty_state_widget = None
        # Keep index 0 (stretch) and last item (typing_row)
        while self.timeline_layout.count() > 2:
            item = self.timeline_layout.takeAt(1)
            if item and item.widget():
                w = item.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _render_all_messages(self, scroll: bool = True) -> None:
        self._clear_timeline()
        c = self.state.get("active_character")
        messages = self.state.get("messages") or []
        if not messages:
            self._show_empty_state(c)
            self._update_scroll_latest_btn()
            return

        prev_date = ""
        prev_msg: Optional[dict[str, Any]] = None
        for msg in messages:
            d_str = (msg.get("created_at") or "")[:10]
            if d_str and d_str != prev_date:
                self._insert_date_divider(d_str)
                prev_date = d_str
            grouped = bool(
                prev_msg
                and msg.get("role") == "assistant"
                and prev_msg.get("role") == "assistant"
                and (prev_msg.get("created_at") or "")[:10] == d_str
                and prev_msg.get("sender_character_id") == msg.get("sender_character_id")
            )
            self._insert_bubble(msg, c, grouped)
            prev_msg = msg
        if scroll:
            self._scroll_to_bottom()

    def _insert_date_divider(self, date_str: str) -> None:
        lbl = QLabel(_format_date_jp(date_str))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(
            "background: rgba(30, 41, 59, 0.08); color: #475569; border-radius: 11px; "
            "padding: 4px 13px; font-size: 11px; font-weight: 700;"
        )
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 10, 0, 5)
        h.addStretch(1)
        h.addWidget(lbl)
        h.addStretch(1)
        insert_pos = max(1, self.timeline_layout.count() - 1)
        self.timeline_layout.insertWidget(insert_pos, wrap)

    def _insert_bubble(
        self, msg: dict[str, Any], char: Optional[dict[str, Any]], grouped: bool
    ) -> None:
        self._remove_empty_state()
        row = MessageBubbleRow(msg, char, grouped=grouped)
        row.save_to_rag_requested.connect(self._save_bubble_to_rag)
        row.speak_requested.connect(self.speech.toggle)
        row.reaction_requested.connect(self.react)
        if self.speech.current_id == row.msg_id:
            row.set_speaking(True)
        row.attachment_open_requested.connect(self._open_attachment_viewer)
        row.attachment_save_requested.connect(self._save_attachment_as)
        self._bubble_widgets[int(msg["id"])] = row
        insert_pos = max(1, self.timeline_layout.count() - 1)
        self.timeline_layout.insertWidget(insert_pos, row)

    def _mark_speaking(self, msg_id: int) -> None:
        for row_id, row in self._bubble_widgets.items():
            row.set_speaking(row_id == msg_id)

    def _open_attachment_viewer(self, att: dict[str, Any]) -> None:
        att_id = str(att.get("id") or "")
        if not att_id:
            return
        try:
            data = self.rest.get_attachment(att_id)
        except Exception as exc:
            QMessageBox.warning(self, "読み込みエラー", f"添付ファイルの取得に失敗しました:\n{exc}")
            return

        dlg = QDialog(self)
        filename = str(data.get("filename") or att.get("filename") or "memo.md")
        content = str(data.get("content") or "")
        ext = str(data.get("ext") or Path(filename).suffix).lower()
        dlg.setWindowTitle(filename)
        dlg.resize(680, 540)
        dlg.setStyleSheet(DIALOG_COMMON_QSS)

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        hdr = QHBoxLayout()
        title_lbl = QLabel(f"{filename}  ({int(data.get('size_bytes') or 0)} bytes)")
        title_lbl.setStyleSheet(f"font-weight: 800; font-size: 13.5px; color: {TEXT_STRONG};")
        hdr.addWidget(title_lbl, stretch=1)
        lay.addLayout(hdr)

        viewer = QTextBrowser()
        viewer.setReadOnly(True)
        viewer.setOpenExternalLinks(False)
        if ext == ".md":
            viewer.setMarkdown(content)
            viewer.setStyleSheet(
                f"font-size: 13px; padding: 12px; background: #FFFFFF; border: 1px solid {BORDER_INPUT}; border-radius: 10px;"
            )
        else:
            viewer.setPlainText(content)
            viewer.setStyleSheet(
                f"font-family: Consolas, 'MS Gothic', monospace; font-size: 13px; padding: 12px; background: #FFFFFF; border: 1px solid {BORDER_INPUT}; border-radius: 10px;"
            )
        lay.addWidget(viewer, stretch=1)

        btns = QHBoxLayout()
        copy_btn = QPushButton("コピー")
        copy_btn.setIcon(make_icon("copy", TEXT_MAIN, 14))
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(content))
        save_btn = QPushButton("名前を付けて保存")
        save_btn.setIcon(make_icon("download", "#FFFFFF", 14))
        set_button_role(save_btn, "primary")
        save_btn.clicked.connect(lambda: self._write_attachment_file_dialog(filename, content))
        close_btn = QPushButton("閉じる")
        close_btn.clicked.connect(dlg.accept)
        btns.addWidget(copy_btn)
        btns.addWidget(save_btn)
        btns.addStretch(1)
        btns.addWidget(close_btn)
        lay.addLayout(btns)
        dlg.exec()

    def _save_attachment_as(self, att: dict[str, Any]) -> None:
        att_id = str(att.get("id") or "")
        if not att_id:
            return
        try:
            data = self.rest.get_attachment(att_id)
        except Exception as exc:
            QMessageBox.warning(self, "読み込みエラー", f"添付ファイルの取得に失敗しました:\n{exc}")
            return
        filename = str(data.get("filename") or att.get("filename") or "memo.md")
        content = str(data.get("content") or "")
        self._write_attachment_file_dialog(filename, content)

    def _write_attachment_file_dialog(self, default_name: str, content: str) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "添付ファイルを保存",
            default_name,
            "Markdown (*.md);;Text (*.txt);;All Files (*.*)",
        )
        if not path_str:
            return
        try:
            Path(path_str).write_text(content, encoding="utf-8")
            QMessageBox.information(self, "保存完了", f"保存しました:\n{path_str}")
        except Exception as exc:
            QMessageBox.warning(self, "保存エラー", f"保存に失敗しました:\n{exc}")

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            20,
            lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            ),
        )

    # ------------------------------------------------------------------
    # WebSocket & User Actions
    # ------------------------------------------------------------------
    def _on_ws_connected(self, connected: bool) -> None:
        self.ws_badge.setStyleSheet(
            f"color: {'#4ADE80' if connected else '#FCA5A5'}; font-size: 10px; background: transparent; border: none;"
        )

    def _on_ws_event(self, data: dict[str, Any]) -> None:
        ev_type = data.get("type")
        active_id = (self.state.get("active_character") or {}).get("id")

        if ev_type == "init_state":
            self._apply_status(data.get("status"))
            if data.get("remote"):
                self.state["remote"] = data["remote"]
                self._render_remote_status()
            if data.get("debug_logs"):
                self.state["debug_logs"] = data["debug_logs"]
            epoch, self._data_epoch = self._data_epoch, data.get("data_epoch")
            if epoch is not None and epoch != self._data_epoch:
                try:
                    self.bootstrap()  # a backup was restored: nothing here is current any more
                except Exception as exc:
                    self._show_error_banner(str(exc))
            else:
                self._resync_after_connect()

        elif ev_type == "remote_updated":
            if data.get("remote"):
                self.state["remote"] = data["remote"]
                self._render_remote_status()

        elif ev_type == "message" and data.get("message"):
            msg = data["message"]
            cid = int(msg.get("character_id", 0))
            target_char = next(
                (c for c in (self.state.get("characters") or []) if int(c["id"]) == cid),
                None,
            )
            if target_char is not None:
                target_char["last_message"] = {
                    "id": msg["id"],
                    "role": msg.get("role"),
                    "content": msg.get("content", ""),
                    "created_at": msg.get("created_at", ""),
                    "sender_character_id": msg.get("sender_character_id"),
                    "sender_name": msg.get("sender_name", ""),
                }
                if msg.get("role") == "assistant":
                    target_char["unread_count"] = int(
                        data.get("unread_count", int(target_char.get("unread_count") or 0) + 1)
                    )
                chars = self.state.get("characters") or []
                chars.sort(
                    key=lambda item: (
                        1 if item.get("last_message") else 0,
                        (item.get("last_message") or {}).get("created_at", ""),
                        -int(item["id"]),
                    ),
                    reverse=True,
                )
                self._render_characters()

            if cid == active_id:
                msg_id = int(msg["id"])
                if self.history.viewing_past:
                    self.history.count_missed(msg)
                elif msg_id not in self._bubble_widgets:
                    msgs = self.state.setdefault("messages", [])
                    prev_msg = msgs[-1] if msgs else None
                    cur_date = (msg.get("created_at") or "")[:10]
                    prev_date = (prev_msg.get("created_at") or "")[:10] if prev_msg else ""
                    if cur_date and cur_date != prev_date:
                        self._insert_date_divider(cur_date)

                    grouped = bool(
                        prev_msg
                        and msg.get("role") == "assistant"
                        and prev_msg.get("role") == "assistant"
                        and prev_date == cur_date
                        and prev_msg.get("sender_character_id") == msg.get("sender_character_id")
                    )
                    msgs.append(msg)
                    self._insert_bubble(msg, self.state.get("active_character"), grouped)
                    self._scroll_to_bottom()
                self._mark_active_seen()

            if msg.get("role") == "assistant":
                is_muted = bool((target_char or {}).get("is_muted", False))
                if not is_muted:
                    if self._sound_enabled:
                        _play_native_chime()
                    if cid != active_id or not self.isActiveWindow() or self.isMinimized():
                        char_name = (target_char or {}).get("name", "OrcaTalk")
                        body_txt = (
                            f"{msg['sender_name']}: {msg['content']}"
                            if msg.get("sender_name")
                            else msg["content"]
                        )
                        self.tray.showMessage(char_name, body_txt, self._app_icon, 4000)

        elif ev_type == "character_seen":
            cid = int(data.get("character_id", 0))
            for c in self.state.get("characters") or []:
                if int(c["id"]) == cid:
                    c["unread_count"] = 0
            self._render_characters()

        elif ev_type == "characters_updated":
            try:
                chars = data.get("characters")
                if not isinstance(chars, list):
                    chars = self.rest.list_characters()["characters"]
                self._apply_character_list(chars)
            except Exception:
                pass

        elif ev_type == "reaction_updated":
            self._show_reactions(int(data["message_id"]), data.get("reactions") or [])

        elif ev_type == "read":
            if data.get("character_id") == active_id:
                for mid in data.get("message_ids") or []:
                    widget = self._bubble_widgets.get(int(mid))
                    if widget:
                        widget.set_read(True)

        elif ev_type == "typing":
            cid = int(data.get("character_id", 0))
            is_typing = bool(data.get("status"))
            for c in self.state.get("characters") or []:
                if int(c["id"]) == cid:
                    c["is_typing"] = is_typing
            self._render_characters()
            if cid == active_id:
                if is_typing:
                    sender_cid = data.get("sender_character_id")
                    speaker = (
                        next(
                            (
                                c
                                for c in (self.state.get("characters") or [])
                                if int(c["id"]) == int(sender_cid)
                            ),
                            None,
                        )
                        if sender_cid is not None
                        else None
                    )
                    if not self.history.viewing_past:
                        self.typing_row.set_speaker(speaker, self.state.get("active_character"))
                        self.typing_row.start()
                        self._scroll_to_bottom()
                else:
                    self.typing_row.stop()

        elif ev_type == "settings_updated":
            self.state["settings"] = data.get("settings") or self.state["settings"]
            self._apply_status(data.get("status"))

        elif ev_type == "schedules_updated":
            self.state["schedules"] = data.get("schedules") or self.state["schedules"]
            self._apply_status(data.get("status"))

        elif ev_type == "history_cleared":
            if data.get("character_id") == active_id:
                self.typing_row.stop()
                self.history.show_latest([])

        elif ev_type == "debug_log" and data.get("entry"):
            logs = self.state.setdefault("debug_logs", [])
            logs.append(data["entry"])
            if len(logs) > 100:
                logs.pop(0)
            if self._settings_dialog and self._settings_dialog.isVisible():
                self._settings_dialog._populate_debug_tab()

        elif ev_type == "error":
            err_cid = data.get("character_id")
            if err_cid is None or int(err_cid) == active_id:
                self.typing_row.stop()
            self._show_error_banner(str(data.get("message") or "").strip())

        self.hub_event.emit(data)

    def _apply_status(self, status: Optional[dict[str, Any]]) -> None:
        """Apply a live status event, which describes the hub's active character."""
        if status:
            active_id = (self.state.get("active_character") or {}).get("id")
            if status.get("character_id") != active_id:
                # Another device has a different chat open: take only the shared fields.
                shared = {
                    k: v
                    for k, v in status.items()
                    if k in ("schedule", "debug_fast_mode", "generation_queue")
                    or k.startswith("boost_")
                }
                status = {**(self.state.get("status") or {}), **shared}
            self.state["status"] = status
        self._render_header_and_status()

    def _apply_character_list(self, characters: list[dict[str, Any]]) -> None:
        active_id = (self.state.get("active_character") or {}).get("id")
        current = next((c for c in characters if c.get("id") == active_id), None)
        if current is None:
            self.bootstrap()  # the open character was deleted elsewhere
            return
        self.state["characters"] = characters
        self.state["active_character"] = current
        self._render_characters()
        self._render_header_and_status()

    def _resync_after_connect(self) -> None:
        """Fetch what was missed while the WebSocket was down."""
        try:
            self._apply_character_list(self.rest.list_characters()["characters"])
            cid = int(self.state["active_character"]["id"])
            messages = self.rest.get_messages(cid)["messages"]
        except Exception:
            return

        def signature(items: list[dict[str, Any]]) -> list[tuple[int, bool]]:
            return [(int(m["id"]), bool(m.get("is_read"))) for m in items]

        # Older pages may be loaded on top of the latest one, so compare only the end.
        shown = self.state.get("messages") or []
        tail = shown[-len(messages) :] if messages else shown
        if not self.history.viewing_past and signature(messages) != signature(tail):
            self.history.show_latest(messages)
        self._refresh_status_only()
        self._mark_active_seen()

    def _mark_active_seen(self) -> None:
        """Mark the open chat as read, but only while the user can actually see it.

        The hub tells the user's phone to dismiss its notification, so doing this from
        the system tray would silently swallow messages.
        """
        if not self.isActiveWindow() or self.isMinimized() or self.history.viewing_past:
            return
        active_id = (self.state.get("active_character") or {}).get("id")
        summary = next(
            (c for c in (self.state.get("characters") or []) if c.get("id") == active_id), None
        )
        if summary is None or not int(summary.get("unread_count") or 0):
            return
        summary["unread_count"] = 0
        self._render_characters()
        try:
            self.rest.mark_character_seen(int(active_id))
        except Exception:
            pass

    def changeEvent(self, event: Any) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and hasattr(self, "_llm_timer"):
            self._mark_active_seen()

    def _show_error_banner(self, message: str) -> None:
        clean_msg = (message or "").strip() or "通信エラーが発生しました"
        self.error_status_lbl.setText(f"⚠ {clean_msg}")
        self.error_bar.show()
        self._error_hide_timer.start()
        if (
            not self.isVisible()
            and self.tray.isVisible()
            and (time.monotonic() - self._last_error_tray_ts) >= 30.0
        ):
            self._last_error_tray_ts = time.monotonic()
            self.tray.showMessage("通信エラー", clean_msg, self._app_icon, 5000)

    def send_current_message(self) -> None:
        text = self.input_edit.toPlainText().strip()
        c = self.state.get("active_character")
        if not text or not c:
            return
        self.input_edit.clear()
        if self.history.viewing_past:
            self.history.go_to_latest()
        cid = int(c["id"])
        if self.ws_worker and self.ws_worker.send_chat_message(cid, text):
            return
        try:
            self.rest.send_message(cid, text)
        except Exception as exc:
            self.input_edit.setPlainText(text)
            self._show_error_banner(f"送信できませんでした: {exc}")

    def send_stamp(self, stamp: str) -> None:
        c = self.state.get("active_character")
        if not c:
            return
        if self.history.viewing_past:
            self.history.go_to_latest()
        try:
            self.rest.send_stamp(int(c["id"]), stamp)
        except Exception as exc:
            self._show_error_banner(f"送信できませんでした: {exc}")

    def react(self, message_id: int, emoji: str) -> None:
        try:
            self._show_reactions(message_id, self.rest.react(message_id, emoji)["reactions"])
        except Exception as exc:
            self._show_error_banner(f"リアクションできませんでした: {exc}")

    def _show_reactions(self, message_id: int, reactions: list[dict[str, Any]]) -> None:
        for m in self.state.get("messages") or []:
            if m["id"] == message_id:
                m["reactions"] = reactions
        row = self._bubble_widgets.get(message_id)
        if row is not None:
            row.set_reactions(reactions)

    def _on_character_clicked(self, item: QListWidgetItem) -> None:
        cid = int(item.data(Qt.ItemDataRole.UserRole))
        if cid != (self.state.get("active_character") or {}).get("id"):
            self.open_chat(cid)

    def open_chat(self, cid: int) -> None:
        self.speech.stop()
        res = self.rest.activate_character(cid)
        self.state["active_character"] = res["character"]
        self.state["lore"] = res["lore"]
        self.state["status"] = res["status"]
        for c in self.state.get("characters") or []:
            if int(c["id"]) == cid:
                c["unread_count"] = 0
        self.typing_row.stop()
        self._render_characters()
        self._render_header_and_status()
        self.history.show_latest(res["messages"])
        if (res.get("status") or {}).get("typing"):
            self.typing_row.set_speaker(None, res["character"])
            self.typing_row.start()
            self._scroll_to_bottom()

    def _import_preset_character(self) -> None:
        presets = self.rest.list_presets().get("presets") or []
        if not presets:
            return
        items = [f"{p['name']} — {p['subtitle']}" for p in presets]
        choice, ok = QInputDialog.getItem(
            self, "プリセットキャラ追加", "追加するキャラクターを選択:", items, 0, False
        )
        if not ok or choice not in items:
            return
        idx = items.index(choice)
        self.rest.import_preset(idx)
        self.bootstrap()

    def _create_group_dialog(self) -> None:
        solo_chars = [
            c for c in (self.state.get("characters") or []) if not c.get("is_group")
        ]
        if len(solo_chars) < 2:
            QMessageBox.information(self, "グループ作成", "グループを作成するには2人以上のキャラクターが必要です。")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("新しいグループチャットを作成")
        dlg.setMinimumWidth(410)
        dlg.setStyleSheet(DIALOG_COMMON_QSS)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)

        name_ed = QLineEdit()
        name_ed.setPlaceholderText("例: 週末キャンプ会議 / カフェ夜番チーム")
        scen_ed = QLineEdit()
        scen_ed.setPlaceholderText("例: 仕事終わりのグループチャット")
        form.addRow("グループ名:", name_ed)
        form.addRow("シチュエーション:", scen_ed)
        lay.addLayout(form)

        lay.addWidget(QLabel("参加メンバーを選択（2人以上）:"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(220)
        scroll.setStyleSheet(
            f"QScrollArea {{ background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; }}"
        )
        inner = QWidget()
        inner.setStyleSheet("background: #FFFFFF;")
        in_lay = QVBoxLayout(inner)
        in_lay.setContentsMargins(10, 8, 10, 8)
        in_lay.setSpacing(6)
        checks: list[tuple[int, QCheckBox]] = []
        for c in solo_chars:
            cb = QCheckBox(f"{c['name']} ({c.get('group_tag', '')})")
            in_lay.addWidget(cb)
            checks.append((int(c["id"]), cb))
        scroll.setWidget(inner)
        lay.addWidget(scroll)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("キャンセル")
        cancel_btn.clicked.connect(dlg.reject)
        ok_btn = QPushButton("グループ作成")
        set_button_role(ok_btn, "primary")

        def on_create() -> None:
            gname = name_ed.text().strip()
            selected_ids = [cid for cid, cb in checks if cb.isChecked()]
            if not gname:
                QMessageBox.warning(dlg, "入力エラー", "グループ名を入力してください。")
                return
            if len(selected_ids) < 2:
                QMessageBox.warning(dlg, "選択エラー", "メンバーを2人以上選択してください。")
                return
            self.rest.create_group(
                {
                    "name": gname,
                    "current_scenario": scen_ed.text().strip() or "グループチャット",
                    "member_ids": selected_ids,
                    "activate": True,
                }
            )
            dlg.accept()
            self.bootstrap()

        ok_btn.clicked.connect(on_create)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        lay.addLayout(btn_row)
        dlg.exec()

    def _quick_create_character(self) -> None:
        name, ok = QInputDialog.getText(self, "新規キャラクター", "名前を入力:")
        if not ok or not name.strip():
            return
        self.rest.create_character(
            {
                "name": name.strip(),
                "subtitle": "よろしくね！",
                "user_name": "あなた",
                "persona": f"{name.strip()}として親しみやすいチャット口調で自然に会話する。",
                "activate": True,
            }
        )
        self.bootstrap()

    def _clear_history(self, target: Optional[dict[str, Any]] = None) -> None:
        c = target or self.state.get("active_character") or {}
        if not c or not c.get("id"):
            return
        if QMessageBox.question(self, "確認", f"「{c.get('name')}」の履歴を削除しますか？") != QMessageBox.StandardButton.Yes:
            return
        self.rest.clear_messages(int(c["id"]))

    def _save_bubble_to_rag(self, msg: dict[str, Any]) -> None:
        c = self.state.get("active_character") or {}
        title, ok = QInputDialog.getText(
            self, "RAG記憶に保存", "タイトル:", text=f"{c.get('name', '')}との会話メモ"
        )
        if not ok or not title.strip():
            return
        kw, _ = QInputDialog.getText(self, "RAG記憶に保存", "検索キーワード（カンマ区切り）:")
        self.rest.create_lore(
            {
                "character_id": int(c["id"]),
                "title": title.strip(),
                "category": "会話の記憶",
                "keywords": kw.strip(),
                "content": msg["content"],
                "priority": 6,
                "always_include": False,
                "enabled": True,
            }
        )
        self.state["lore"] = self.rest.list_lore(int(c["id"]))["lore"]
        QMessageBox.information(self, "保存完了", "背景知識(RAG)に保存しました。")

    def _toggle_debug_mode(self) -> None:
        next_val = self.btn_debug_toggle.isChecked()
        res = self.rest.update_settings({"debug_fast_mode": next_val})
        self.state["settings"] = res["settings"]
        self.state["status"] = res["status"]
        self._render_header_and_status()

    def _open_boost_dialog(self) -> None:
        st = self.state.get("status") or {}
        self.btn_boost.setChecked(bool(st.get("boost_active", False)))

        dlg = QDialog(self)
        dlg.setWindowTitle("おしゃべりブーストモード")
        dlg.setMinimumWidth(390)
        dlg.setStyleSheet(DIALOG_COMMON_QSS)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)
        form = QFormLayout()
        form.setSpacing(9)

        c = self.state.get("active_character") or {}
        target_cb = QComboBox()
        target_cb.addItem("全キャラ（いろんなキャラが交代で話しかける）", None)
        target_cb.addItem(f"現在のキャラだけ ({c.get('name', '選択中')})", int(c["id"]) if c else None)

        dur_spin = QSpinBox()
        dur_spin.setRange(1, 720)
        dur_spin.setValue(30)
        dur_spin.setSuffix(" 分")

        quick_row = QHBoxLayout()
        for mins in (15, 30, 60, 120):
            b = QPushButton(f"{mins}分")
            b.clicked.connect(lambda _=False, m=mins: dur_spin.setValue(m))
            quick_row.addWidget(b)

        pace_cb = QComboBox()
        pace_cb.addItem("にぎやか（約30秒間隔）", 0.5)
        pace_cb.addItem("ハイペース（約1分間隔・おすすめ）", 1.0)
        pace_cb.addItem("標準（約2分間隔）", 2.0)
        pace_cb.addItem("ゆったり（約3分間隔）", 3.0)
        pace_cb.setCurrentIndex(1)

        fire_cb = QCheckBox("開始直後にすぐ1通目を話しかけさせる")
        fire_cb.setChecked(True)

        form.addRow("対象:", target_cb)
        form.addRow("継続時間:", dur_spin)
        form.addRow("クイック選択:", quick_row)
        form.addRow("話しかけペース:", pace_cb)
        form.addRow(fire_cb)
        lay.addLayout(form)

        btn_row = QHBoxLayout()
        if st.get("boost_active"):
            stop_btn = QPushButton("現在のブーストを停止")
            set_button_role(stop_btn, "danger")
            stop_btn.clicked.connect(lambda: (self._stop_boost(), dlg.accept()))
            btn_row.addWidget(stop_btn)
        btn_row.addStretch(1)
        start_btn = QPushButton("ブースト開始")
        start_btn.setIcon(make_icon("flame", "#FFFFFF", 14))
        set_button_role(start_btn, "primary")

        def on_start() -> None:
            res = self.rest.start_boost(
                duration_minutes=dur_spin.value(),
                character_id=target_cb.currentData(),
                interval_minutes=float(pace_cb.currentData()),
                fire_immediately=fire_cb.isChecked(),
            )
            self.state["settings"] = res["settings"]
            self.state["status"] = res["status"]
            self._render_header_and_status()
            dlg.accept()

        start_btn.clicked.connect(on_start)
        btn_row.addWidget(start_btn)
        lay.addLayout(btn_row)
        dlg.exec()

    def _stop_boost(self) -> None:
        res = self.rest.stop_boost()
        self.state["settings"] = res["settings"]
        self.state["status"] = res["status"]
        self._render_header_and_status()

    def _toggle_sound(self) -> None:
        self._sound_enabled = not self._sound_enabled
        self.btn_sound.setIcon(
            make_icon("bell" if self._sound_enabled else "bell_off", "#FFFFFF", 16)
        )

    def _trigger_proactive(self, mode: str) -> None:
        c = self.state.get("active_character") or {}
        cid = int(c["id"]) if c else None

        def worker() -> None:
            try:
                self.rest.trigger_proactive(cid, mode)
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _refresh_status_only(self) -> None:
        c = self.state.get("active_character")
        if not c:
            return
        try:
            res = self.rest.get_status(int(c["id"]))
            self.state["status"] = res["status"]
            self._render_header_and_status()
        except Exception:
            pass

    def _open_pairing_dialog(self) -> None:
        dlg = PairingDialog(self.rest, self.state, parent=self)
        dlg.exec()
        try:
            self.state["remote"] = self.rest.get_remote_status().get("remote") or {}
            self._render_remote_status()
        except Exception:
            pass

    def open_settings(self, tab_index: int = 0) -> None:
        if self._settings_dialog is None:
            self._settings_dialog = SettingsDialog(
                self.rest, self.state, initial_tab=tab_index, parent=self
            )
            self._settings_dialog.state_changed.connect(self._on_dialog_state_changed)
            self._settings_dialog.proactive_requested.connect(self._trigger_proactive)
        else:
            self._settings_dialog.refresh_from_state()
            self._settings_dialog.tabs.setCurrentIndex(tab_index)
        self._settings_dialog.show()
        self._settings_dialog.raise_()

    def _poll_llm_status(self) -> None:
        if self._llm_runner is None or self._llm_poll_busy:
            return
        self._llm_poll_busy = True

        def worker() -> None:
            try:
                info = self._llm_runner.get_status()
            except Exception as exc:
                info = {"state": "error", "error": str(exc)}
            finally:
                self._llm_poll_busy = False
            try:
                self._llm_status_signal.emit(info)
            except RuntimeError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_llm_status(self, info: dict[str, Any]) -> None:
        st = info.get("state", "stopped")
        if st == "ready":
            self.llm_status_lbl.setText("🟢 AIエンジン準備完了")
            self.llm_status_lbl.setStyleSheet(
                "font-size: 11px; color: #166534; background: #DCFCE7; border: 1px solid #86EFAC; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
            )
            self._llm_timer.setInterval(15000)
        elif st == "starting":
            self.llm_status_lbl.setText("⏳ AIモデル起動中…（そのまま閲覧OK）")
            self.llm_status_lbl.setStyleSheet(
                "font-size: 11px; color: #92400E; background: #FEF3C7; border: 1px solid #FDE68A; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
            )
            self._llm_timer.setInterval(2500)
        elif st == "error":
            self.llm_status_lbl.setText("🔴 AI起動エラー（data/llama_server.log確認）")
            self.llm_status_lbl.setStyleSheet(
                "font-size: 11px; color: #991B1B; background: #FEE2E2; border: 1px solid #FCA5A5; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
            )
            self._llm_timer.setInterval(15000)
        else:
            self.llm_status_lbl.setText("⚪ AI未起動（設定を確認）")
            self.llm_status_lbl.setStyleSheet(
                f"font-size: 11px; color: #475569; background: #FFFFFF; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px; padding: 5px 9px; font-weight: 700;"
            )
            self._llm_timer.setInterval(10000)

    def _on_dialog_state_changed(self) -> None:
        self._render_characters()
        self._render_header_and_status()
        self._render_all_messages(scroll=not self.history.viewing_past)

    def closeEvent(self, event: Any) -> None:
        if (
            self._minimize_to_tray
            and not self._force_quit
            and QSystemTrayIcon.isSystemTrayAvailable()
        ):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "OrcaTalk はバックグラウンドで常駐中",
                    "画面を閉じてもスマホ接続・AI・自動話しかけは稼働を続けます。完全終了はタスクトレイを右クリックしてください。",
                    self._app_icon,
                    4000,
                )
            return

        self._status_timer.stop()
        self._llm_timer.stop()
        self._error_hide_timer.stop()
        if self.ws_worker is not None:
            self.ws_worker.stop()
        self.rest.close()
        self.tray.hide()
        super().closeEvent(event)
