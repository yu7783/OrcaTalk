"""Headless PySide6 smoke tests for the Native PC OrcaTalk application."""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

import httpx
import uvicorn
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from backend.database import Database
from backend.main import create_app
from pc_app.llm_runner import EmbeddedLLMServer
from pc_app.main_window import OrcaMainWindow
from pc_app.pairing_dialog import PairingDialog
from pc_app.settings_dialog import SettingsDialog
from pc_app.widgets import MessageBubbleRow, TypingIndicatorRow


class _TestUvicornServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        pass


class PCAppSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_native_pc_window_and_settings_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "pc_test.db"
            app = create_app(db_path=db_path)

            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()

            server = _TestUvicornServer(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
            t = threading.Thread(target=server.run, daemon=True)
            t.start()

            try:
                base_url = f"http://127.0.0.1:{port}"
                for _ in range(50):
                    try:
                        if httpx.get(f"{base_url}/api/settings", timeout=0.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.05)

                win = OrcaMainWindow(
                    hub_url=base_url,
                    ws_url=f"ws://127.0.0.1:{port}/ws",
                    start_ws=False,
                )
                win.show()
                self.qt_app.processEvents()
                self.assertIn(win.state["active_character"]["name"], {"ハル", "ミナト", "レン", "ソラ"})
                self.assertFalse(win._app_icon.isNull())

                # Verify PC GUI layout geometry fixes (no stretched badge or overflowing sidebar rows)
                self.assertLessEqual(win.level_badge.height(), 32)
                self.assertEqual(win.char_list.count(), len(win.state["characters"]))
                first_item = win.char_list.item(0)
                self.assertIsNotNone(win.char_list.itemWidget(first_item))
                self.assertLessEqual(win.char_list.visualItemRect(first_item).width(), win.char_list.width())

                # Verify discrete bubble widget & read receipt toggle
                bubble = MessageBubbleRow(
                    {"id": 999, "role": "user", "content": "テスト", "is_read": False, "created_at": "2026-11-28T22:00:00"},
                    win.state["active_character"],
                )
                self.assertFalse(bubble.read_label.isVisible())
                bubble.set_read(True)
                self.assertFalse(bubble.read_label.isHidden())

                # Verify attachment card bubble widget renders safely
                att_bubble = MessageBubbleRow(
                    {
                        "id": 1000,
                        "role": "assistant",
                        "content": "📎 memo.md",
                        "is_read": True,
                        "created_at": "2026-11-30T19:00:00",
                        "metadata": {
                            "attachment": {
                                "id": "abc123def456",
                                "filename": "memo.md",
                                "ext": ".md",
                                "size_bytes": 512,
                                "summary": "領収書チェックリスト",
                            }
                        },
                    },
                    win.state["active_character"],
                )
                self.assertIsNotNone(att_bubble)

                # Verify typing indicator start/stop and speaker attribution
                typing = TypingIndicatorRow()
                typing.set_character(win.state["active_character"])
                typing.start()
                self.assertFalse(typing.isHidden())
                typing.stop()
                self.assertTrue(typing.isHidden())

                # Verify Starlight group room activates cleanly
                gdd = next((c for c in win.state["characters"] if c.get("is_group")), None)
                self.assertIsNotNone(gdd)
                res_grp = win.rest.activate_character(int(gdd["id"]))
                self.assertEqual(res_grp["character"]["name"], "星見カフェ夜番チーム")

                # Verify PairingDialog opens cleanly with QR & 1-tap banner
                pair_dlg = PairingDialog(win.rest, win.state, parent=win)
                pair_dlg.show()
                self.qt_app.processEvents()
                self.assertIn("ペアリング待機中", pair_dlg.status_banner.text())
                self.assertGreater(len(pair_dlg.code_lbl.text().replace(" ", "").replace("-", "")), 0)
                pair_dlg.close()

                # Verify SettingsDialog builds all 5 tabs cleanly
                dlg = SettingsDialog(win.rest, win.state, initial_tab=0, parent=win)
                self.assertEqual(dlg.tabs.count(), 5)
                dlg.close()

                # Verify default external LLM status pill text & live ready update
                self.assertEqual(win.llm_status_lbl.text(), "⚪ AI外部接続モード")
                win._apply_llm_status({"state": "starting"})
                self.assertIn("起動中", win.llm_status_lbl.text())
                win._apply_llm_status({"state": "ready"})
                self.assertIn("準備完了", win.llm_status_lbl.text())
                win.close()
            finally:
                server.should_exit = True
                t.join(timeout=4.0)

    def test_embedded_llm_server_attach_status_and_missing_script(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        state_box = {"code": 503}

        class _HealthHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/health":
                    self.send_response(state_box["code"])
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            runner = EmbeddedLLMServer(host="127.0.0.1", port=srv.server_address[1])
            self.assertEqual(runner.start(), "attached")
            self.assertEqual(runner.get_status()["state"], "starting")
            state_box["code"] = 200
            self.assertEqual(runner.get_status()["state"], "ready")
            runner.stop()
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2.0)

        with tempfile.TemporaryDirectory() as tmp_dir:
            bad = EmbeddedLLMServer(host="127.0.0.1", port=srv.server_address[1], root_dir=Path(tmp_dir))
            self.assertEqual(bad.start(), "error")
            self.assertEqual(bad.get_status()["state"], "error")

    def test_close_to_tray_resident_and_autostart_helper(self) -> None:
        from pc_app.autostart import is_autostart_enabled, set_autostart_enabled

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            self.assertFalse(is_autostart_enabled(startup_dir=tmp))
            self.assertTrue(set_autostart_enabled(True, startup_dir=tmp))
            self.assertTrue(is_autostart_enabled(startup_dir=tmp))
            self.assertTrue((tmp / "OrcaTalk.lnk").exists())
            self.assertFalse(set_autostart_enabled(False, startup_dir=tmp))
            self.assertFalse(is_autostart_enabled(startup_dir=tmp))

            db_path = tmp / "tray_test.db"
            app = create_app(db_path=db_path)
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()

            server = _TestUvicornServer(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
            t = threading.Thread(target=server.run, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{port}"
                for _ in range(50):
                    try:
                        if httpx.get(f"{base_url}/api/settings", timeout=0.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.05)

                win = OrcaMainWindow(
                    hub_url=base_url,
                    ws_url=f"ws://127.0.0.1:{port}/ws",
                    start_ws=False,
                    minimize_to_tray=True,
                )
                win.show()
                self.qt_app.processEvents()
                self.assertTrue(win.isVisible())

                with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
                    win.close()
                    self.qt_app.processEvents()
                    self.assertFalse(win.isVisible())
                    self.assertTrue(win._status_timer.isActive())

                win.quit_application()
                self.assertFalse(win._status_timer.isActive())
            finally:
                server.should_exit = True
                t.join(timeout=4.0)

    def test_error_event_shows_non_blocking_banner_without_modal_dialog(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "pc_err_test.db"
            app = create_app(db_path=db_path)

            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()

            server = _TestUvicornServer(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
            t = threading.Thread(target=server.run, daemon=True)
            t.start()

            try:
                base_url = f"http://127.0.0.1:{port}"
                for _ in range(50):
                    try:
                        if httpx.get(f"{base_url}/api/settings", timeout=0.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.05)

                with patch("pc_app.main_window.is_autostart_enabled", return_value=False):
                    win = OrcaMainWindow(
                        hub_url=base_url,
                        ws_url=f"ws://127.0.0.1:{port}/ws",
                        start_ws=False,
                    )
                win.show()
                self.qt_app.processEvents()

                active_cid = int(win.state["active_character"]["id"])
                win.typing_row.set_speaker(None, win.state["active_character"])
                win.typing_row.start()
                self.assertFalse(win.typing_row.isHidden())

                with patch.object(QMessageBox, "warning") as mock_warn:
                    win._on_ws_event(
                        {
                            "type": "error",
                            "character_id": active_cid,
                            "message": "llama-server通信エラー: 応答がタイムアウトしました",
                        }
                    )
                    self.qt_app.processEvents()

                mock_warn.assert_not_called()
                self.assertFalse(win.error_bar.isHidden())
                self.assertIn("応答がタイムアウトしました", win.error_status_lbl.text())
                self.assertTrue(win.typing_row.isHidden())
                win.close()
            finally:
                server.should_exit = True
                t.join(timeout=4.0)

    def test_sync_seen_and_send_failure(self) -> None:
        """Unread stays while hidden, missed messages arrive on reconnect, text is not lost."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "pc_sync.db"
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()
            app = create_app(db_path=db_path)
            db = Database(db_path)
            server = uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            )
            t = threading.Thread(target=server.run, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{port}"
                for _ in range(60):
                    try:
                        if httpx.get(f"{base_url}/api/health", timeout=0.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.05)
                win = OrcaMainWindow(hub_url=base_url, ws_url="", start_ws=False)
                active = win.state["active_character"]
                cid = int(active["id"])

                def unread() -> int:
                    chars = win.rest.list_characters()["characters"]
                    return next(c for c in chars if c["id"] == cid)["unread_count"]

                def receive(text: str) -> None:
                    msg = db.add_message(cid, "assistant", text)
                    win._on_ws_event({"type": "message", "message": msg, "unread_count": 1})

                with patch.object(win, "isActiveWindow", return_value=False):
                    receive("トレイ常駐中")
                self.assertEqual(unread(), 1)
                with patch.object(win, "isActiveWindow", return_value=True):
                    receive("表示中")
                self.assertEqual(unread(), 0)

                # Another device switches chats and a message arrives while the socket is down.
                other = next(
                    c for c in win.state["characters"] if c["id"] != cid and not c["is_group"]
                )
                win.rest.activate_character(other["id"])
                db.add_message(cid, "assistant", "切断中の発言")
                win._on_ws_event(
                    {"type": "init_state", "status": win.rest.get_status(other["id"])["status"]}
                )
                self.assertEqual(win.state["active_character"]["id"], cid)
                self.assertEqual(win.state["status"]["character_id"], cid)
                self.assertEqual(win.state["messages"][-1]["content"], "切断中の発言")

                win.input_edit.setPlainText("消えたら困る文章")
                with patch.object(win.rest, "send_message", side_effect=httpx.ConnectError("down")):
                    win.send_current_message()
                self.assertEqual(win.input_edit.toPlainText(), "消えたら困る文章")
                self.assertFalse(win.error_bar.isHidden())

                with self.assertRaisesRegex(httpx.HTTPError, "Character not found"):
                    win.rest.mark_character_seen(99999)

                dlg = SettingsDialog(win.rest, win.state, parent=win)
                self.assertEqual(dlg._prob_med.value(), 0.015)
                self.assertEqual(dlg._prob_low.value(), 0.005)
                win.close()
            finally:
                server.should_exit = True
                t.join(timeout=4.0)


if __name__ == "__main__":
    unittest.main()
