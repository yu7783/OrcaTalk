"""Stamps and reactions shared by the hub and the clients."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from backend.config import FRONTEND_DIR

STAMP_DIR = FRONTEND_DIR / "stamps"  # <id>.svg

STAMPS: dict[str, str] = {
    "laugh": "笑",
    "yay": "やったー",
    "ok": "OK",
    "thanks": "ありがとう",
    "love": "だいすき",
    "cheer": "がんばれ",
    "surprised": "びっくり",
    "question": "はてな",
    "cry": "えーん",
    "sorry": "ごめんね",
    "angry": "ぷんぷん",
    "goodnight": "おやすみ",
}

REACTIONS: tuple[str, ...] = ("👍", "❤️", "😂", "😮", "😢", "🎉")

# Reactions name who reacted by character id; the user has none.
USER_REACTOR = 0

STAMP_PREFIX = "[スタンプ]"


def stamp_text(stamp_id: str) -> str:
    """What a stamp message contains for clients and lists that only show text."""
    return f"{STAMP_PREFIX} {STAMPS[stamp_id]}"


def stamp_of(message: dict[str, Any]) -> Optional[str]:
    stamp = (message.get("metadata") or {}).get("stamp")
    return stamp if isinstance(stamp, str) and stamp in STAMPS else None


def stamp_path(stamp_id: str) -> Path:
    return STAMP_DIR / f"{stamp_id}.svg"
