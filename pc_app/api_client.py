"""REST and WebSocket client bridging Talk(PC) backend to PySide6 GUI."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Optional

import httpx
import websockets
from PySide6.QtCore import QThread, Signal


def _error_detail(resp: httpx.Response) -> str:
    """Extract the hub's readable error message from a failed response."""
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, str) and detail:
        return detail
    if detail:
        return "入力内容を確認してください。"
    return f"HTTP {resp.status_code}"


class OrcaRestClient:
    """Synchronous REST client for Talk(PC) endpoints."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000") -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, timeout=60.0)

    def close(self) -> None:
        self._client.close()

    def _req(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        resp = self._client.request(method, path, **kwargs)
        if resp.is_error:
            raise httpx.HTTPStatusError(
                _error_detail(resp), request=resp.request, response=resp
            )
        return resp.json()

    def download(self, method: str, path: str, dest: Path, **kwargs: Any) -> None:
        """Save a response to ``dest``, which is only replaced once the download is complete."""
        part = dest.with_name(dest.name + ".part")
        try:
            with self._client.stream(method, path, timeout=600.0, **kwargs) as resp:
                if resp.is_error:
                    resp.read()
                    raise httpx.HTTPStatusError(
                        _error_detail(resp), request=resp.request, response=resp
                    )
                with part.open("wb") as out:
                    for chunk in resp.iter_bytes():
                        out.write(chunk)
            os.replace(part, dest)
        finally:
            part.unlink(missing_ok=True)

    def upload(self, path: str, source: Path) -> dict[str, Any]:
        with source.open("rb") as body:
            return self._req(
                "POST", path, content=body, headers={"Content-Type": "application/zip"}, timeout=600.0
            )

    def call(self, method: str, path: str, body: Any = None, timeout: float = 60.0) -> dict[str, Any]:
        """One JSON request, for features whose endpoints need no wrapper of their own."""
        return self._req(method, path, timeout=timeout, **({} if body is None else {"json": body}))

    def bootstrap(self) -> dict[str, Any]:
        return self._req("GET", "/api/bootstrap")

    def get_messages(self, character_id: int, limit: int = 150, **edge: int) -> dict[str, Any]:
        """The latest messages, or a page next to ``before_id`` / ``after_id``."""
        return self._req(
            "GET", "/api/messages", params={"character_id": character_id, "limit": limit, **edge}
        )

    def get_messages_around(self, message_id: int) -> dict[str, Any]:
        return self._req("GET", "/api/messages/around", params={"message_id": message_id})

    def get_stats(self, start: Optional[str] = None, character_id: Optional[int] = None) -> dict[str, Any]:
        params = {"from": start, "character_id": character_id}
        return self._req("GET", "/api/stats", params={k: v for k, v in params.items() if v is not None})

    def get_year_stats(self, year: int) -> dict[str, Any]:
        return self._req("GET", f"/api/stats/year/{year}")

    def search_messages(self, q: str, before_id: Optional[int] = None) -> dict[str, Any]:
        params: dict[str, Any] = {"q": q}
        if before_id is not None:
            params["before_id"] = before_id
        return self._req("GET", "/api/search", params=params)

    def send_message(self, character_id: int, text: str) -> dict[str, Any]:
        return self._req("POST", "/api/messages", json={"character_id": character_id, "text": text})

    def send_stamp(self, character_id: int, stamp: str) -> dict[str, Any]:
        return self._req("POST", "/api/messages", json={"character_id": character_id, "stamp": stamp})

    def react(self, message_id: int, emoji: str) -> dict[str, Any]:
        """Set the user's reaction, or remove it when ``emoji`` is empty."""
        path = f"/api/messages/{message_id}/reaction"
        return self._req("PUT", path, json={"emoji": emoji}) if emoji else self._req("DELETE", path)

    def clear_messages(self, character_id: int) -> dict[str, Any]:
        return self._req("DELETE", "/api/messages", params={"character_id": character_id})

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self._req("PUT", "/api/settings", json=patch)

    def update_schedules(self, schedules: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        return self._req("PUT", "/api/schedules", json=schedules)

    def reset_schedules(self) -> dict[str, Any]:
        return self._req("POST", "/api/schedules/reset")

    def get_status(self, character_id: Optional[int] = None) -> dict[str, Any]:
        params = {"character_id": character_id} if character_id is not None else None
        return self._req("GET", "/api/schedule/status", params=params)

    def list_characters(self) -> dict[str, Any]:
        return self._req("GET", "/api/characters")

    def create_character(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("POST", "/api/characters", json=payload)

    def update_character(self, character_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("PUT", f"/api/characters/{character_id}", json=payload)

    def activate_character(self, character_id: int) -> dict[str, Any]:
        return self._req("POST", f"/api/characters/{character_id}/activate")

    def delete_character(self, character_id: int) -> dict[str, Any]:
        return self._req("DELETE", f"/api/characters/{character_id}")

    def create_group(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("POST", "/api/groups", json=payload)

    def update_group_members(self, group_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("PUT", f"/api/groups/{group_id}/members", json=payload)

    def mark_character_seen(self, character_id: int) -> dict[str, Any]:
        return self._req("POST", f"/api/characters/{character_id}/seen")

    def patch_character_flags(self, character_id: int, patch: dict[str, Any]) -> dict[str, Any]:
        return self._req("PATCH", f"/api/characters/{character_id}/flags", json=patch)

    def list_presets(self) -> dict[str, Any]:
        return self._req("GET", "/api/presets")

    def import_preset(self, preset_index: int) -> dict[str, Any]:
        return self._req("POST", f"/api/presets/{preset_index}")

    def list_lore(self, character_id: int) -> dict[str, Any]:
        return self._req("GET", "/api/lore", params={"character_id": character_id})

    def create_lore(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("POST", "/api/lore", json=payload)

    def update_lore(self, lore_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self._req("PUT", f"/api/lore/{lore_id}", json=payload)

    def delete_lore(self, lore_id: int) -> dict[str, Any]:
        return self._req("DELETE", f"/api/lore/{lore_id}")

    def search_lore(self, character_id: int, query: str) -> dict[str, Any]:
        return self._req("POST", "/api/lore/search", json={"character_id": character_id, "query": query})

    def test_llm(self) -> dict[str, Any]:
        return self._req("POST", "/api/llm/test")

    def trigger_proactive(self, character_id: Optional[int] = None, mode: str = "initial") -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/debug/proactive",
            json={"character_id": character_id, "mode": mode},
        )

    def get_debug_logs(self) -> dict[str, Any]:
        return self._req("GET", "/api/debug/logs")

    def start_boost(
        self,
        duration_minutes: int = 30,
        character_id: Optional[int] = None,
        interval_minutes: float = 1.0,
        fire_immediately: bool = True,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/boost/start",
            json={
                "duration_minutes": duration_minutes,
                "character_id": character_id,
                "interval_minutes": interval_minutes,
                "fire_immediately": fire_immediately,
            },
        )

    def stop_boost(self) -> dict[str, Any]:
        return self._req("POST", "/api/boost/stop")

    def create_pairing(self) -> dict[str, Any]:
        return self._req("POST", "/api/pair/create")

    def list_paired_devices(self) -> dict[str, Any]:
        return self._req("GET", "/api/pair/devices")

    def revoke_device(self, device_id: int) -> dict[str, Any]:
        return self._req("DELETE", f"/api/pair/devices/{device_id}")

    def get_remote_status(self) -> dict[str, Any]:
        return self._req("GET", "/api/remote/status")

    def start_tunnel(self) -> dict[str, Any]:
        return self._req("POST", "/api/remote/tunnel/start")

    def stop_tunnel(self) -> dict[str, Any]:
        return self._req("POST", "/api/remote/tunnel/stop")

    def get_attachment(self, attachment_id: str) -> dict[str, Any]:
        return self._req("GET", f"/api/attachments/{attachment_id}")

    def get_world_catalog(
        self,
        q: str = "",
        lang: str = "all",
        repo_url: Optional[str] = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"q": q, "lang": lang, "refresh": refresh}
        if repo_url:
            params["repo_url"] = repo_url
        return self._req("GET", "/api/worlds/catalog", params=params)

    def install_world_item(
        self,
        item_type: str,
        path: str,
        repo_url: Optional[str] = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "item_type": item_type,
            "path": path,
            "refresh": refresh,
        }
        if repo_url:
            payload["repo_url"] = repo_url
        return self._req("POST", "/api/worlds/install", json=payload)

    def list_installed_worlds(self) -> dict[str, Any]:
        return self._req("GET", "/api/worlds/installed")

    def rescan_worlds(self) -> dict[str, Any]:
        return self._req("POST", "/api/worlds/rescan")


class WebSocketWorker(QThread):
    """Background QThread maintaining a live WebSocket connection to Talk(PC)."""

    connected_changed = Signal(bool)
    event_received = Signal(dict)

    def __init__(self, ws_url: str = "ws://127.0.0.1:8000/ws", parent: Any = None) -> None:
        super().__init__(parent)
        self.ws_url = ws_url
        self._running = True
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._out_queue: Optional[asyncio.Queue[str]] = None
        self._connected = False

    def send_chat_message(self, character_id: int, text: str) -> bool:
        """Queue a message; returns False when offline so the caller can use REST instead."""
        if not self._connected or self._loop is None or self._out_queue is None:
            return False
        payload = json.dumps(
            {
                "type": "send_message",
                "character_id": character_id,
                "text": text,
            },
            ensure_ascii=False,
        )
        try:
            self._loop.call_soon_threadsafe(self._out_queue.put_nowait, payload)
            return True
        except RuntimeError:
            return False

    def stop(self) -> None:
        self._running = False
        if self._loop is not None:
            try:
                self._loop.call_soon_threadsafe(self._loop.stop)
            except RuntimeError:
                pass
        self.wait(3000)

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._out_queue = asyncio.Queue()
        try:
            loop.run_until_complete(self._connect_loop())
        except RuntimeError:
            pass
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()
            self._loop = None

    async def _connect_loop(self) -> None:
        backoff = 1.0
        while self._running:
            try:
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as ws:
                    backoff = 1.0
                    self._connected = True
                    self.connected_changed.emit(True)

                    async def sender() -> None:
                        assert self._out_queue is not None
                        while self._running:
                            msg = await self._out_queue.get()
                            try:
                                await ws.send(msg)
                            except Exception:
                                # Deliver it after the reconnect rather than dropping it.
                                self._out_queue.put_nowait(msg)
                                raise

                    async def receiver() -> None:
                        async for raw in ws:
                            if not self._running:
                                break
                            try:
                                data = json.loads(raw)
                                self.event_received.emit(data)
                            except json.JSONDecodeError:
                                continue

                    sender_task = asyncio.create_task(sender())
                    recv_task = asyncio.create_task(receiver())
                    done, pending = await asyncio.wait(
                        {sender_task, recv_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
            except Exception:
                pass
            finally:
                self._connected = False
                self.connected_changed.emit(False)

            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.6, 8.0)
