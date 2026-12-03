"""Shared OrcaTalk desktop color palette, QSS stylesheets, and theme helpers."""

from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QPushButton

# OrcaTalk Design Tokens
MOMO_PINK = "#FB8FA4"
MOMO_PINK_DARK = "#F26D89"
MOMO_PINK_HOVER = "#EB5B79"
MOMO_PINK_SOFT = "#FFF1F4"
MOMO_PINK_BORDER = "#FBC5D0"
MOMO_ROSE_BADGE = "#F43F5E"

SENSEI_BLUE_START = "#4E92F8"
SENSEI_BLUE_END = "#3B82F6"

CHAT_CANVAS = "#EEF2F7"
SIDEBAR_BG = "#FFFFFF"
SURFACE_MUTED = "#F8FAFC"
BORDER_SUBTLE = "#E2E8F0"
BORDER_INPUT = "#CBD5E1"

TEXT_MAIN = "#1E293B"
TEXT_STRONG = "#0F172A"
TEXT_SUB = "#64748B"
TEXT_MUTED = "#94A3B8"

SUCCESS_GREEN = "#10B981"
SUCCESS_DARK = "#059669"
SUCCESS_SOFT = "#ECFDF5"
DANGER_RED = "#E11D48"
DANGER_SOFT = "#FFF1F2"

SLIM_SCROLLBAR_QSS = """
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 1px 2px 1px;
}
QScrollBar::handle:vertical {
    background: rgba(100, 116, 139, 0.28);
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(100, 116, 139, 0.50);
}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
    border: none;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 1px 2px 1px 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(100, 116, 139, 0.28);
    border-radius: 4px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background: rgba(100, 116, 139, 0.50);
}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal,
QScrollBar::sub-page:horizontal {
    background: transparent;
    width: 0px;
    border: none;
}
"""

MENU_QSS = """
QMenu {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 10px;
    padding: 5px;
    color: #1E293B;
    font-size: 12.5px;
    font-weight: 600;
}
QMenu::item {
    padding: 7px 14px;
    border-radius: 7px;
    margin: 1px 2px;
}
QMenu::item:selected {
    background: #FFF1F4;
    color: #E11D48;
}
QMenu::separator {
    height: 1px;
    background: #E2E8F0;
    margin: 4px 8px;
}
"""

DIALOG_COMMON_QSS = (
    SLIM_SCROLLBAR_QSS
    + MENU_QSS
    + """
QDialog {
    background: #F8FAFC;
    color: #1E293B;
}
QScrollArea {
    background: #F8FAFC;
    border: none;
}
QTabWidget::pane {
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    background: #F8FAFC;
    top: -1px;
}
QTabBar::tab {
    background: #E2E8F0;
    color: #475569;
    padding: 8px 15px;
    margin-right: 5px;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    font-size: 12.5px;
    font-weight: 700;
    border: 1px solid transparent;
}
QTabBar::tab:hover:!selected {
    background: #EDF2F7;
    color: #1E293B;
}
QTabBar::tab:selected {
    background: #FFFFFF;
    color: #F26D89;
    border: 1px solid #E2E8F0;
    border-bottom: 2px solid #F26D89;
}
QGroupBox {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    margin-top: 6px;
    padding: 34px 14px 14px 14px;
    font-weight: 700;
    color: #0F172A;
}
QGroupBox::title {
    subcontrol-origin: padding;
    subcontrol-position: top left;
    left: 14px;
    top: 10px;
    padding: 0px 2px;
    color: #0F172A;
    font-size: 13px;
    font-weight: 800;
    background: transparent;
}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #FFFFFF;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    padding: 6px 10px;
    color: #1E293B;
    font-size: 12.5px;
    selection-background-color: #FBC5D0;
    selection-color: #0F172A;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1.5px solid #FB8FA4;
    background: #FFFFFF;
}
QListWidget {
    background: #FFFFFF;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 4px;
    color: #1E293B;
    outline: none;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}
QListWidget::item:selected {
    background: #FFF1F4;
    color: #E11D48;
}
QCheckBox {
    spacing: 8px;
    color: #1E293B;
    font-size: 12.5px;
}
QPushButton {
    border: 1px solid #CBD5E1;
    background: #FFFFFF;
    color: #1E293B;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 12.5px;
    font-weight: 700;
}
QPushButton:hover {
    background: #F1F5F9;
    border-color: #94A3B8;
}
QPushButton:disabled {
    background: #F1F5F9;
    color: #94A3B8;
    border-color: #E2E8F0;
}
QPushButton[btnRole="primary"],
QPushButton[primary="true"] {
    background: #F26D89;
    color: #FFFFFF;
    border: 1px solid #E55A78;
}
QPushButton[btnRole="primary"]:hover,
QPushButton[primary="true"]:hover {
    background: #EB5B79;
    border-color: #DC4B69;
}
QPushButton[btnRole="primary"]:disabled,
QPushButton[primary="true"]:disabled {
    background: #FBC5D0;
    color: #FFFFFF;
    border-color: #FBC5D0;
}
QPushButton[btnRole="success"] {
    background: #059669;
    color: #FFFFFF;
    border: 1px solid #047857;
}
QPushButton[btnRole="success"]:hover {
    background: #047857;
}
QPushButton[btnRole="success"]:disabled {
    background: #A7F3D0;
    color: #FFFFFF;
    border-color: #A7F3D0;
}
QPushButton[btnRole="danger"] {
    background: #FFF1F2;
    color: #E11D48;
    border: 1px solid #FECDD3;
}
QPushButton[btnRole="danger"]:hover {
    background: #FFE4E6;
    border-color: #FDA4AF;
}
QPushButton[btnRole="secondary"] {
    background: #F8FAFC;
    color: #334155;
    border: 1px solid #CBD5E1;
}
QPushButton[btnRole="secondary"]:hover {
    background: #F1F5F9;
}
"""
)


def set_button_role(button: QPushButton, role: str) -> None:
    """Assign semantic btnRole property and re-polish widget reliably."""
    button.setProperty("btnRole", role)
    button.setProperty("primary", role in ("primary", "success"))
    style = button.style()
    if style is not None:
        style.unpolish(button)
        style.polish(button)
    button.update()


def apply_app_theme(app: QApplication) -> None:
    """Configure Qt Fusion style and crisp Japanese UI font."""
    app.setStyle("Fusion")
    available = set(QFontDatabase.families())
    for fam in ("Yu Gothic UI", "Meiryo UI", "Yu Gothic", "Meiryo"):
        if fam in available:
            font = QFont(fam, 9)
            font.setPointSizeF(9.5)
            app.setFont(font)
            break
