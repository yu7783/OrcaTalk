"""Embedded FastAPI + Uvicorn hub server runner for the native PC app."""

from __future__ import annotations

import socket
import threading
import time
from typing import Optional

import httpx
import uvicorn


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except Exception:
        pass
    return ips


class _ThreadedUvicornServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:
        # Signal handlers cannot be installed outside the main thread.
        pass


class EmbeddedHubServer:
    """Starts the Talk(PC) FastAPI hub in-process if port 8000 is not already active."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8000) -> None:
        self.host = host
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self._server: Optional[_ThreadedUvicornServer] = None
        self._thread: Optional[threading.Thread] = None
        self._owned = False

    def start(self, wait_timeout: float = 12.0) -> bool:
        """Ensure hub is reachable; returns True if started by this instance."""
        if is_port_open("127.0.0.1", self.port):
            self._owned = False
            return False

        config = uvicorn.Config(
            "backend.main:app",
            host=self.host,
            port=self.port,
            log_level="warning",
        )
        self._server = _ThreadedUvicornServer(config)
        self._thread = threading.Thread(
            target=self._server.run,
            name="OrcaTalkHubThread",
            daemon=True,
        )
        self._thread.start()
        self._owned = True

        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(f"{self.base_url}/api/settings", timeout=1.0)
                if resp.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(0.15)
        raise RuntimeError("Talk(PC) ハブサーバーの起動がタイムアウトしました。")

    def stop(self) -> None:
        if self._owned and self._server is not None:
            self._server.should_exit = True
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=4.0)
            self._server = None
            self._thread = None
            self._owned = False
