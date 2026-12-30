"""Self-contained feature modules.

Each module exposes ``build_router(ctx)``. ``backend.main`` only mounts them, so a new
feature is a new file plus one entry in ``_MODULES``.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

from fastapi import APIRouter

if TYPE_CHECKING:
    from backend.chat_engine import ChatEngine, ConnectionManager
    from backend.database import Database
    from backend.world_store import WorldStore

_MODULES: tuple[str, ...] = ("backup", "search", "stats", "studio", "stamps")

# Endpoints that replace data on this PC: paired phones may not call them.
LOCAL_ONLY_PREFIXES: tuple[str, ...] = ("/api/backup/restore", "/api/backup/inspect")


@dataclass(frozen=True)
class FeatureContext:
    db: "Database"
    engine: "ChatEngine"
    ws_manager: "ConnectionManager"
    world_store: "WorldStore"


def build_feature_routers(ctx: FeatureContext) -> list[APIRouter]:
    return [import_module(f"{__name__}.{name}").build_router(ctx) for name in _MODULES]
