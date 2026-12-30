"""Stamps and reactions shared by the hub and the clients."""

from __future__ import annotations

import re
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


# ----------------------------------------------------------------------
# Directives in a reply: [STAMP:laugh] sends a stamp, [REACT:👍] reacts to the last message
# ----------------------------------------------------------------------
_DIRECTIVE_RE = re.compile(
    r"[\[［【]\s*(STAMP|スタンプ|REACT|リアクション)\s*[:：]\s*([^\]］】\n]{0,40}?)\s*[\]］】]", re.IGNORECASE
)
# The text form of a stamp, which the model may copy from what it reads elsewhere
_TEXT_STAMP_RE = re.compile(re.escape(STAMP_PREFIX) + r"[ 　]*(" + "|".join(map(re.escape, STAMPS.values())) + ")?")
# A directive that was cut off, down to its first letters ("[ST")
_WORDS = ("STAMP", "スタンプ", "REACT", "リアクション")
_CUT_OFF_RE = re.compile(
    r"[\[［【]\s*(?:(?:" + "|".join(_WORDS) + r")\s*(?:[:：][^\n]*)?|"
    + "|".join(word[:end] for word in _WORDS for end in range(len(word)))
    + ")$",
    re.IGNORECASE,
)
_STAMP_IDS = {key.lower(): stamp for stamp, label in STAMPS.items() for key in (stamp, label)}
_REACTION_BY_CORE = {emoji.rstrip("\ufe0f"): emoji for emoji in REACTIONS}


def extract_directives(line: str) -> tuple[str, Optional[str], Optional[str]]:
    """Split a line into its text, the stamp to send and the reaction to add.

    Unknown names are dropped, and nothing that looks like a directive stays in the text.
    """
    stamp = emoji = None
    for kind, value in _DIRECTIVE_RE.findall(line):
        if kind.upper() in ("STAMP", "スタンプ"):
            stamp = stamp or _STAMP_IDS.get(value.lower())
        else:
            emoji = emoji or _REACTION_BY_CORE.get(value.rstrip("\ufe0f"))
    text = _DIRECTIVE_RE.sub("", line)
    for label in _TEXT_STAMP_RE.findall(text):
        stamp = stamp or _STAMP_IDS.get(label.lower())
    text = _CUT_OFF_RE.sub("", _TEXT_STAMP_RE.sub("", text))
    return text.strip(), stamp, emoji


def strip_directives(line: str) -> str:
    return extract_directives(line)[0]


def directive_guide(is_group: bool) -> str:
    """How to use stamps and reactions. Part of the system prompt, so it never varies by turn."""
    prefix = "名前: " if is_group else ""
    stamps = "、".join(f"{stamp}={label}" for stamp, label in STAMPS.items())
    return (
        "【スタンプとリアクション】\n"
        "気持ちを一目で伝えたいときだけ、台詞に添えて次の2つを使ってよい（毎回は使わず、台詞も必ず書くこと）。\n"
        f"- スタンプを送る: 単独の行に「{prefix}[STAMP:ID]」と書く。ID: {stamps}\n"
        f"- 相手の最後の発言にリアクションを付ける: 単独の行に「{prefix}[REACT:絵文字]」と書く。絵文字: {' '.join(REACTIONS)}"
    )


def stamp_path(stamp_id: str) -> Path:
    return STAMP_DIR / f"{stamp_id}.svg"
