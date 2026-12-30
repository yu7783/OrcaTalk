"""Browsing older messages in the main window: paging on scroll and jumping to a message."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import QTimer

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow

PAGE_SIZE = 150
_EDGE = 120  # px from the end of the timeline at which the next page is fetched


class HistoryBrowser:
    """Owns which part of the open chat the timeline shows.

    ``viewing_past`` is True while the shown part does not reach the latest message. New
    messages are then only counted, since adding them would leave a gap.
    """

    def __init__(self, window: "OrcaMainWindow") -> None:
        self.win = window
        self.viewing_past = False
        self.has_older = False
        self.missed = 0
        self._timer = QTimer(window)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._load_if_at_edge)
        self._bar = window.scroll_area.verticalScrollBar()
        self._bar.valueChanged.connect(lambda _v: self._timer.start())
        self._position: Callable[[], int] | None = None
        self._bar.rangeChanged.connect(lambda _a, _b: self._place())
        self._placing = QTimer(window)
        self._placing.setInterval(40)
        self._placing.timeout.connect(self._check_placed)

    def _keep_at(self, position: Callable[[], int]) -> None:
        """Hold a scroll position until freshly added rows were laid out.

        Qt lays new rows out some event loop turns later, and how long that takes depends on
        their number, so this waits for the result instead of a fixed time.
        """
        self._position = position
        self._settled = 0
        self._placing.start()

    def _place(self) -> bool:
        """Apply the wanted position if the rows and the scroll range are up to date."""
        messages = self.win.state.get("messages") or []
        last = self.win._bubble_widgets.get(int(messages[-1]["id"])) if messages else None
        if self._position is None:
            return False
        if last is not None:
            reachable = self._bar.maximum() + self.win.scroll_area.viewport().height()
            if last.y() <= 0 or last.y() + last.height() > reachable:
                return False
        self._bar.setValue(self._position())
        return True

    def _check_placed(self) -> None:
        self._settled += self._place()
        if self._settled >= 2:  # one more pass, as wrapped text can change the height once more
            self._stop_placing()
            self._timer.start()

    def _stop_placing(self) -> None:
        self._position = None
        self._placing.stop()

    # -- state ----------------------------------------------------------
    def show_latest(self, messages: list[dict[str, Any]]) -> None:
        self.has_older = len(messages) >= PAGE_SIZE
        self.win.state["messages"] = messages
        self._set_past(False)
        self.win._render_all_messages(scroll=False)
        self._keep_at(self._bar.maximum)

    def count_missed(self, message: dict[str, Any]) -> None:
        if message.get("role") == "assistant":
            self.missed += 1
        self._set_past(True)

    def _set_past(self, on: bool) -> None:
        self.viewing_past = on
        if not on:
            self.missed = 0
        self.win.btn_scroll_latest.setText(f" 最新へ（新着 {self.missed}件）" if self.missed else " 最新へ")
        self.win._update_scroll_latest_btn()

    # -- navigation -------------------------------------------------------
    def go_to_latest(self) -> None:
        if not self.viewing_past:
            self.win._scroll_to_bottom()
            return
        try:
            messages = self.win.rest.get_messages(self._cid(), limit=PAGE_SIZE)["messages"]
        except Exception as exc:
            self.win._show_error_banner(str(exc))
            return
        self.show_latest(messages)
        self.win._mark_active_seen()

    def open_message(self, character_id: int, message_id: int) -> None:
        if character_id != self._cid():
            self.win.open_chat(character_id)
        res = self.win.rest.get_messages_around(message_id)
        self.win.state["messages"] = res["messages"]
        self.has_older = bool(res["has_older"])
        self.win._render_all_messages(scroll=False)
        self._set_past(bool(res["has_newer"]))
        bubble = self.win._bubble_widgets.get(message_id)
        if bubble is not None:
            bubble.flash()
            self._keep_at(lambda: self._centered(message_id))

    def _centered(self, message_id: int) -> int:
        bubble = self.win._bubble_widgets.get(message_id)
        if bubble is None:  # the timeline was redrawn meanwhile
            return self._bar.value()
        return bubble.y() + (bubble.height() - self.win.scroll_area.viewport().height()) // 2

    # -- paging -----------------------------------------------------------
    def _load_if_at_edge(self) -> None:
        bar = self._bar
        if self._position or bar.maximum() <= 0 or not self.win.state.get("messages"):
            return
        if bar.value() < _EDGE and self.has_older:
            self.load_older()
        elif self.viewing_past and bar.maximum() - bar.value() < _EDGE:
            self.load_newer()

    def load_older(self) -> None:
        messages = self.win.state["messages"]
        page = self._fetch(before_id=messages[0]["id"])
        if page is None:
            return
        self.has_older = len(page) >= PAGE_SIZE
        from_bottom = self._bar.maximum() - self._bar.value()
        self.win.state["messages"] = page + messages
        self.win._render_all_messages(scroll=False)
        self._keep_at(lambda: self._bar.maximum() - from_bottom)

    def load_newer(self) -> None:
        messages = self.win.state["messages"]
        page = self._fetch(after_id=messages[-1]["id"])
        if page is None:
            return
        position = self._bar.value()
        self.win.state["messages"] = messages + page
        self.win._render_all_messages(scroll=False)
        self._keep_at(lambda: position)
        if len(page) < PAGE_SIZE:
            self._set_past(False)
            self.win._mark_active_seen()

    def _fetch(self, **edge: int) -> list[dict[str, Any]] | None:
        try:
            return self.win.rest.get_messages(self._cid(), limit=PAGE_SIZE, **edge)["messages"]
        except Exception as exc:
            self.win._show_error_banner(str(exc))
            return None

    def _cid(self) -> int:
        return int(self.win.state["active_character"]["id"])
