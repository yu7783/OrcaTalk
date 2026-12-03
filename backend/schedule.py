"""Schedule evaluation, read-lag timing, and typing-delay calculations."""

from __future__ import annotations

import random
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Optional

from backend.config import DEFAULT_SCHEDULE

WEEKDAY_NAMES_JA = ["月", "火", "水", "木", "金", "土", "日"]

_WEEKDAY_ALIAS = {
    "mon": 0,
    "monday": 0,
    "月": 0,
    "tue": 1,
    "tuesday": 1,
    "火": 1,
    "wed": 2,
    "wednesday": 2,
    "水": 2,
    "thu": 3,
    "thursday": 3,
    "木": 3,
    "fri": 4,
    "friday": 4,
    "金": 4,
    "sat": 5,
    "saturday": 5,
    "土": 5,
    "sun": 6,
    "sunday": 6,
    "日": 6,
}


@dataclass
class ScheduleContext:
    level: str
    context_text: str
    day_group: str
    weekday_ja: str
    time_str: str
    date_str: str
    slot_label: str
    time_bucket: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_hhmm_to_minutes(hhmm: str) -> int:
    """Convert 'HH:MM' (supporting up to '29:00') into minutes from midnight."""
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM format: {hhmm!r}")
    hours = int(parts[0])
    minutes = int(parts[1])
    if hours < 0 or hours > 29 or minutes < 0 or minutes > 59:
        raise ValueError(f"Out of range HH:MM value: {hhmm!r}")
    return hours * 60 + minutes


def resolve_now(debug_time_override: str = "") -> datetime:
    """Return current local datetime, or parse an optional debug time override.

    Supported override formats:
    - ISO datetime: '2026-11-29 02:00' or '2026-11-29T02:00'
    - Weekday + time: 'Mon 10:00', 'Sun 02:00', '土 23:30', '日 01:00'
    """
    raw = (debug_time_override or "").strip()
    if not raw:
        return datetime.now()

    # Try ISO format first
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            pass

    # Try weekday + HH:MM (e.g. "Sun 02:00" or "月 18:30")
    match = re.match(r"^([A-Za-z]+|[月火水木金土日])\s+(\d{1,2}):(\d{2})$", raw)
    if match:
        day_token = match.group(1).lower()
        weekday_idx = _WEEKDAY_ALIAS.get(day_token)
        if weekday_idx is not None:
            hour = int(match.group(2))
            minute = int(match.group(3))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                now = datetime.now()
                delta_days = weekday_idx - now.weekday()
                base_date = (now + timedelta(days=delta_days)).date()
                return datetime(base_date.year, base_date.month, base_date.day, hour, minute)

    return datetime.now()


def _infer_time_bucket(day_group: str, logical_minute: int) -> str:
    if day_group == "sunday" and logical_minute >= 24 * 60:
        return "sunday_late_night"
    if 5 * 60 <= logical_minute < 7 * 60:
        return "early_morning"
    if logical_minute >= 23 * 60:
        return "late_night"
    if day_group in ("saturday", "sunday") and logical_minute >= 7 * 60:
        return "weekend"
    if 7 * 60 <= logical_minute < 16 * 60 + 30:
        return "daytime"
    return "evening"


def evaluate_schedule(
    dt: datetime, schedules: dict[str, list[dict[str, Any]]] | None = None
) -> ScheduleContext:
    """Evaluate activity level and temporal context using 05:00-29:00 logical days."""
    active_schedules = schedules or DEFAULT_SCHEDULE

    if dt.hour < 5:
        logical_weekday = (dt.weekday() - 1) % 7
        logical_minute = (dt.hour + 24) * 60 + dt.minute
    else:
        logical_weekday = dt.weekday()
        logical_minute = dt.hour * 60 + dt.minute

    if logical_weekday < 5:
        day_group = "weekday"
    elif logical_weekday == 5:
        day_group = "saturday"
    else:
        day_group = "sunday"

    slots = active_schedules.get(day_group) or DEFAULT_SCHEDULE[day_group]
    matched_slot = None
    for slot in slots:
        try:
            start_min = parse_hhmm_to_minutes(slot["start"])
            end_min = parse_hhmm_to_minutes(slot["end"])
        except (KeyError, ValueError):
            continue
        if start_min <= logical_minute < end_min:
            matched_slot = slot
            break

    if matched_slot is None and slots:
        matched_slot = slots[0]

    level = (matched_slot or {}).get("level", "Medium")
    if level not in ("High", "Medium", "Low"):
        level = "Medium"

    context_text = (matched_slot or {}).get("context", "普段通りの時間帯。")
    slot_label = (matched_slot or {}).get("label", day_group)
    weekday_ja = WEEKDAY_NAMES_JA[dt.weekday()]
    time_bucket = _infer_time_bucket(day_group, logical_minute)

    return ScheduleContext(
        level=level,
        context_text=context_text,
        day_group=day_group,
        weekday_ja=weekday_ja,
        time_str=dt.strftime("%H:%M"),
        date_str=dt.strftime("%Y-%m-%d"),
        slot_label=slot_label,
        time_bucket=time_bucket,
    )


