"""Talk statistics, counted from the message table on every request."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Any, Iterable, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.features import FeatureContext

# A message after this long a silence in a talk counts as starting a conversation.
CONVERSATION_GAP_HOURS = 3


def longest_streak(days: Iterable[date]) -> int:
    best = run = 0
    previous: Optional[date] = None
    for day in sorted(days):
        run = run + 1 if previous is not None and (day - previous).days == 1 else 1
        best = max(best, run)
        previous = day
    return best


def current_streak(days: set[date], today: date) -> int:
    """Days in a row up to today; today may still be missing."""
    day = today if today in days else today - timedelta(days=1)
    run = 0
    while day in days:
        run += 1
        day -= timedelta(days=1)
    return run


def _bucket_start(day: date, unit: str) -> date:
    if unit == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1) if unit == "month" else day


def _next_bucket(day: date, unit: str) -> date:
    if unit == "month":
        return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return day + timedelta(days=7 if unit == "week" else 1)


def build_series(per_day: dict[date, Counter], start: date, end: date, unit: str) -> list[dict[str, Any]]:
    """Counts per day, week or month without holes; ``start`` of a point is its first day."""
    totals: dict[date, Counter] = {}
    bucket = _bucket_start(start, unit)
    while bucket <= end:
        totals[bucket] = Counter()
        bucket = _next_bucket(bucket, unit)
    for day, counts in per_day.items():
        totals[_bucket_start(day, unit)].update(counts)
    return [
        {"start": b.isoformat(), "user": c["user"], "assistant": c["assistant"]}
        for b, c in totals.items()
    ]


class _Talk:
    """Everything the two endpoints need about one range of messages."""

    def __init__(self, db: Any, start: Optional[date], end: Optional[date], character_id: Optional[int]) -> None:
        where, params = ["1"], []
        if character_id is not None:
            where.append("m.character_id = ?")
            params.append(character_id)
        span, span_params = ["1"], []
        if start is not None:
            span.append("created_at >= ?")
            span_params.append(start.isoformat())
        if end is not None:
            span.append("created_at < ?")
            span_params.append((end + timedelta(days=1)).isoformat())
        with db._lock, db._connect() as conn:
            hourly = conn.execute(
                f"""
                SELECT substr(created_at, 1, 13) AS hour, role,
                       COALESCE(sender_character_id, character_id) AS speaker_id,
                       COUNT(*) AS bubbles, SUM(CASE WHEN content LIKE '[スタンプ]%' AND json_extract(metadata_json, '$.stamp') IS NOT NULL
                                THEN 0 ELSE LENGTH(content) END) AS chars
                FROM messages m
                WHERE {" AND ".join(where)} AND {" AND ".join(span)}
                GROUP BY 1, 2, 3
                """,
                (*params, *span_params),
            ).fetchall()
            # The silence is measured before the range is applied, or its first message
            # would always look like a new conversation.
            starts = conn.execute(
                f"""
                SELECT role, COUNT(*) AS n FROM (
                    SELECT role, created_at,
                           LAG(created_at) OVER (PARTITION BY character_id ORDER BY id) AS previous
                    FROM messages m WHERE {" AND ".join(where)}
                )
                WHERE {" AND ".join(span)} AND (
                    previous IS NULL OR (julianday(created_at) - julianday(previous)) * 24 >= ?
                )
                GROUP BY role
                """,
                (*params, *span_params, CONVERSATION_GAP_HOURS),
            ).fetchall()

        self.totals = {role: {"messages": 0, "chars": 0} for role in ("user", "assistant")}
        self.per_day: dict[date, Counter] = {}
        self.heat = [[0] * 24 for _ in range(7)]  # [Monday = 0][hour]
        speakers: dict[int, Counter] = {}
        for r in hourly:
            day, hour = date.fromisoformat(r["hour"][:10]), int(r["hour"][11:13])
            role = "user" if r["role"] == "user" else "assistant"
            self.totals[role]["messages"] += r["bubbles"]
            self.totals[role]["chars"] += r["chars"]
            self.per_day.setdefault(day, Counter())[role] += r["bubbles"]
            self.heat[day.weekday()][hour] += r["bubbles"]
            if role == "assistant":
                speakers.setdefault(r["speaker_id"], Counter()).update(
                    messages=r["bubbles"], chars=r["chars"]
                )
        self.user_days = {d for d, c in self.per_day.items() if c["user"]}
        by_role = {r["role"]: r["n"] for r in starts}
        self.conversations = {
            "user": by_role.get("user", 0),
            "assistant": by_role.get("assistant", 0),
            "gap_hours": CONVERSATION_GAP_HOURS,
        }

        names = {c["id"]: c for c in db.list_characters()} if speakers else {}
        self.ranking = [
            {
                "character_id": cid,
                "name": names[cid]["name"] if cid in names else "削除したキャラ",
                "messages": c["messages"],
                "chars": c["chars"],
            }
            for cid, c in sorted(speakers.items(), key=lambda kv: (-kv[1]["messages"], kv[0]))
        ]


def _years(db: Any) -> list[int]:
    with db._lock, db._connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT substr(created_at, 1, 4) AS y FROM messages ORDER BY y DESC"
        ).fetchall()
    return [int(r["y"]) for r in rows]


def build_router(ctx: FeatureContext) -> APIRouter:
    router = APIRouter()
    db = ctx.db

    @router.get("/api/stats")
    def get_stats(
        start: Optional[date] = Query(default=None, alias="from"),
        end: Optional[date] = Query(default=None, alias="to"),
        character_id: Optional[int] = Query(default=None),
    ) -> dict[str, Any]:
        if character_id is not None and not db.get_character(character_id):
            raise HTTPException(status_code=404, detail="Character not found")
        today = date.today()
        talk = _Talk(db, start, end, character_id)
        series: dict[str, Any] = {"unit": "day", "points": []}
        if talk.per_day:
            first = max(min(talk.per_day), start or date.min)
            last = max(max(talk.per_day), min(end or today, today))
            days = (last - first).days + 1
            unit = "day" if days <= 62 else "week" if days <= 400 else "month"
            series = {"unit": unit, "points": build_series(talk.per_day, first, last, unit)}
        return {
            "totals": talk.totals,
            "days_talked": len(talk.user_days),
            "streak": {
                "current": current_streak(talk.user_days, today),
                "longest": longest_streak(talk.user_days),
            },
            "conversations": talk.conversations,
            "series": series,
            "heat": talk.heat,
            "ranking": talk.ranking,
            "years": _years(db),
        }

    @router.get("/api/stats/year/{year}")
    def get_year(year: int) -> dict[str, Any]:
        if not 1970 <= year <= 9998:
            raise HTTPException(status_code=422, detail="年の指定が正しくありません。")
        first, last = date(year, 1, 1), date(year, 12, 31)
        talk = _Talk(db, first, last, None)
        busiest = max(talk.per_day.items(), key=lambda kv: (kv[1].total(), kv[0]), default=None)
        hours = [sum(day[h] for day in talk.heat) for h in range(24)]
        return {
            "year": year,
            "totals": talk.totals,
            "days_talked": len(talk.user_days),
            "longest_streak": longest_streak(talk.user_days),
            "conversations": talk.conversations,
            "months": build_series(talk.per_day, first, last, "month"),
            "busiest_day": busiest
            and {"date": busiest[0].isoformat(), "messages": busiest[1].total()},
            "busiest_hour": hours.index(max(hours)) if any(hours) else None,
            "ranking": talk.ranking,
        }

    return router
