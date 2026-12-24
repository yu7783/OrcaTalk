"""One-command launcher: starts Talk(PC) hub server, local AI engine, and Desktop App."""

from __future__ import annotations

import argparse
import atexit
import ctypes
import os
import sys
import traceback
from pathlib import Path

import httpx
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from pc_app.llm_runner import EmbeddedLLMServer
from pc_app.main_window import OrcaMainWindow
from pc_app.server_runner import EmbeddedHubServer, get_lan_ips
from pc_app.theme import apply_app_theme

_INSTANCE_KEY = "OrcaTalkDesktopSingleInstance"


def _configure_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OrcaTalk.LocalLLM.Desktop")
    except Exception:
        pass


def _ensure_stdio_for_pythonw() -> None:
    """When launched under pythonw.exe without a console, sys.stdout/stderr are None."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = Path(__file__).resolve().parent / "data" / "pc_app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file


def _install_error_dialog() -> None:
    """Show failed hub requests to the user; Qt slots would otherwise fail silently."""

    def _hook(exc_type: type[BaseException], exc: BaseException, tb: object) -> None:
        traceback.print_exception(exc_type, exc, tb)
        if isinstance(exc, httpx.HTTPError) and QApplication.instance() is not None:
            QMessageBox.warning(None, "OrcaTalk", f"処理に失敗しました。\n{exc}")

    sys.excepthook = _hook


def _notify_running_instance(show_window: bool) -> bool:
    """Return True if another OrcaTalk instance is already running."""
    probe = QLocalSocket()
    probe.connectToServer(_INSTANCE_KEY)
    if not probe.waitForConnected(350):
        return False
    if show_window:
        probe.write(b"SHOW\n")
        probe.flush()
        probe.waitForBytesWritten(300)
    probe.disconnectFromServer()
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OrcaTalk Native PC App Launcher")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Do not auto-start local llama-server on :8080 (connect to existing external server).",
    )
    parser.add_argument(
        "--background",
        "--minimized",
        action="store_true",
        help="Start hidden in the Windows system tray.",
    )
    args, qt_args = parser.parse_known_args(argv)

    _ensure_stdio_for_pythonw()
    _configure_windows_app_id()
    os.environ.setdefault("ORCATALK_AUTO_TUNNEL", "1")

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("OrcaTalk")
    apply_app_theme(app)
    app.setQuitOnLastWindowClosed(False)

    if _notify_running_instance(show_window=not args.background):
        return 0

    QLocalServer.removeServer(_INSTANCE_KEY)
    ipc_server = QLocalServer()
    ipc_server.listen(_INSTANCE_KEY)

    llm_runner = None
    llm_state = "external (--no-llm)"
    if not args.no_llm:
        llm_runner = EmbeddedLLMServer(port=8080)
        llm_state = llm_runner.start()
        atexit.register(llm_runner.stop)

    hub = EmbeddedHubServer(host="0.0.0.0", port=8000)
    started_here = hub.start()

    lan_ips = get_lan_ips()
    print("=" * 60)
    print("  OrcaTalk Native PC App + Hub Server (Background Resident)")
    print("=" * 60)
    print(f"  Hub Status:     {'Embedded started' if started_here else 'Attached to existing :8000'}")
    print(f"  AI Engine:      {llm_state}")
    print("  Remote Tunnel:  Auto-start enabled (Cloudflare HTTPS)")
    for ip in lan_ips:
        print(f"  Android App IP: {ip} (Port: 8000)")
    print("=" * 60)

    win = OrcaMainWindow(
        hub_url="http://127.0.0.1:8000",
        ws_url="ws://127.0.0.1:8000/ws",
        llm_runner=llm_runner,
        minimize_to_tray=True,
    )
    app.setWindowIcon(win._app_icon)
    _install_error_dialog()

    def _on_ipc_connection() -> None:
        while ipc_server.hasPendingConnections():
            sock = ipc_server.nextPendingConnection()
            if sock is None:
                continue
            sock.waitForReadyRead(200)
            payload = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
            sock.close()
            if payload == "SHOW":
                win._show_and_focus()

    ipc_server.newConnection.connect(_on_ipc_connection)

    if args.background and QSystemTrayIcon.isSystemTrayAvailable():
        win.hide()
        win.tray.showMessage(
            "OrcaTalk バックグラウンド常駐",
            "スマホ・外出先アクセス用にバックグラウンドで起動しました。",
            win._app_icon,
            3000,
        )
    else:
        win.show()

    try:
        return app.exec()
    finally:
        ipc_server.close()
        QLocalServer.removeServer(_INSTANCE_KEY)
        if llm_runner is not None:
            llm_runner.stop()
        hub.stop()


if __name__ == "__main__":
    raise SystemExit(main())
