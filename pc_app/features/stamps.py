"""Stamp pictures, the stamp picker and the row of reactions below a bubble."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable

from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QMenu, QPushButton, QWidget, QWidgetAction

from backend.stamps import REACTIONS, STAMPS, USER_REACTOR, stamp_path
from pc_app.theme import ACCENT, ACCENT_SOFT, BORDER_SUBTLE, TEXT_MAIN

_COLUMNS = 4


@lru_cache(maxsize=64)
def stamp_pixmap(stamp_id: str, size: int) -> QPixmap:
    """The stamp at twice its size, so it stays sharp on dense screens."""
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(stamp_path(stamp_id))).render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pix.setDevicePixelRatio(2)
    return pix


def stamp_menu(parent: QWidget, on_pick: Callable[[str], None]) -> QMenu:
    menu = QMenu(parent)
    panel = QWidget()
    grid = QGridLayout(panel)
    grid.setContentsMargins(6, 6, 6, 6)
    grid.setSpacing(2)
    for i, (stamp_id, label) in enumerate(STAMPS.items()):
        btn = QPushButton()
        btn.setIcon(QIcon(stamp_pixmap(stamp_id, 72)))
        btn.setIconSize(QSize(72, 72))
        btn.setFixedSize(80, 80)
        btn.setToolTip(label)
        btn.setAccessibleName(f"スタンプ：{label}")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton { border: none; border-radius: 12px; background: transparent; }"
            f"QPushButton:hover, QPushButton:focus {{ background: {ACCENT_SOFT}; }}"
        )

        def pick(_checked: bool = False, chosen: str = stamp_id) -> None:
            menu.close()
            on_pick(chosen)

        btn.clicked.connect(pick)
        grid.addWidget(btn, i // _COLUMNS, i % _COLUMNS)
    action = QWidgetAction(menu)
    action.setDefaultWidget(panel)
    menu.addAction(action)
    return menu


def open_above(menu: QMenu, button: QWidget) -> None:
    height = menu.sizeHint().height()
    menu.popup(button.mapToGlobal(QPoint(0, -height - 6)))


def reaction_menu(parent: QWidget, on_pick: Callable[[str], None]) -> QMenu:
    menu = QMenu(parent)
    for emoji in REACTIONS:
        menu.addAction(emoji, lambda e=emoji: on_pick(e))
    return menu


def own_reaction(message: dict[str, Any]) -> str:
    reactions = message.get("reactions") or []
    return next((r["emoji"] for r in reactions if r["reactor_id"] == USER_REACTOR), "")


class ReactionBar(QWidget):
    """One chip per emoji. The user's own reaction can be clicked away."""

    def __init__(self, message: dict[str, Any], on_pick: Callable[[str], None]) -> None:
        super().__init__()
        self._message, self._on_pick = message, on_pick
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(2, 0, 2, 0)
        self._row.setSpacing(4)
        self.chips: list[QPushButton] = []
        self.refresh()

    def refresh(self) -> None:
        for chip in self.chips:
            self._row.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.chips = []
        people: dict[str, list[dict[str, Any]]] = {}
        for r in self._message.get("reactions") or []:
            people.setdefault(r["emoji"], []).append(r)
        for emoji, who in people.items():
            mine = any(r["reactor_id"] == USER_REACTOR for r in who)
            names = "、".join("あなた" if r["reactor_id"] == USER_REACTOR else r.get("name") or "？" for r in who)
            chip = QPushButton(f"{emoji} {len(who)}" if len(who) > 1 else emoji)
            chip.setFixedHeight(24)  # Qt drops the round corners when they do not fit
            chip.setToolTip(names)
            chip.setAccessibleName(f"{emoji} {names}")
            chip.setStyleSheet(
                f"QPushButton {{ border: 1px solid {ACCENT if mine else BORDER_SUBTLE}; border-radius: 11px; "
                f"background: {ACCENT_SOFT if mine else '#FFFFFF'}; color: {TEXT_MAIN}; "
                "padding: 0 8px; font-size: 13px; }"
            )
            if self._message.get("role") == "assistant":
                chip.setCursor(Qt.CursorShape.PointingHandCursor)
                chip.clicked.connect(lambda _checked=False, e=emoji: self._on_pick(e))
            self._row.addWidget(chip)
            self.chips.append(chip)
        self.setVisible(bool(self.chips))
