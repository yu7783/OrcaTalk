"""Small helpers shared by the feature dialogs."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QWidget

from pc_app.theme import DANGER_RED, TEXT_SUB


def hint_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
    return label


class BusyRunner(QObject):
    """Run one blocking hub call at a time without freezing the window.

    ``owner`` is disabled meanwhile, unless ``block`` is off. Errors are shown in ``status``;
    results arrive in the GUI thread.
    """

    _finished = Signal(object, object, object, object)

    def __init__(self, owner: QWidget, status: QLabel, *, block: bool = True) -> None:
        super().__init__(owner)
        self._owner = owner
        self._status = status
        self._block = block
        self.busy = False
        self._finished.connect(self._finish)

    def run(
        self,
        label: str,
        call: Callable[[], Any],
        on_done: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> None:
        if self.busy:
            return
        self.busy = True
        if self._block:
            self._owner.setEnabled(False)
        self._status.setStyleSheet(f"color: {TEXT_SUB}; font-size: 12px;")
        self._status.setText(label)

        def work() -> None:
            result, error = None, None
            try:
                result = call()
            except Exception as exc:
                error = exc
            try:
                self._finished.emit(result, error, on_done, on_error)
            except RuntimeError:
                pass  # the window was destroyed meanwhile

        threading.Thread(target=work, daemon=True).start()

    def _finish(
        self,
        result: Any,
        error: Optional[Exception],
        on_done: Optional[Callable[[Any], None]],
        on_error: Optional[Callable[[Exception], None]],
    ) -> None:
        self.busy = False
        if self._block:
            self._owner.setEnabled(True)
        if error is not None:
            self._status.setStyleSheet(f"color: {DANGER_RED}; font-size: 12px; font-weight: 700;")
            self._status.setText(str(error))
            if on_error is not None:
                on_error(error)
            return
        self._status.setText("")
        if on_done is not None:
            on_done(result)
