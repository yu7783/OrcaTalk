"""Local-LLM-safe text attachment helpers, directive parsing, and disk storage."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any, Optional


ALLOWED_ATTACHMENT_EXTS = {".md", ".txt", ".csv", ".json"}
MIME_BY_EXT = {
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}
MAX_ATTACHMENT_CHARS = 3500
MAX_ATTACHMENT_BYTES = 16384

_FILE_DIRECTIVE_RE = re.compile(
    r"[\[【]\s*(?:FILE|ATTACH|ファイル)\s*[:：]\s*([^\]】\n|｜]+?)"
    r"(?:\s*[|｜]\s*([^\]】\n]*?))?\s*[\]】]",
    re.IGNORECASE,
)
_LEAKED_FILE_TAG_RE = re.compile(
    r"[\[【]\s*(?:FILE|ATTACH|ファイル)\s*[:：][^\n]*$",
    re.IGNORECASE,
)
_EXPLICIT_FILE_WORD_RE = re.compile(
    r"(?:\.md|\.txt|\.csv|\.json|mdファイル|txtファイル|csvファイル|jsonファイル|"
    r"マークダウン|markdown|テキストファイル|添付ファイル|ファイルに|ファイルで|"
    r"添付して|ファイル化|txtで|mdで)",
    re.IGNORECASE,
)
_SEND_ACTION_RE = re.compile(
    r"(?:送っ|おくっ|作っ|つくっ|書い|かい|まとめ|渡|わた|出し|だして|して|くれ|ほしい|お願い|頂戴|ちょうだい)"
)
_STRUCTURED_DOC_HINT_RE = re.compile(
    r"(?:メモ|チェックリスト|リスト|一覧|議事録|レシピ|まとめ|報告書|企画書|仕様書|計画表|手順書|"
    r"買い物リスト|レシート整理|ToDo|TODO|スケジュール表|献立|台本)"
)
_THOUGHT_BLOCK_RE = re.compile(
    r"<\|channel>thought.*?<channel\|>|"
    r"<think>.*?</think>|"
    r"<thought>.*?</thought>|"
    r"<\|thought\|>.*?<\|/thought\|>|"
    r"<context>.*?</context>|"
    r"<reminder>.*?</reminder>",
    re.DOTALL,
)
_PREAMBLE_LINE_RE = re.compile(
    r"^(?:はい|了解(?:しました|です)|わかりました|かしこまりました|作成しました|まとめました|こちら(?:です|になります))[^#\n]{0,40}[。！!：:]*$"
)


def sanitize_filename(raw_name: str, default_ext: str = ".md") -> tuple[str, str]:
    """Return a safe (filename, ext) restricted to ALLOWED_ATTACHMENT_EXTS."""
    fallback_ext = default_ext.lower() if default_ext.lower() in ALLOWED_ATTACHMENT_EXTS else ".md"
    cleaned = (raw_name or "").strip().strip("'\"`「」『』<>")
    cleaned = cleaned.replace("\\", "/").split("/")[-1]
    cleaned = cleaned.replace("..", "")
    cleaned = re.sub(r'[:*?"<>|\x00-\x1f]+', "_", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")

    if not cleaned:
        return f"memo{fallback_ext}", fallback_ext

    p = Path(cleaned)
    ext = p.suffix.lower()
    stem = p.stem if ext else cleaned
    if ext not in ALLOWED_ATTACHMENT_EXTS:
        ext = fallback_ext
        if p.suffix:
            stem = cleaned[: -len(p.suffix)] or cleaned

    stem = stem.strip(" ._-") or "memo"
    max_stem_len = max(8, 60 - len(ext))
    if len(stem) > max_stem_len:
        stem = stem[:max_stem_len].rstrip(" ._-") or "memo"
    return f"{stem}{ext}", ext


def strip_leaked_file_tags(text: str) -> str:
    """Strip complete or truncated [FILE: ...] tags so raw directives never leak into bubbles."""
    no_full = _FILE_DIRECTIVE_RE.sub("", text)
    no_leak = _LEAKED_FILE_TAG_RE.sub("", no_full)
    return no_leak.strip()


def extract_file_directive(line: str) -> tuple[str, Optional[dict[str, str]]]:
    """Extract a single [FILE: name | purpose] directive from a chat line cleanly."""
    raw = (line or "").strip()
    if not raw:
        return "", None

    match = _FILE_DIRECTIVE_RE.search(raw)
    if not match:
        return strip_leaked_file_tags(raw), None

    raw_name = (match.group(1) or "").strip()
    purpose = (match.group(2) or "").strip()
    filename, ext = sanitize_filename(raw_name, default_ext=".md")
    clean_text = strip_leaked_file_tags(raw)
    return clean_text, {"filename": filename, "ext": ext, "purpose": purpose}


def detect_attachment_intent(user_text: str) -> tuple[bool, bool, str]:
    """Return (is_hint, is_explicit_file_request, preferred_ext) for a user message."""
    text = (user_text or "").strip()
    if not text:
        return False, False, ".md"

    lower = text.lower()
    if ".txt" in lower or "txt" in lower or "テキストファイル" in text:
        pref_ext = ".txt"
    elif ".csv" in lower or "csv" in lower:
        pref_ext = ".csv"
    elif ".json" in lower or "json" in lower:
        pref_ext = ".json"
    else:
        pref_ext = ".md"

    has_file_word = bool(_EXPLICIT_FILE_WORD_RE.search(text))
    has_send_verb = bool(_SEND_ACTION_RE.search(text))
    is_explicit = bool(
        has_file_word
        and (has_send_verb or any(tok in lower for tok in ("添付", ".md", ".txt", ".csv", ".json")))
    )
    is_hint = bool(is_explicit or _STRUCTURED_DOC_HINT_RE.search(text))
    return is_hint, is_explicit, pref_ext


def clean_generated_file_content(
    raw_text: str, ext: str = ".md", max_chars: int = MAX_ATTACHMENT_CHARS
) -> str:
    """Clean LLM-authored document text, unwrapping code fences and capping size safely."""
    text = _THOUGHT_BLOCK_RE.sub("", raw_text or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""

    # Drop a single accidental conversational preamble line before unwrapping fences
    lines = text.splitlines()
    if len(lines) >= 2 and _PREAMBLE_LINE_RE.match(lines[0].strip()):
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines = lines[1:]
        text = "\n".join(lines).strip()

    # Unwrap outer triple-backtick fence if the LLM wrapped the whole document
    fence_match = re.match(
        r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```\s*$", text, flags=re.DOTALL
    )
    if fence_match:
        text = fence_match.group(1).strip()
    elif text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    if not text:
        return ""

    cap_chars = max(400, min(int(max_chars), MAX_ATTACHMENT_CHARS))
    if len(text) > cap_chars:
        cut = text[:cap_chars]
        nl = cut.rfind("\n")
        if nl >= cap_chars // 2:
            cut = cut[:nl]
        text = cut.rstrip()

    encoded = text.encode("utf-8")
    if len(encoded) > MAX_ATTACHMENT_BYTES:
        text = encoded[:MAX_ATTACHMENT_BYTES].decode("utf-8", errors="ignore").rstrip()

    return text


def summarize_attachment(content: str, fallback: str = "") -> tuple[str, str]:
    """Return (compact_summary <= 90 chars, card_preview <= 200 chars)."""
    lines: list[str] = []
    for raw in (content or "").splitlines():
        stripped = raw.strip()
        if not stripped or re.fullmatch(r"[-=*_`]{3,}", stripped):
            continue
        clean = re.sub(r"^#{1,6}\s*", "", stripped)
        clean = re.sub(r"^[-*+]\s+(?:\[[ xX]\]\s*)?", "", clean)
        clean = re.sub(r"[*_`]+", "", clean).strip()
        if clean:
            lines.append(clean)

    summary_src = lines[0] if lines else (fallback.strip() or "テキスト資料")
    if len(summary_src) > 88:
        summary_src = summary_src[:85].rstrip() + "..."

    preview_lines = lines[:3]
    preview = "\n".join(preview_lines) if preview_lines else summary_src
    if len(preview) > 195:
        preview = preview[:192].rstrip() + "..."
    return summary_src, preview


class AttachmentStore:
    """Thread/async-safe UTF-8 file store rooted in <db_dir>/attachments."""

    def __init__(self, attachments_dir: Path | str) -> None:
        self.attachments_dir = Path(attachments_dir)

    def save_text(
        self,
        filename: str,
        content: str,
        *,
        default_ext: str = ".md",
        summary_fallback: str = "",
    ) -> dict[str, Any]:
        clean_name, ext = sanitize_filename(filename, default_ext=default_ext)
        cleaned_body = clean_generated_file_content(content, ext=ext)
        if not cleaned_body:
            raise ValueError("Attachment content is empty after sanitization")

        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        att_id = uuid.uuid4().hex[:16]
        stored_name = f"{att_id}{ext}"
        target = self.attachments_dir / stored_name
        raw_bytes = cleaned_body.encode("utf-8")
        target.write_bytes(raw_bytes)

        summary, preview = summarize_attachment(cleaned_body, fallback=summary_fallback)
        mime_type = MIME_BY_EXT.get(ext, "text/plain; charset=utf-8")
        return {
            "id": att_id,
            "filename": clean_name,
            "stored_name": stored_name,
            "ext": ext,
            "mime_type": mime_type,
            "size_bytes": len(raw_bytes),
            "summary": summary,
            "preview": preview,
            "url": f"/api/attachments/{att_id}",
        }

    def _safe_path(self, stored_name: str) -> Optional[Path]:
        if not stored_name or "/" in stored_name or "\\" in stored_name or ".." in stored_name:
            return None
        base = self.attachments_dir.resolve()
        candidate = (base / stored_name).resolve()
        if candidate.parent != base:
            return None
        return candidate

    def read_text(
        self, stored_name: str, max_chars: Optional[int] = None
    ) -> Optional[str]:
        path = self._safe_path(stored_name)
        if path is None or not path.is_file():
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        if max_chars is not None and len(text) > max_chars:
            return text[:max_chars].rstrip() + "..."
        return text

    def delete_file(self, stored_name: str) -> None:
        path = self._safe_path(stored_name)
        if path is not None and path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