def calculate_read_lag(
    level: str, is_rally: bool, debug_fast_mode: bool
) -> tuple[float, bool]:
    """Calculate realistic wait duration before marking user messages as read.

    Returns (delay_seconds, was_delayed).
    """
    was_delayed = False
    if is_rally:
        delay = random.uniform(1.0, 4.0)
    elif level == "High":
        delay = random.uniform(2.0, 12.0)
    elif level == "Medium":
        delay = random.uniform(15.0, 90.0)
    else:  # Low
        if random.random() < 0.20:
            delay = random.uniform(10.0, 45.0)
        else:
            delay = random.uniform(180.0, 600.0)
            was_delayed = True

    if debug_fast_mode:
        delay = min(delay, random.uniform(1.4, 2.8))

    return round(delay, 2), was_delayed


def calculate_followup_debounce(base_delay: float, debug_fast_mode: bool) -> float:
    """Calculate how long to wait after an extra user burst message before reading."""
    if debug_fast_mode:
        debounce = random.uniform(0.25, 0.45)
    else:
        debounce = random.uniform(1.6, 2.6)
    if 0 < base_delay < 1.0:
        debounce = min(debounce, max(base_delay, 0.05))
    return round(debounce, 2)


def calculate_reading_pause(
    unread_texts: list[str],
    debug_fast_mode: bool,
    scale_hint: Optional[float] = None,
) -> float:
    """Calculate natural pause after marking messages read while reading before typing."""
    total_chars = sum(len(t) for t in unread_texts)
    if debug_fast_mode:
        pause = random.uniform(0.08, 0.16)
    else:
        pause = 0.45 + total_chars * 0.018 + random.uniform(-0.08, 0.22)
        pause = max(0.35, min(pause, 2.1))
    if scale_hint is not None and scale_hint < 0.25:
        pause = min(pause, 0.06)
    return round(pause, 2)


def calculate_typing_delay(text: str) -> float:
    """Calculate natural typing animation duration proportional to bubble length and tone."""
    stripped = text.strip()
    length = len(text)
    if len(stripped) <= 6:
        delay = random.uniform(0.55, 1.05)
    elif any(tok in stripped for tok in ("…", "...", "うーん", "えっと", "あの")):
        delay = 0.75 + length * 0.068 + random.uniform(0.25, 0.45)
    elif stripped.endswith(("！", "!", "？", "?")) or any(tok in stripped for tok in ("笑", "w")):
        delay = 0.7 + length * 0.048 + random.uniform(-0.15, 0.22)
    else:
        delay = 0.75 + length * 0.056 + random.uniform(-0.18, 0.28)
    return round(max(0.55, min(delay, 4.2)), 2)


def calculate_inter_bubble_gap(
    prev_text: str = "",
    next_text: str = "",
    speaker_changed: bool = False,
) -> float:
    """Pause between consecutive bubbles from the character."""
    prev_s = prev_text.strip()
    next_s = next_text.strip()
    if speaker_changed:
        gap = random.uniform(0.45, 1.05)
    elif prev_text and next_text and len(prev_s) <= 10 and len(next_s) <= 14:
        gap = random.uniform(0.24, 0.52)
    elif "…" in prev_s or "..." in prev_s or len(prev_s) >= 32:
        gap = random.uniform(0.55, 1.10)
    else:
        gap = random.uniform(0.32, 0.78)
    return round(gap, 2)


def get_proactive_probability(level: str, settings: dict[str, Any]) -> float:
    """Return proactive trigger probability for the given activity level."""
    mapping = {
        "High": float(settings.get("proactive_prob_high", 0.28)),
        "Medium": float(settings.get("proactive_prob_medium", 0.14)),
        "Low": float(settings.get("proactive_prob_low", 0.03)),
    }
    return max(0.0, min(1.0, mapping.get(level, 0.14)))
