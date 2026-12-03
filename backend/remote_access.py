"""Remote HTTPS/WSS tunnel (Cloudflare Quick & Named Tunnel) and Tailscale URL manager."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend.config import BASE_DIR

_TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_NO_WINDOW_FLAG = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _set_windows_keep_awake(enabled: bool) -> bool:
    """Prevent Windows idle system sleep while the remote tunnel is active."""
    if sys.platform != "win32":
        return False
    try:
        flags = (_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED) if enabled else _ES_CONTINUOUS
        res = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        return bool(res) and enabled
    except Exception:
        return False


def get_lan_url(port: int = 8000) -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return f"http://{ip}:{port}"
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return f"http://{ip}:{port}"
    except Exception:
        pass
    return f"http://127.0.0.1:{port}"


def find_cloudflared() -> Optional[str]:
    env_bin = (os.environ.get("CLOUDFLARED_BIN") or "").strip()
    if env_bin and Path(env_bin).exists():
        return env_bin
    which = shutil.which("cloudflared")
    if which:
        return which
    for candidate in (
        BASE_DIR / "tools" / "cloudflared.exe",
        Path("C:/Program Files/cloudflared/cloudflared.exe"),
        Path("C:/Program Files (x86)/cloudflared/cloudflared.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    return None


def find_tailscale() -> Optional[str]:
    which = shutil.which("tailscale")
    if which:
        return which
    win_ts = Path("C:/Program Files/Tailscale/tailscale.exe")
    return str(win_ts) if win_ts.exists() else None


_TAILSCALE_CACHE: tuple[float, str] = (0.0, "")


def detect_tailscale_url(port: int = 8000) -> str:
    global _TAILSCALE_CACHE
    now = time.monotonic()
    cached_at, cached_val = _TAILSCALE_CACHE
    if now - cached_at < 60.0 and cached_val != "__unset__":
        return cached_val
    ts_bin = find_tailscale()
    if not ts_bin:
        _TAILSCALE_CACHE = (now, "")
        return ""
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": 2.0,
        }
        if _NO_WINDOW_FLAG:
            kwargs["creationflags"] = _NO_WINDOW_FLAG
        proc = subprocess.run([ts_bin, "status", "--json"], **kwargs)
        if proc.returncode != 0:
            _TAILSCALE_CACHE = (now, "")
            return ""
        data = json.loads(proc.stdout)
        self_info = data.get("Self") or {}
        if not self_info.get("Online", False):
            _TAILSCALE_CACHE = (now, "")
            return ""
        ips = self_info.get("TailscaleIPs") or []
        ipv4 = next((ip for ip in ips if "." in ip), "")
        if ipv4:
            res = f"http://{ipv4}:{port}"
            _TAILSCALE_CACHE = (now, res)
            return res
    except Exception:
        _TAILSCALE_CACHE = (now, "")
        return ""
    _TAILSCALE_CACHE = (now, "")
    return ""


class RemoteAccessManager:
    """Manages optional Cloudflare HTTPS tunnel, sleep prevention, and LAN/Tailscale endpoints."""

    def __init__(self, port: int = 8000) -> None:
        self.port = port
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._tunnel_url: str = ""
        self._tunnel_mode: str = ""  # "" | "quick" | "named"
        self._reader_task: Optional[asyncio.Task[None]] = None
        self._keep_awake_active: bool = False
        self._last_error: str = ""
        self._stopping: bool = False
        self._on_status_change: Optional[Callable[[], Awaitable[None]]] = None

    def set_status_callback(
        self, callback: Optional[Callable[[], Awaitable[None]]]
    ) -> None:
        self._on_status_change = callback

    def is_tunnel_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def sync_keep_awake(self, settings: dict[str, Any]) -> None:
        should_keep = self.is_tunnel_running() and bool(
            settings.get("keep_pc_awake_remote", True)
        )
        if should_keep != self._keep_awake_active:
            self._keep_awake_active = _set_windows_keep_awake(should_keep)

    async def start_cloudflare_tunnel(
        self, settings: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        cfg = settings or {}
        if self.is_tunnel_running() and (self._tunnel_url or self._tunnel_mode == "named"):
            return {
                "ok": True,
                "url": self._tunnel_url or (cfg.get("remote_public_url") or "").strip().rstrip("/"),
                "message": "HTTPSトンネルは既に稼働中です。",
            }

        bin_path = find_cloudflared()
        if not bin_path:
            self._last_error = "cloudflared が見つかりません。"
            return {
                "ok": False,
                "url": "",
                "message": (
                    "cloudflared が見つかりません。"
                    "tools/cloudflared.exe を配置するか、Tailscale / 独自HTTPS URL を設定してください。"
                ),
            }

        token = (cfg.get("cloudflare_tunnel_token") or "").strip()
        custom_url = (cfg.get("remote_public_url") or "").strip().rstrip("/")

        await self.stop_cloudflare_tunnel()
        self._tunnel_url = ""
        self._last_error = ""
        self._stopping = False

        if token:
            self._tunnel_mode = "named"
            cmd = [bin_path, "tunnel", "run", "--no-autoupdate", "--token", token]
        else:
            self._tunnel_mode = "quick"
            cmd = [
                bin_path,
                "tunnel",
                "--url",
                f"http://127.0.0.1:{self.port}",
                "--no-autoupdate",
            ]

        spawn_kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
        }
        if _NO_WINDOW_FLAG:
            spawn_kwargs["creationflags"] = _NO_WINDOW_FLAG

        self._proc = await asyncio.create_subprocess_exec(*cmd, **spawn_kwargs)

        found_event = asyncio.Event()
        tail_lines: list[str] = []

        async def _consume() -> None:
            proc = self._proc
            if proc is None or proc.stdout is None:
                return
            try:
                while True:
                    raw = await proc.stdout.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        tail_lines.append(line)
                        if len(tail_lines) > 12:
                            tail_lines.pop(0)
                    if self._tunnel_mode == "named":
                        if "registered tunnel connection" in line.lower():
                            if custom_url:
                                self._tunnel_url = custom_url
                            found_event.set()
                    else:
                        m = _TRYCLOUDFLARE_RE.search(line)
                        if m and not self._tunnel_url:
                            self._tunnel_url = m.group(0)
                            found_event.set()
            except asyncio.CancelledError:
                return
            finally:
                # Handle unexpected exit while running
                if not self._stopping and self._proc is proc:
                    rc = proc.returncode
                    if rc is not None:
                        self._tunnel_url = ""
                        self._tunnel_mode = ""
                        self._keep_awake_active = _set_windows_keep_awake(False)
                        if not found_event.is_set():
                            self._last_error = (
                                tail_lines[-1] if tail_lines else f"cloudflared exited ({rc})"
                            )
                            found_event.set()
                        else:
                            self._last_error = f"cloudflared が終了しました (code={rc})"
                        if self._on_status_change is not None:
                            try:
                                await self._on_status_change()
                            except Exception:
                                pass

        self._reader_task = asyncio.create_task(_consume())
        try:
            await asyncio.wait_for(found_event.wait(), timeout=20.0)
            if not self.is_tunnel_running():
                err = self._last_error or "cloudflared が起動直後に終了しました。"
                await self.stop_cloudflare_tunnel()
                self._last_error = err
                return {"ok": False, "url": "", "message": err}

            if bool(cfg.get("keep_pc_awake_remote", True)):
                self._keep_awake_active = _set_windows_keep_awake(True)

            resolved = self._tunnel_url or custom_url
            return {
                "ok": True,
                "url": resolved,
                "message": (
                    "固定ドメイン HTTPS トンネルを起動しました。"
                    if self._tunnel_mode == "named"
                    else "外出先用 HTTPS トンネルを起動しました。"
                ),
            }
        except asyncio.TimeoutError:
            await self.stop_cloudflare_tunnel()
            self._last_error = "Cloudflare トンネルURLの取得がタイムアウトしました。"
            return {
                "ok": False,
                "url": "",
                "message": self._last_error,
            }

    async def stop_cloudflare_tunnel(self) -> None:
        self._stopping = True
        if self._reader_task is not None and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        self._reader_task = None

        if self._proc is not None and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=4.0)
            except asyncio.TimeoutError:
                self._proc.kill()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
        self._proc = None
        self._tunnel_url = ""
        self._tunnel_mode = ""
        self._keep_awake_active = _set_windows_keep_awake(False)

    def get_status(self, settings: dict[str, Any]) -> dict[str, Any]:
        lan_url = get_lan_url(self.port)
        ts_url = detect_tailscale_url(self.port)
        custom_url = (settings.get("remote_public_url") or "").strip().rstrip("/")
        running = self.is_tunnel_running()
        tunnel_url = self._tunnel_url if running else ""
        effective_remote = custom_url or tunnel_url or ts_url
        has_token = bool((settings.get("cloudflare_tunnel_token") or "").strip())

        if running and self._tunnel_mode == "named":
            tunnel_mode = "named"
        elif running and self._tunnel_mode == "quick":
            tunnel_mode = "quick"
        elif custom_url:
            tunnel_mode = "custom"
        elif ts_url:
            tunnel_mode = "tailscale"
        else:
            tunnel_mode = "none"

        return {
            "lan_url": lan_url,
            "tailscale_url": ts_url,
            "tunnel_url": tunnel_url,
            "tunnel_running": running,
            "tunnel_mode": tunnel_mode,
            "custom_remote_url": custom_url,
            "effective_remote_url": effective_remote,
            "cloudflared_available": find_cloudflared() is not None,
            "tailscale_available": find_tailscale() is not None,
            "require_auth_remote": bool(settings.get("require_auth_remote", True)),
            "keep_awake_active": self._keep_awake_active,
            "auto_start_tunnel": bool(settings.get("auto_start_tunnel", True)),
            "keep_pc_awake_remote": bool(settings.get("keep_pc_awake_remote", True)),
            "has_tunnel_token": has_token,
            "last_error": self._last_error,
        }
