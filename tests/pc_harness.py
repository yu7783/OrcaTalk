"""A real hub plus an offscreen main window for desktop feature tests."""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Callable

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import uvicorn
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from backend.main import create_app
from pc_app.main_window import OrcaMainWindow


class _Server(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        pass


class PCFeatureTestCase(unittest.TestCase):
    start_ws = False

    def setUp(self) -> None:
        self.qt = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(self.root / "settings"))
        app = create_app(db_path=self.root / "data" / "pc.db", worlds_dir=self.root / "worlds")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = _Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        def stop() -> None:
            server.should_exit = True
            thread.join(timeout=10)

        self.addCleanup(stop)
        self.wait(lambda: server.started)
        self.db = app.state.db
        self.engine = app.state.engine
        self.win = OrcaMainWindow(
            hub_url=f"http://127.0.0.1:{port}",
            ws_url=f"ws://127.0.0.1:{port}/ws",
            start_ws=self.start_ws,
            minimize_to_tray=False,
        )

        def close() -> None:
            if self.win.ws_worker is not None:
                self.win.ws_worker.stop()
            self.win._status_timer.stop()
            self.win.tray.hide()
            self.win.deleteLater()
            self.qt.processEvents()

        self.addCleanup(close)
        self.win.show()
        self.qt.processEvents()
        self.cid = int(self.win.state["active_character"]["id"])

    def wait(self, ready: Callable[[], object], seconds: float = 10.0) -> None:
        deadline = time.monotonic() + seconds
        while not ready():
            self.assertLess(time.monotonic(), deadline, "timed out")
            self.qt.processEvents()
            time.sleep(0.01)
