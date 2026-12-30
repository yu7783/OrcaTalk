"""What is read aloud, in what pieces, and how characters sound by default.

frontend/js/features/speech.js follows the same rules.
"""

from __future__ import annotations

import re

_URL = re.compile(r"(?:https?://|www\.)[^\s\u3000-\u30ff\u4e00-\u9fff]+", re.IGNORECASE)
_SYMBOLS = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\u20e3\U000e0020-\U000e007f*_`#~|<>]"
)
_JAPANESE = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")
_SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]*|[。！？!?]+")
_WORD = re.compile(r"\w")
MAX_CHUNK = 120

# (pitch, rate) so that characters can be told apart even when only one voice is installed.
_TONES = ((1.0, 1.0), (1.25, 1.05), (0.8, 0.95), (1.4, 1.0), (0.9, 1.08), (1.12, 0.94), (0.7, 1.0))


def clean_text(text: str) -> str:
    """The speakable part: no links, emoji or markup. Empty if nothing is left to say."""
    text = _SYMBOLS.sub(" ", _URL.sub(" ", text))
    text = "\n".join(" ".join(line.split()) for line in text.splitlines()).strip()
    return text if _WORD.search(text) else ""


def split_text(text: str) -> list[str]:
    """Pieces of at most MAX_CHUNK characters, cut at sentence ends where possible."""
    chunks: list[str] = []
    current = ""
    for sentence in _SENTENCE.findall(text):
        while len(sentence) > MAX_CHUNK:
            cut = max(sentence.rfind(c, 0, MAX_CHUNK) for c in "、, ") + 1 or MAX_CHUNK
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:cut])
            sentence = sentence[cut:]
        if len(current) + len(sentence) > MAX_CHUNK:
            chunks.append(current)
            current = ""
        current += sentence
    chunks.append(current)
    return [c.strip() for c in chunks if _WORD.search(c)]


def is_japanese(text: str) -> bool:
    return bool(_JAPANESE.search(text))


def default_tone(character_id: int) -> tuple[float, float]:
    """Pitch and rate, where 1.0 is the unchanged voice."""
    return _TONES[character_id % len(_TONES)]
