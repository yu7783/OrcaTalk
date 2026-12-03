"""Silent background llama-server lifecycle manager for 1-click PC launch."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Any, Optional

import httpx

from pc_app.server_runner import is_port_open

_ROOT_DIR = Path(__file__).resolve().parent.parent
_WIN_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


class EmbeddedLLMServer:
    """Starts start_llm.ps1 silently if llama-server is not already listening, and stops it on exit."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8080,
        root_dir: Optional[Path] = None,
        log_path: Optional[Path] = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.root_dir = Path(root_dir) if root_dir is not None else _ROOT_DIR
        self.log_path = (
            Path(log_path)
            if log_path is not None
            else self.root_dir / "data" / "llama_server.log"
        )
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._log_fh: Optional[IO[bytes]] = None
        self._owned = False
        self._last_error: str = ""
        self._lock = threading.Lock()

    def start(self) -> str:
        """Ensure local llama-server is starting or already up; returns 'attached' | 'starting' | 'error'."""
        with self._lock:
            if is_port_open(self.host, self.port, timeout=0.4):
                self._owned = False
                self._last_error = ""
                return "attached"

            if self._proc is not None and self._proc.poll() is None:
                return "starting"

            script_path = self.root_dir / "start_llm.ps1"
            if not script_path.is_file():
                self._owned = False
                self._last_error = f"start_llm.ps1 が見つかりません: {script_path}"
                return "error"

            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._close_log()
            self._log_fh = open(self.log_path, "wb")
            try:
                self._proc = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(script_path),
                        "-Port",
                        str(self.port),
                    ],
                    cwd=str(self.root_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=self._log_fh,
                    stderr=subprocess.STDOUT,
                    creationflags=_WIN_NO_WINDOW,
                )
            except Exception as exc:
                self._close_log()
                self._proc = None
                self._owned = False
                self._last_error = str(exc)
                return "error"

            self._owned = True
            self._last_error = ""
            return "starting"

    def get_status(self) -> dict[str, Any]:
        """Return lightweight non-blocking health status for the PC UI."""
        try:
            resp = httpx.get(f"http://{self.host}:{self.port}/health", timeout=0.4)
            if resp.status_code == 200:
                return {"state": "ready", "owned": self._owned, "log_path": str(self.log_path)}
            if resp.status_code == 503:
                return {"state": "starting", "owned": self._owned, "log_path": str(self.log_path)}
        except Exception:
            pass

        with self._lock:
            if self._proc is not None:
                rc = self._proc.poll()
                if rc is None:
                    return {"state": "starting", "owned": self._owned, "log_path": str(self.log_path)}
                return {
                    "state": "error",
                    "owned": self._owned,
                    "returncode": rc,
                    "error": self._last_error,
                    "log_path": str(self.log_path),
                }
            if self._last_error:
                return {
                    "state": "error",
                    "owned": False,
                    "error": self._last_error,
                    "log_path": str(self.log_path),
                }
        return {"state": "stopped", "owned": False, "log_path": str(self.log_path)}

    def stop(self) -> None:
        """Terminate owned llama-server process tree cleanly so GPU VRAM is freed."""
        with self._lock:
            proc = self._proc
            owned = self._owned
            self._proc = None
            self._owned = False

        if owned and proc is not None and proc.poll() is None:
            try:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=_WIN_NO_WINDOW,
                        timeout=5.0,
                    )
                else:
                    proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        with self._lock:
            self._close_log()

    def _close_log(self) -> None:
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None
