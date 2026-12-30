"""Search across all chats, and windows of older messages to jump to."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.features import FeatureContext

_SNIPPET_BEFORE = 24
_SNIPPET_LENGTH = 110


def like_pattern(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def make_snippet(content: str, terms: list[str]) -> str:
    """One line of text around the first match."""
    text = " ".join(content.split())
    lowered = text.lower()
    hits = [i for i in (lowered.find(t.lower()) for t in terms) if i >= 0]
    start = max(0, min(hits, default=0) - _SNIPPET_BEFORE)
    snippet = text[start : start + _SNIPPET_LENGTH]
    return ("…" if start else "") + snippet + ("…" if start + _SNIPPET_LENGTH < len(text) else "")


def build_router(ctx: FeatureContext) -> APIRouter:
    router = APIRouter()
    db = ctx.db

    @router.get("/api/search")
    def search_messages(
        q: str = Query(max_length=200),
        character_id: Optional[int] = Query(default=None),
        before_id: Optional[int] = Query(default=None),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        # LIKE, not FTS5: its trigram index cannot find two-character words, which are the
        # norm in Japanese, and scanning 100,000 messages takes about 12 ms.
        terms = q.split()
        if not terms:
            return {"terms": [], "results": [], "has_more": False}
        where = ["m.content LIKE ? ESCAPE '\\'"] * len(terms)
        params: list[Any] = [like_pattern(t) for t in terms]
        for column, op, value in (("character_id", "=", character_id), ("id", "<", before_id)):
            if value is not None:
                where.append(f"m.{column} {op} ?")
                params.append(value)
        with db._lock, db._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT m.id, m.character_id, m.role, m.content, m.created_at,
                       c.name AS character_name, s.name AS sender_name
                FROM messages m
                JOIN characters c ON c.id = m.character_id
                LEFT JOIN characters s ON s.id = m.sender_character_id
                WHERE {" AND ".join(where)}
                ORDER BY m.id DESC LIMIT ?
                """,
                (*params, limit + 1),
            ).fetchall()
        results = [
            {
                "id": r["id"],
                "character_id": r["character_id"],
                "character_name": r["character_name"],
                "role": r["role"],
                "sender_name": r["sender_name"] or "",
                "snippet": make_snippet(r["content"], terms),
                "created_at": r["created_at"],
            }
            for r in rows[:limit]
        ]
        return {"terms": terms, "results": results, "has_more": len(rows) > limit}

    @router.get("/api/messages/around")
    def get_messages_around(
        message_id: int = Query(), size: int = Query(default=60, ge=1, le=200)
    ) -> dict[str, Any]:
        with db._lock, db._connect() as conn:
            row = conn.execute(
                "SELECT character_id FROM messages WHERE id = ?", (message_id,)
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="このメッセージは削除されています。")
        cid = int(row["character_id"])
        older = db.get_messages(cid, limit=size + 1, before_id=message_id + 1)
        newer = db.get_messages(cid, limit=size + 1, after_id=message_id)
        return {
            "character_id": cid,
            "messages": older[-size:] + newer[:size],
            "has_older": len(older) > size,
            "has_newer": len(newer) > size,
        }

    return router
