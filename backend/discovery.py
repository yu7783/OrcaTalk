"""Lightweight UDP LAN auto-discovery responder for effortless Android pairing."""

from __future__ import annotations

import asyncio
import json
import socket
from typing import Any, Callable, Optional

DISCOVERY_PORT = 41234
DISCOVERY_MAGIC = b"ORCATALK_DISCOVER_V1"


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, payload_builder: Callable[[], dict[str, Any]]) -> None:
        self._payload_builder = payload_builder
        self._transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not data or not data.startswith(DISCOVERY_MAGIC):
            return
        if self._transport is None:
            return
        try:
            body = json.dumps(self._payload_builder(), ensure_ascii=False).encode("utf-8")
            self._transport.sendto(body, addr)
        except Exception:
            pass


class LanDiscoveryServer:
    """Listens on UDP 41234 so Android clients on the same LAN find the PC in 1 tap."""

    def __init__(
        self,
        payload_builder: Callable[[], dict[str, Any]],
        port: int = DISCOVERY_PORT,
    ) -> None:
        self._payload_builder = payload_builder
        self.port = port
        self._transport: Optional[asyncio.DatagramTransport] = None

    async def start(self) -> bool:
        if self._transport is not None:
            return True
        loop = asyncio.get_running_loop()
        try:
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _DiscoveryProtocol(self._payload_builder),
                local_addr=("0.0.0.0", self.port),
            )
            self._transport = transport
            return True
        except OSError:
            return False

    def stop(self) -> None:
        if self._transport is not None:
            try:
                self._transport.close()
            except Exception:
                pass
            self._transport = None


def build_discovery_payload(
    *,
    remote_status: dict[str, Any],
    pairing_open: bool,
) -> dict[str, Any]:
    return {
        "app": "OrcaTalk",
        "pc_name": socket.gethostname(),
        "lan_url": remote_status.get("lan_url", ""),
        "remote_url": remote_status.get("effective_remote_url", ""),
        "pairing_open": bool(pairing_open),
    }
