"""Real-time OrcaTalk chat orchestrator: read lag, batching, Producer-Consumer streaming, and proactive triggers."""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Callable, Optional

from fastapi import WebSocket

from backend.attachments import (
    AttachmentStore,
    clean_generated_file_content,
    detect_attachment_intent,
    extract_file_directive,
    sanitize_filename,
    strip_leaked_file_tags,
)
from backend.database import Database, utc_or_local_iso
from backend.generation_queue import (
    PRIORITY_MANUAL,
    PRIORITY_PROACTIVE,
    PRIORITY_SOCIAL,
    PRIORITY_USER,
    GenerationQueue,
    GenerationQueueCancelled,
)
from backend.llm_client import (
    ContextSizeExceededError,
    LLMClient,
    format_llm_error,
    is_retryable_pre_token_error,
    reserve_output_tokens,
)
from backend.prompt_builder import (
    build_attachment_messages,
    build_chat_messages,
    estimate_messages_tokens,
    fit_messages_to_context,
)
from backend.rag import strip_data_rag_directives
from backend.schedule import (
    calculate_followup_debounce,
    calculate_inter_bubble_gap,
    calculate_read_lag,
    calculate_reading_pause,
    calculate_typing_delay,
    evaluate_schedule,
    get_proactive_probability,
    resolve_now,
)
from backend.stamps import extract_directives, stamp_of, stamp_text, strip_directives
from backend.social_network import (
    detect_consultation_request,
    detect_conversation_share,
    find_mentioned_characters,
    match_open_request_action,
    pick_cross_char_consult_seed,
)


class _ThoughtFilter:
    """Strips <thought>...</thought> or <|thought|>...<|/thought|> blocks across streaming chunks."""

    _TAG_PAIRS = (
        ("<|channel>thought", "<channel|>"),
        ("<think>", "</think>"),
        ("<thought>", "</thought>"),
        ("<|thought|>", "<|/thought|>"),
        ("<context>", "</context>"),
        ("<reminder>", "</reminder>"),
    )

    def __init__(self) -> None:
        self._closing: Optional[str] = None
        self._carry: str = ""

    def feed(self, chunk: str) -> str:
        data = self._carry + chunk
        self._carry = ""
        out: list[str] = []

        while data:
            if self._closing is not None:
                end_idx = data.find(self._closing)
                if end_idx != -1:
                    data = data[end_idx + len(self._closing) :]
                    self._closing = None
                    continue
                keep = len(self._closing) - 1
                if keep > 0 and len(data) > keep:
                    self._carry = data[-keep:]
                else:
                    self._carry = data
                break

            earliest_idx = -1
            chosen_pair: Optional[tuple[str, str]] = None
            for open_tag, close_tag in self._TAG_PAIRS:
                idx = data.find(open_tag)
                if idx != -1 and (earliest_idx == -1 or idx < earliest_idx):
                    earliest_idx = idx
                    chosen_pair = (open_tag, close_tag)

            if chosen_pair is not None:
                out.append(data[:earliest_idx])
                self._closing = chosen_pair[1]
                data = data[earliest_idx + len(chosen_pair[0]) :]
                continue

            # Hold trailing partial opening tag prefix if any
            max_hold = 0
            for open_tag, _ in self._TAG_PAIRS:
                max_len = min(len(open_tag) - 1, len(data))
                for k in range(max_len, 0, -1):
                    if data.endswith(open_tag[:k]):
                        if k > max_hold:
                            max_hold = k
                        break
            if max_hold > 0:
                out.append(data[:-max_hold])
                self._carry = data[-max_hold:]
            else:
                out.append(data)
            break

        return "".join(out)

    def flush(self) -> str:
        if self._closing is not None:
            self._carry = ""
            return ""
        rest = self._carry
        self._carry = ""
        return rest


_BOLD_ASTERISK_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_NARRATION_ASTERISK_RE = re.compile(r"(?:\*[^*\n]{1,60}\*|＊[^＊\n]{1,60}＊)")
_PURE_PAREN_LINE_RE = re.compile(r"^(?:（[^（）]{1,60}）|\([^()]{1,60}\))$")
_LEADING_PAREN_STAGE_RE = re.compile(r"^(?:（[^（）\n、。！？]{1,16}）|\([^()\n,.!?]{1,16}\))\s*")
_STRAY_TAG_RE = re.compile(r"</?(?:context|reminder|think|thought)>")
# The model's own planning notes, e.g. "*   Tone: polite" or "*   *Draft 2 (Dessert):*". They can
# spill into the reply when the thinking budget runs out before the notes are finished.
_PLANNING_NOTE_RE = re.compile(
    r"^\s*(?:\*\s{2,}[\"'(]?[A-Za-z]|(?:\*\s+)?\*[A-Za-z][^*\n]{1,100}:\*(?!\*))"
)


# A character sends no stamp while one is among its last bubbles, and does not react again
# while one of the user's last messages carries its reaction.
_STAMP_REST_BUBBLES = 8
_REACTION_REST_MESSAGES = 3

# How long a line may take to write before the typing indicator appears
_TYPING_INDICATOR_AFTER_SECONDS = 0.5


class _PlanningNotesSpilled(Exception):
    """The reply opened with planning notes, so nothing in it was meant for the user."""


def _sanitize_bubble(line: str, *, keep_directives: bool = False) -> str:
    """Remove leaked prompt tags, markdown narration (*...*), or stage-direction wrappers."""
    text = _STRAY_TAG_RE.sub("", line).strip()
    text = strip_data_rag_directives(text)
    if not keep_directives:
        text = strip_directives(strip_leaked_file_tags(text))
    if not text or _PURE_PAREN_LINE_RE.match(text):
        return ""
    # **emphasis** is dialogue; only *single asterisks* mark narration.
    text = _BOLD_ASTERISK_RE.sub(r"\1", text)
    text = _NARRATION_ASTERISK_RE.sub("", text).strip()
    text = _LEADING_PAREN_STAGE_RE.sub("", text).strip()
    if not text or _PURE_PAREN_LINE_RE.match(text):
        return ""
    if (
        text.startswith("「")
        and text.endswith("」")
        and text.count("「") == 1
        and text.count("」") == 1
    ):
        inner = text[1:-1].strip()
        if inner:
            text = inner
    return text


# Stands in for a stamp or reaction, so that "name:" still counts as a spoken line
_DIRECTIVE_MARK = "\u2063"

_GROUP_LINE_RE = re.compile(r"^(?:【([^】\n]{1,24})】|([^:：\n]{1,20}))[:：]\s*(.+)$")


def _parse_group_speaker_line(
    line: str,
    members: list[dict[str, Any]],
    default_member: dict[str, Any],
    *,
    keep_directives: bool = False,
    user_name: str = "あなた",
) -> tuple[dict[str, Any], str]:
    """Match 'メンバー名: 台詞' prefix to the corresponding group member, returning (member, clean_text)."""
    stripped = line.strip()
    norm_line = re.sub(r"[\s　・]+", "", stripped).lower()
    if norm_line:
        for m in members:
            m_norm = re.sub(r"[\s　・]+", "", m["name"]).lower()
            if norm_line == m_norm:
                return m, ""

    match = _GROUP_LINE_RE.match(stripped)
    if not match:
        return default_member, stripped

    speaker_token = (match.group(1) or match.group(2) or "").strip()
    norm_tok = re.sub(r"[\s　・]+", "", speaker_token).lower()
    norm_user = re.sub(r"[\s　・]+", "", user_name or "あなた").lower()
    is_member_name = any(
        re.sub(r"[\s　・]+", "", m["name"]).lower() == norm_tok for m in members
    )
    if not is_member_name and norm_tok in {norm_user, "あなた", "ユーザー", "user"}:
        return default_member, ""

    dialogue = _sanitize_bubble(
        match.group(3) or "", keep_directives=keep_directives
    )
    if not dialogue:
        return default_member, ""

    matched: Optional[dict[str, Any]] = None
    # Exact match first
    for m in members:
        m_norm = re.sub(r"[\s　・]+", "", m["name"]).lower()
        if m_norm == norm_tok:
            matched = m
            break
    # Suffix / partial match (e.g. 'ミナト' -> '星見 ミナト')
    if matched is None and len(norm_tok) >= 2:
        for m in members:
            m_norm = re.sub(r"[\s　・]+", "", m["name"]).lower()
            if m_norm.endswith(norm_tok) or norm_tok in m_norm:
                matched = m
                break

    if matched is not None:
        return matched, dialogue
    # Unknown speaker token: keep full sanitized line under default_member unless clearly formatting noise
    return default_member, stripped


class ConnectionManager:
    """Manages active WebSocket clients and broadcasts real-time events."""

    def __init__(self) -> None:
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.active_connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def close_all(self) -> None:
        """Drop every client. They reconnect on their own and fetch the current state."""
        for ws in list(self.active_connections):
            self.disconnect(ws)
            try:
                await ws.close(code=1012)
            except Exception:
                pass


class ChatEngine:
    """Central coordinator for passive read-lag/batching, streaming bubbles, and proactive chat."""

    def __init__(
        self,
        db: Database,
        llm_client: Optional[LLMClient] = None,
        ws_manager: Optional[ConnectionManager] = None,
        typing_delay_fn: Callable[[str], float] = calculate_typing_delay,
        inter_bubble_gap_fn: Callable[[], float] = calculate_inter_bubble_gap,
        generation_queue: Optional[GenerationQueue] = None,
        max_concurrent_generations: int = 1,
    ) -> None:
        self.db = db
        self.llm_client = llm_client or LLMClient()
        self.ws_manager = ws_manager or ConnectionManager()
        self._typing_delay_fn = typing_delay_fn
        self._gap_fn = inter_bubble_gap_fn
        self.generation_queue = generation_queue or GenerationQueue(
            max_concurrency=max_concurrent_generations
        )
        self._llm_not_ready_logged: bool = False

        self._reply_locks: dict[int, asyncio.Lock] = {}
        self._pending_read_tasks: dict[int, asyncio.Task[None]] = {}
        self.typing_state: dict[int, bool] = {}
        self.pending_read_info: dict[int, dict[str, Any]] = {}
        self.debug_logs: deque[dict[str, Any]] = deque(maxlen=100)
        self._last_proactive_check: Optional[datetime] = None

        self._phase: dict[int, str] = {}
        self._read_deadline: dict[int, float] = {}
        self._read_base_delay: dict[int, float] = {}
        self._wakeup_events: dict[int, asyncio.Event] = {}
        self._interrupt_events: dict[int, asyncio.Event] = {}
        self._proactive_active: dict[int, bool] = {}
        self._last_stream_interrupted: dict[int, bool] = {}
        self._social_callback_tasks: dict[int, asyncio.Task[None]] = {}
        self._group_aftertalk_tasks: dict[int, asyncio.Task[None]] = {}
        self._boost_spoken_order: deque[int] = deque(maxlen=64)
        self._boost_kickoff_task: Optional[asyncio.Task[None]] = None
        self.is_paused = False
        self.data_epoch = 0  # changes when all data was replaced, so clients reload everything
        self.attachment_store = AttachmentStore(self.db.db_path.parent / "attachments")

    def _read_attachment_excerpt(self, att_id: str) -> Optional[str]:
        rec = self.db.get_attachment(att_id)
        if not rec:
            return None
        return self.attachment_store.read_text(rec["stored_name"], max_chars=450)

    def _get_lock(self, character_id: int) -> asyncio.Lock:
        if character_id not in self._reply_locks:
            self._reply_locks[character_id] = asyncio.Lock()
        return self._reply_locks[character_id]

    def _get_wakeup_event(self, character_id: int) -> asyncio.Event:
        ev = self._wakeup_events.get(character_id)
        if ev is None:
            ev = asyncio.Event()
            self._wakeup_events[character_id] = ev
        return ev

    def _get_interrupt_event(self, character_id: int) -> asyncio.Event:
        ev = self._interrupt_events.get(character_id)
        if ev is None:
            ev = asyncio.Event()
            self._interrupt_events[character_id] = ev
        return ev

    @staticmethod
    async def _interruptible_sleep(
        seconds: float, event: Optional[asyncio.Event]
    ) -> bool:
        """Sleep up to ``seconds``, returning True early if ``event`` is set."""
        if seconds <= 0:
            return bool(event and event.is_set())
        if event is None:
            await asyncio.sleep(seconds)
            return False
        if event.is_set():
            return True
        try:
            await asyncio.wait_for(event.wait(), timeout=seconds)
            return True
        except asyncio.TimeoutError:
            return False

    async def _log_debug(self, event: str, detail: Optional[dict[str, Any]] = None) -> None:
        entry = {
            "ts": datetime.now().strftime("%H:%M:%S"),
            "event": event,
            "detail": detail or {},
        }
        self.debug_logs.append(entry)
        await self.ws_manager.broadcast({"type": "debug_log", "entry": entry})

    def get_debug_logs(self) -> list[dict[str, Any]]:
        return list(self.debug_logs)

    def _has_active_passive_replies(self) -> bool:
        return any(not task.done() for task in self._pending_read_tasks.values())

    async def _is_llm_ready(self, settings: dict[str, Any]) -> bool:
        if not hasattr(self.llm_client, "check_ready"):
            return True
        ready, reason = await self.llm_client.check_ready(settings)
        if not ready:
            if not self._llm_not_ready_logged:
                self._llm_not_ready_logged = True
                await self._log_debug(
                    "AIエンジン準備待ちのためバックグラウンド生成をスキップ",
                    {"reason": reason},
                )
            return False
        self._llm_not_ready_logged = False
        return True

    async def cancel_pending_tasks(
        self, character_id: Optional[int] = None
    ) -> None:
        if character_id is None:
            self.generation_queue.cancel_all()
            for cid, task in list(self._pending_read_tasks.items()):
                self._get_interrupt_event(cid).set()
                if not task.done():
                    task.cancel()
            for ev in self._interrupt_events.values():
                ev.set()
            for stask in list(self._social_callback_tasks.values()):
                if not stask.done():
                    stask.cancel()
            self._social_callback_tasks.clear()
            for gtask in list(self._group_aftertalk_tasks.values()):
                if not gtask.done():
                    gtask.cancel()
            self._group_aftertalk_tasks.clear()
            if self._boost_kickoff_task and not self._boost_kickoff_task.done():
                self._boost_kickoff_task.cancel()
            self._boost_kickoff_task = None
            self._pending_read_tasks.clear()
            self.pending_read_info.clear()
            self._phase.clear()
            self._read_deadline.clear()
            self._read_base_delay.clear()
            return

        self._get_interrupt_event(character_id).set()
        stask = self._social_callback_tasks.pop(character_id, None)
        if stask and not stask.done():
            stask.cancel()
        gtask = self._group_aftertalk_tasks.pop(character_id, None)
        if gtask and not gtask.done():
            gtask.cancel()
        task = self._pending_read_tasks.pop(character_id, None)
        if task and not task.done():
            task.cancel()
        self.pending_read_info.pop(character_id, None)
        self._phase[character_id] = "idle"
        self._read_deadline.pop(character_id, None)
        self._read_base_delay.pop(character_id, None)

    @asynccontextmanager
    async def paused(self) -> AsyncIterator[None]:
        """Stop every reply and background generation while all data is being replaced."""
        self.is_paused = True
        try:
            tasks = [
                *self._pending_read_tasks.values(),
                *self._social_callback_tasks.values(),
                *self._group_aftertalk_tasks.values(),
                *([self._boost_kickoff_task] if self._boost_kickoff_task else []),
            ]
            await self.cancel_pending_tasks()
            await asyncio.gather(*tasks, return_exceptions=True)
            deadline = time.monotonic() + 10
            while self.generation_queue.active_count or any(self._proactive_active.values()):
                if time.monotonic() > deadline:
                    raise RuntimeError("生成処理を止められませんでした。少し待ってからもう一度試してください。")
                await asyncio.sleep(0.05)
            yield
            self._boost_spoken_order.clear()
            self.typing_state.clear()
            self.data_epoch += 1
        finally:
            self.is_paused = False

    def get_boost_state(
        self, settings: dict[str, Any], now: Optional[datetime] = None
    ) -> dict[str, Any]:
        raw_until = (settings.get("boost_until") or "").strip()
        target_cid = settings.get("boost_character_id")
        interval_min = max(0.33, float(settings.get("boost_interval_minutes", 3.0)))
        if not raw_until:
            return {
                "active": False,
                "remaining_minutes": 0.0,
                "until": "",
                "character_id": None,
                "interval_minutes": interval_min,
            }
        try:
            until_dt = datetime.fromisoformat(raw_until)
        except ValueError:
            return {
                "active": False,
                "remaining_minutes": 0.0,
                "until": "",
                "character_id": None,
                "interval_minutes": interval_min,
            }
        current = now or datetime.now()
        if until_dt <= current:
            return {
                "active": False,
                "remaining_minutes": 0.0,
                "until": raw_until,
                "character_id": int(target_cid) if target_cid is not None else None,
                "interval_minutes": interval_min,
            }
        rem_min = round((until_dt - current).total_seconds() / 60.0, 1)
        return {
            "active": True,
            "remaining_minutes": rem_min,
            "until": raw_until,
            "character_id": int(target_cid) if target_cid is not None else None,
            "interval_minutes": interval_min,
        }

    def get_live_status(self, character_id: Optional[int] = None) -> dict[str, Any]:
        settings = self.db.get_settings()
        schedules = self.db.get_schedules()
        char = (
            self.db.get_character(character_id) if character_id is not None else None
        ) or self.db.get_active_character()
        cid = char["id"]
        now_sched = resolve_now(settings.get("debug_time_override", ""))
        sched_ctx = evaluate_schedule(now_sched, schedules)
        state = self.db.get_runtime_state(cid)
        boost = self.get_boost_state(settings)
        boost_char_name = ""
        if boost["character_id"] is not None:
            bc = self.db.get_character(boost["character_id"])
            boost_char_name = bc["name"] if bc else ""

        cooldown_min = (
            float(settings.get("group_proactive_cooldown_minutes", 20))
            if char.get("is_group")
            else float(settings.get("proactive_cooldown_minutes", 75))
        )
        cooldown_remaining_min = 0.0
        if state.get("last_interaction_at"):
            try:
                last_dt = datetime.fromisoformat(state["last_interaction_at"])
                elapsed_min = (datetime.now() - last_dt).total_seconds() / 60.0
                cooldown_remaining_min = max(0.0, round(cooldown_min - elapsed_min, 1))
            except ValueError:
                pass

        return {
            "character_id": cid,
            "schedule": sched_ctx.to_dict(),
            "typing": bool(self.typing_state.get(cid, False)),
            "pending_read": self.pending_read_info.get(cid),
            "proactive_unanswered_count": state["proactive_unanswered_count"],
            "last_proactive_at": state["last_proactive_at"],
            "last_interaction_at": state["last_interaction_at"],
            "cooldown_remaining_minutes": cooldown_remaining_min,
            "debug_fast_mode": bool(settings.get("debug_fast_mode", False)),
            "proactive_probability": get_proactive_probability(sched_ctx.level, settings),
            "boost_active": boost["active"],
            "boost_remaining_minutes": boost["remaining_minutes"],
            "boost_until": boost["until"] if boost["active"] else "",
            "boost_character_id": boost["character_id"],
            "boost_character_name": boost_char_name,
            "boost_interval_minutes": boost["interval_minutes"],
            "generation_queue": self.generation_queue.snapshot(),
        }

    # ------------------------------------------------------------------
    # Passive chat flow (User -> Read lag + Batching -> Producer-Consumer)
    # ------------------------------------------------------------------
    async def react(self, message: dict[str, Any], reactor_id: int, emoji: str) -> list[dict[str, Any]]:
        """Set (or with an empty ``emoji`` remove) a reaction and tell every client."""
        reactions = self.db.set_reaction(message["id"], reactor_id, emoji)
        await self.ws_manager.broadcast(
            {
                "type": "reaction_updated",
                "character_id": message["character_id"],
                "message_id": message["id"],
                "reactions": reactions,
            }
        )
        return reactions

    async def handle_user_message(
        self, character_id: int, text: str, *, stamp: Optional[str] = None
    ) -> dict[str, Any]:
        """Store a message of the user and schedule the reply. A ``stamp`` replaces the text."""
        clean_text = stamp_text(stamp) if stamp else text.strip()
        if not clean_text:
            raise ValueError("Empty message")

        now_real = datetime.now()
        now_iso = utc_or_local_iso(now_real)

        aftertalk_task = self._group_aftertalk_tasks.pop(character_id, None)
        if aftertalk_task and not aftertalk_task.done():
            aftertalk_task.cancel()

        msg = self.db.add_message(
            character_id,
            "user",
            clean_text,
            is_read=False,
            metadata={"stamp": stamp} if stamp else None,
            created_at=now_iso,
        )

        # User replied -> reset proactive unanswered counter
        self.db.update_runtime_state(
            character_id,
            proactive_unanswered_count=0,
            last_interaction_at=now_iso,
        )

        await self.ws_manager.broadcast({"type": "message", "message": msg})

        proactive_was_active = bool(self._proactive_active.get(character_id))
        if proactive_was_active:
            self._get_interrupt_event(character_id).set()
            await self._log_debug(
                "自発メッセージ中の割り込み検知",
                {"character_id": character_id, "message_id": msg["id"]},
            )

        existing_task = self._pending_read_tasks.get(character_id)
        if existing_task and not existing_task.done():
            if self._phase.get(character_id) == "waiting_read":
                settings = self.db.get_settings()
                base_delay = self._read_base_delay.get(character_id, 2.0)
                debounce = calculate_followup_debounce(
                    base_delay,
                    bool(settings.get("debug_fast_mode", False)),
                )
                new_deadline = time.monotonic() + debounce
                cur_deadline = self._read_deadline.get(character_id, 0.0)
                self._read_deadline[character_id] = max(cur_deadline, new_deadline)
                self._get_wakeup_event(character_id).set()
                if character_id in self.pending_read_info:
                    self.pending_read_info[character_id]["delay_seconds"] = round(
                        max(0.0, self._read_deadline[character_id] - time.monotonic()),
                        2,
                    )
                await self._log_debug(
                    "追いメッセージ検知（まとめ読みタイマー延長）",
                    {
                        "character_id": character_id,
                        "message_id": msg["id"],
                        "debounce_seconds": debounce,
                    },
                )
            else:
                self._get_interrupt_event(character_id).set()
                await self._log_debug(
                    "発言中の割り込みメッセージ検知（応答を再調整）",
                    {"character_id": character_id, "message_id": msg["id"]},
                )
            return msg

        settings = self.db.get_settings()
        schedules = self.db.get_schedules()

        prev_iso = self.db.get_last_read_or_assistant_message_time(
            character_id, exclude_message_id=msg["id"]
        )
        rally_window_sec = float(settings.get("rally_window_minutes", 10)) * 60.0
        is_rally = proactive_was_active
        if not is_rally and prev_iso:
            try:
                prev_dt = datetime.fromisoformat(prev_iso)
                is_rally = (now_real - prev_dt).total_seconds() <= rally_window_sec
            except ValueError:
                is_rally = False

        sched_dt = resolve_now(settings.get("debug_time_override", ""))
        sched_ctx = evaluate_schedule(sched_dt, schedules)
        delay, was_delayed = calculate_read_lag(
            sched_ctx.level,
            is_rally=is_rally,
            debug_fast_mode=bool(settings.get("debug_fast_mode", False)),
        )

        self._phase[character_id] = "waiting_read"
        self._read_base_delay[character_id] = delay
        self._read_deadline[character_id] = time.monotonic() + delay
        self._get_wakeup_event(character_id).clear()

        self.pending_read_info[character_id] = {
            "delay_seconds": delay,
            "level": sched_ctx.level,
            "is_rally": is_rally,
            "was_delayed": was_delayed,
            "scheduled_at": now_iso,
        }

        # Register the task before the first await so a second message arriving meanwhile
        # joins this batch instead of starting a duplicate reply.
        self._pending_read_tasks[character_id] = asyncio.create_task(
            self._delayed_read_and_reply(character_id, delay, was_delayed)
        )
        await self._log_debug(
            "既読タイマー開始",
            {
                "delay_seconds": delay,
                "level": sched_ctx.level,
                "is_rally": is_rally,
                "was_delayed": was_delayed,
                "debug_fast_mode": bool(settings.get("debug_fast_mode", False)),
            },
        )
        return msg

    async def _delayed_read_and_reply(
        self, character_id: int, delay: float, was_delayed: bool
    ) -> None:
        current_was_delayed = was_delayed
        was_interrupted = False
        consecutive_errors = 0
        current_base_delay = delay

        while True:
            try:
                self._phase[character_id] = "waiting_read"
                if character_id not in self._read_deadline:
                    self._read_deadline[character_id] = time.monotonic() + current_base_delay
                wakeup_ev = self._get_wakeup_event(character_id)
                while True:
                    wakeup_ev.clear()
                    remaining = self._read_deadline.get(character_id, 0.0) - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        await asyncio.wait_for(wakeup_ev.wait(), timeout=remaining)
                    except asyncio.TimeoutError:
                        break

                self._phase[character_id] = "responding"
                lock = self._get_lock(character_id)
                delivered: list[dict[str, Any]] = []
                stream_interrupted = False
                abort_to_loop = False
                sched_ctx = None

                async with lock:
                    self.pending_read_info.pop(character_id, None)
                    interrupt_ev = self._get_interrupt_event(character_id)
                    interrupt_ev.clear()

                    unread = self.db.get_unread_user_messages(character_id)
                    if unread:
                        unread_ids = [m["id"] for m in unread]
                        read_at = self.db.mark_messages_read(unread_ids)
                        await self.ws_manager.broadcast(
                            {
                                "type": "read",
                                "character_id": character_id,
                                "message_ids": unread_ids,
                                "read_at": read_at,
                            }
                        )
                        await self._log_debug(
                            "既読付与（まとめ読み実行）",
                            {
                                "character_id": character_id,
                                "count": len(unread_ids),
                                "message_ids": unread_ids,
                            },
                        )

                        settings = self.db.get_settings()
                        batched_count = len(unread_ids)
                        pause = calculate_reading_pause(
                            [m["content"] for m in unread],
                            bool(settings.get("debug_fast_mode", False)),
                            scale_hint=current_base_delay,
                        )
                        await self._interruptible_sleep(pause, interrupt_ev)

                        for _ in range(2):
                            more_unread = self.db.get_unread_user_messages(character_id)
                            if not more_unread:
                                break
                            interrupt_ev.clear()
                            more_ids = [m["id"] for m in more_unread]
                            more_read_at = self.db.mark_messages_read(more_ids)
                            await self.ws_manager.broadcast(
                                {
                                    "type": "read",
                                    "character_id": character_id,
                                    "message_ids": more_ids,
                                    "read_at": more_read_at,
                                }
                            )
                            batched_count += len(more_ids)
                            await self._log_debug(
                                "追読バッチ吸収",
                                {
                                    "character_id": character_id,
                                    "count": len(more_ids),
                                    "message_ids": more_ids,
                                },
                            )
                            glance = (
                                0.05
                                if (settings.get("debug_fast_mode") or current_base_delay < 0.25)
                                else random.uniform(0.25, 0.45)
                            )
                            await self._interruptible_sleep(glance, interrupt_ev)

                        character = self.db.get_character(character_id)
                        if not character:
                            break
                        schedules = self.db.get_schedules()
                        sched_ctx = evaluate_schedule(
                            resolve_now(settings.get("debug_time_override", "")),
                            schedules,
                        )
                        history_limit = max(10, int(settings.get("history_limit", 30)))
                        history = self.db.get_messages(character_id, limit=history_limit)
                        group_members = (
                            self.db.get_group_members(character_id)
                            if character.get("is_group")
                            else []
                        )
                        lore_entries = self.db.list_lore(character_id)
                        if group_members:
                            for gm in group_members:
                                for le in self.db.list_lore(int(gm["id"])):
                                    lore_entries.append({**le, "_owner_name": gm["name"]})

                        group_memories = (
                            self.db.get_group_memories_for_character(character_id, limit_per_group=40)
                            if (not group_members and settings.get("share_group_memory_to_solo", True))
                            else []
                        )
                        cross_enabled = bool(
                            settings.get("cross_char_interaction_enabled", True)
                        )
                        social_events = (
                            self.db.get_social_context_for_character(character_id, limit=6)
                            if (not group_members and cross_enabled)
                            else []
                        )
                        pending_report_pairs = [
                            (int(ev["id"]), ev.get("parent_event_id"))
                            for ev in social_events
                            if ev.get("event_type") == "report_back"
                            and ev.get("status") == "pending_notify"
                        ]

                        if hasattr(self.llm_client, "detect_n_ctx"):
                            await self.llm_client.detect_n_ctx(settings)

                        user_reactions = self.db.get_unnoticed_reactions(character_id)
                        openai_messages, rag_hits, _ = await build_chat_messages(
                            character=character,
                            history=history,
                            lore_entries=lore_entries,
                            schedule_ctx=sched_ctx,
                            settings=settings,
                            llm_client=self.llm_client,
                            db=self.db,
                            was_delayed=current_was_delayed,
                            was_interrupted=was_interrupted,
                            batched_user_count=batched_count,
                            proactive_mode=None,
                            group_members=group_members,
                            group_memories=group_memories,
                            attachment_excerpt_fn=self._read_attachment_excerpt,
                            social_events=social_events,
                            user_reactions=user_reactions,
                        )

                        if interrupt_ev.is_set() or self.db.get_unread_user_messages(character_id):
                            abort_to_loop = True
                        else:
                            await self._log_debug(
                                "LLM生成開始",
                                {
                                    "mode": "passive",
                                    "is_group": bool(group_members),
                                    "level": sched_ctx.level,
                                    "was_interrupted": was_interrupted,
                                    "batched_count": batched_count,
                                    "group_memories": len(group_memories),
                                    "social_events": len(social_events),
                                    "rag_hits": [
                                        {
                                            "title": h["title"],
                                            "score": h["score"],
                                            "reason": h["reason"],
                                        }
                                        for h in rag_hits
                                    ],
                                },
                            )

                            eff_settings = settings
                            if group_members:
                                eff_settings = {
                                    **settings,
                                    "max_tokens": max(int(settings.get("max_tokens", 256)), 512),
                                }

                            latest_user_text = next(
                                (m["content"] for m in reversed(history) if m.get("role") == "user"),
                                "",
                            )
                            delivered = await self._stream_and_deliver(
                                character_id=character_id,
                                openai_messages=openai_messages,
                                settings=eff_settings,
                                is_proactive=False,
                                rag_hits=rag_hits,
                                group_members=group_members,
                                interrupt_event=interrupt_ev,
                                character=character,
                                history=history,
                                latest_user_text=latest_user_text,
                                queue_priority=PRIORITY_USER,
                                queue_kind="passive",
                                notify_user_on_error=True,
                            )
                            if delivered:
                                self.db.mark_reactions_noticed(user_reactions)
                            stream_interrupted = self._last_stream_interrupted.get(
                                character_id, False
                            )
                            if (
                                delivered
                                and not stream_interrupted
                                and not group_members
                                and cross_enabled
                            ):
                                if pending_report_pairs:
                                    for rep_id, parent_id in pending_report_pairs:
                                        self.db.update_social_event(rep_id, status="notified")
                                        if parent_id:
                                            self.db.update_social_event(int(parent_id), status="resolved")
                                    queued = self._social_callback_tasks.pop(character_id, None)
                                    if queued and not queued.done():
                                        queued.cancel()
                                await self._process_social_turn_effects(
                                    character=character,
                                    user_text=latest_user_text,
                                    delivered=delivered,
                                    settings=settings,
                                )
                            elif (
                                delivered
                                and not stream_interrupted
                                and group_members
                                and settings.get("group_aftertalk_enabled", True)
                                and not settings.get("debug_fast_mode", False)
                                and random.random() < float(settings.get("group_aftertalk_prob", 0.65))
                            ):
                                self._schedule_group_aftertalk(character_id)

                consecutive_errors = 0

                # Zero-await atomic check & exit invariant
                remaining_unread = self.db.get_unread_user_messages(character_id)
                if remaining_unread:
                    settings = self.db.get_settings()
                    is_fast = bool(settings.get("debug_fast_mode", False))
                    if stream_interrupted or abort_to_loop:
                        if is_fast:
                            next_delay = round(random.uniform(0.08, 0.15), 2)
                        elif current_base_delay < 0.25:
                            next_delay = round(min(0.06, max(current_base_delay, 0.02)), 2)
                        else:
                            next_delay = round(random.uniform(0.55, 1.25), 2)
                        level = sched_ctx.level if sched_ctx is not None else "Medium"
                    else:
                        schedules = self.db.get_schedules()
                        eval_ctx = sched_ctx or evaluate_schedule(
                            resolve_now(settings.get("debug_time_override", "")),
                            schedules,
                        )
                        level = eval_ctx.level
                        next_delay, _ = calculate_read_lag(
                            level,
                            is_rally=True,
                            debug_fast_mode=is_fast,
                        )

                    was_interrupted = bool(stream_interrupted and len(delivered) >= 1)
                    current_was_delayed = False
                    current_base_delay = next_delay
                    self._phase[character_id] = "waiting_read"
                    self._read_base_delay[character_id] = next_delay
                    self._read_deadline[character_id] = time.monotonic() + next_delay
                    self._get_wakeup_event(character_id).clear()
                    self.pending_read_info[character_id] = {
                        "delay_seconds": next_delay,
                        "level": level,
                        "is_rally": True,
                        "was_delayed": False,
                        "scheduled_at": utc_or_local_iso(),
                    }
                    continue

                self._phase[character_id] = "idle"
                self.pending_read_info.pop(character_id, None)
                if self._pending_read_tasks.get(character_id) is asyncio.current_task():
                    self._pending_read_tasks.pop(character_id, None)
                return

            except asyncio.CancelledError:
                self.pending_read_info.pop(character_id, None)
                self._phase[character_id] = "idle"
                if self._pending_read_tasks.get(character_id) is asyncio.current_task():
                    self._pending_read_tasks.pop(character_id, None)
                raise
            except Exception as exc:
                self.pending_read_info.pop(character_id, None)
                err_text = format_llm_error(exc)
                await self._log_debug(
                    "応答エラー",
                    {
                        "character_id": character_id,
                        "error": err_text,
                        "error_type": type(exc).__name__,
                    },
                )
                await self.ws_manager.broadcast(
                    {
                        "type": "error",
                        "character_id": character_id,
                        "source": "passive",
                        "error_type": type(exc).__name__,
                        "message": f"返信処理中にエラーが発生しました: {err_text}",
                    }
                )
                consecutive_errors += 1
                if consecutive_errors < 2 and self.db.get_unread_user_messages(character_id):
                    retry_delay = 0.1 if current_base_delay < 0.25 else 1.0
                    current_base_delay = retry_delay
                    self._phase[character_id] = "waiting_read"
                    self._read_base_delay[character_id] = retry_delay
                    self._read_deadline[character_id] = time.monotonic() + retry_delay
                    self._get_wakeup_event(character_id).clear()
                    continue

                self._phase[character_id] = "idle"
                if self._pending_read_tasks.get(character_id) is asyncio.current_task():
                    self._pending_read_tasks.pop(character_id, None)
                return

        self._phase[character_id] = "idle"
        self.pending_read_info.pop(character_id, None)
        if self._pending_read_tasks.get(character_id) is asyncio.current_task():
            self._pending_read_tasks.pop(character_id, None)

    # ------------------------------------------------------------------
    # Producer-Consumer streaming & bubble-by-bubble delivery
    # ------------------------------------------------------------------
    async def _stream_and_deliver(
        self,
        *,
        character_id: int,
        openai_messages: list[dict[str, str]],
        settings: dict[str, Any],
        is_proactive: bool = False,
        rag_hits: Optional[list[dict[str, Any]]] = None,
        topic_seed: Optional[str] = None,
        group_members: Optional[list[dict[str, Any]]] = None,
        interrupt_event: Optional[asyncio.Event] = None,
        character: Optional[dict[str, Any]] = None,
        history: Optional[list[dict[str, Any]]] = None,
        latest_user_text: str = "",
        queue_priority: int = PRIORITY_USER,
        queue_kind: str = "passive",
        notify_user_on_error: Optional[bool] = None,
    ) -> list[dict[str, Any]]:
        # Each finished line carries the seconds the model spent writing it.
        # A bare float marks when the model starts writing a line.
        queue: asyncio.Queue[Optional[tuple[str, float] | float]] = asyncio.Queue()
        line_started_at: Optional[float] = None
        delivered: list[dict[str, Any]] = []
        stream_error: Optional[str] = None
        interrupted = False
        should_notify_error = (
            (not is_proactive) if notify_user_on_error is None else bool(notify_user_on_error)
        )
        self._last_stream_interrupted[character_id] = False
        t_start = time.perf_counter()
        ttft_ms: Optional[float] = None
        first_bubble_ms: Optional[float] = None
        members_list = list(group_members or [])
        hist_list = list(history or [])
        char_obj = character or self.db.get_character(character_id)
        attachments_enabled = bool(settings.get("attachments_enabled", True))
        _, is_explicit_file_req, preferred_ext = detect_attachment_intent(latest_user_text)
        pending_directive: Optional[dict[str, Any]] = None
        lines_queued = 0
        last_speaker: Optional[dict[str, Any]] = members_list[0] if members_list else None

        # Anti-spam: avoid unsolicited repeat attachments in consecutive assistant turns
        recent_has_att = any(
            isinstance((m.get("metadata") or {}).get("attachment"), dict)
            for m in hist_list[-3:]
            if m.get("role") == "assistant"
        )

        # Stamps and reactions stay special: one of each per reply, and not in every reply.
        stamps_enabled = bool(settings.get("stamps_enabled", True))
        last_user_msg = next((m for m in reversed(hist_list) if m.get("role") == "user"), None)
        recent_assistant = [m for m in hist_list if m.get("role") == "assistant"][-_STAMP_REST_BUBBLES:]
        stamp_allowed = stamps_enabled and (
            bool(last_user_msg and stamp_of(last_user_msg)) or not any(map(stamp_of, recent_assistant))
        )
        held_back_stamp: Optional[tuple[str, Optional[dict[str, Any]]]] = None
        recent_reactors = {
            r["reactor_id"]
            for m in [m for m in hist_list if m.get("role") == "user"][-_REACTION_REST_MESSAGES:]
            for r in m.get("reactions") or []
        }

        held_back_reaction: Optional[tuple[int, str]] = None

        async def add_reaction(emoji: str, speaker: Optional[dict[str, Any]]) -> None:
            nonlocal held_back_reaction
            reactor = int((speaker or {}).get("id") or character_id)
            if not stamps_enabled or is_proactive or last_user_msg is None:
                return
            if reactor in recent_reactors:
                held_back_reaction = held_back_reaction or (reactor, emoji)
                return
            recent_reactors.add(reactor)
            await self.react(last_user_msg, reactor, emoji)

        async def queue_line(raw_line: str) -> bool:
            """Queue one finished line for delivery. Returns False once the reply must end."""
            nonlocal first_bubble_ms, lines_queued, line_started_at
            now = time.perf_counter()
            writing_seconds = now - line_started_at if line_started_at is not None else 0.0
            line_started_at = None
            if _PLANNING_NOTE_RE.match(raw_line):
                await self._log_debug(
                    "思考メモの混入を検出",
                    {"character_id": character_id, "line": raw_line.strip()[:80]},
                )
                if lines_queued == 0:
                    raise _PlanningNotesSpilled()
                return False
            cleaned = _sanitize_bubble(raw_line, keep_directives=True)
            if cleaned:
                if first_bubble_ms is None:
                    first_bubble_ms = round((time.perf_counter() - t_start) * 1000, 1)
                lines_queued += 1
                await queue.put((cleaned, writing_seconds))
            return True

        async def producer() -> None:
            nonlocal stream_error, ttft_ms, interrupted, line_started_at
            ex_limit = 4 if members_list else 6
            static_fs = sum(
                2
                for ex in ((char_obj or {}).get("example_dialogues") or [])[:ex_limit]
                if (ex.get("user") or "").strip() and (ex.get("assistant") or "").strip()
            )
            current_messages = openai_messages
            scale = 1.0

            async def _on_wait(ahead: int) -> None:
                await self._log_debug(
                    "生成キュー待機",
                    {
                        "character_id": character_id,
                        "kind": queue_kind,
                        "priority": queue_priority,
                        "ahead": ahead,
                    },
                )

            try:
                async with self.generation_queue.slot(
                    character_id=character_id,
                    kind=queue_kind,
                    priority=queue_priority,
                    interrupt_event=interrupt_event,
                    on_wait=_on_wait,
                ) as ticket:
                    if ticket.wait_ms >= 50:
                        await self._log_debug(
                            "生成キュー取得",
                            {
                                "character_id": character_id,
                                "kind": queue_kind,
                                "wait_ms": round(ticket.wait_ms, 1),
                            },
                        )
                    if (interrupt_event is not None and interrupt_event.is_set()) or (
                        is_proactive and self.db.get_unread_user_messages(character_id)
                    ):
                        interrupted = True
                        return

                    ctx_attempt = 0
                    transient_retries = 0
                    stream_settings = settings
                    while True:
                        buffer = ""
                        thought_filter = _ThoughtFilter()
                        emitted_any = False
                        reply_open = True
                        try:
                            async for chunk in self.llm_client.stream_chat_completions(
                                current_messages, stream_settings
                            ):
                                if chunk:
                                    emitted_any = True
                                clean_chunk = thought_filter.feed(chunk)
                                if not clean_chunk:
                                    continue
                                if ttft_ms is None:
                                    ttft_ms = round((time.perf_counter() - t_start) * 1000, 1)
                                buffer += clean_chunk
                                buffer = buffer.replace("\\n", "\n")
                                while reply_open and "\n" in buffer:
                                    line, buffer = buffer.split("\n", 1)
                                    reply_open = await queue_line(line)
                                if not reply_open:
                                    break
                                if line_started_at is None and buffer.strip():
                                    line_started_at = time.perf_counter()
                                    await queue.put(line_started_at)
                            buffer += thought_filter.flush()
                            buffer = buffer.replace("\\n", "\n")
                            for line in buffer.split("\n"):
                                reply_open = reply_open and await queue_line(line)
                            break
                        except _PlanningNotesSpilled:
                            if stream_settings.get("llm_disable_thinking"):
                                break
                            # Ask once more without thinking: no notes, so none can spill
                            stream_settings = {**settings, "llm_disable_thinking": True}
                            continue
                        except ContextSizeExceededError as ctx_exc:
                            if emitted_any or ctx_attempt >= 2:
                                raise
                            ctx_attempt += 1
                            est_tokens = max(1, estimate_messages_tokens(current_messages))
                            target_ctx = int(
                                ctx_exc.n_ctx
                                or getattr(self.llm_client, "detected_n_ctx", None)
                                or settings.get("llm_context_size", 4096)
                                or 4096
                            )
                            if ctx_exc.n_prompt_tokens > 0:
                                calibrated = (ctx_exc.n_prompt_tokens / est_tokens) * 1.15
                                scale = max(scale * 1.25, calibrated, 1.15)
                            else:
                                scale = max(scale * 1.35, 1.35)
                            current_messages = fit_messages_to_context(
                                current_messages,
                                n_ctx=target_ctx,
                                max_tokens=reserve_output_tokens(
                                    current_messages,
                                    settings,
                                    int(settings.get("max_tokens", 256)),
                                ),
                                is_group=bool(members_list),
                                static_fewshot_msgs=static_fs,
                                token_scale=scale,
                            )
                            await self._log_debug(
                                "コンテキスト長超過を自動圧縮してリトライ",
                                {
                                    "attempt": ctx_attempt,
                                    "n_prompt_tokens": ctx_exc.n_prompt_tokens,
                                    "n_ctx": target_ctx,
                                    "scale": round(scale, 2),
                                    "new_msgs": len(current_messages),
                                },
                            )
                        except Exception as retry_exc:
                            if (
                                not emitted_any
                                and transient_retries < 2
                                and is_retryable_pre_token_error(retry_exc)
                            ):
                                transient_retries += 1
                                await self._log_debug(
                                    "一時的な通信エラーをリトライ",
                                    {
                                        "character_id": character_id,
                                        "kind": queue_kind,
                                        "retry": transient_retries,
                                        "error": format_llm_error(retry_exc),
                                    },
                                )
                                if hasattr(self.llm_client, "reset_client"):
                                    await self.llm_client.reset_client()
                                if await self._interruptible_sleep(
                                    0.35 * transient_retries, interrupt_event
                                ):
                                    interrupted = True
                                    break
                                continue
                            raise
            except GenerationQueueCancelled:
                interrupted = True
                await self._log_debug(
                    "生成キュー待機中に割り込みキャンセル",
                    {"character_id": character_id, "kind": queue_kind},
                )
            except Exception as exc:
                stream_error = format_llm_error(exc)
                await self._log_debug(
                    "LLMストリームエラー",
                    {
                        "character_id": character_id,
                        "kind": queue_kind,
                        "error": stream_error,
                        "error_type": type(exc).__name__,
                        "is_proactive": is_proactive,
                    },
                )
                if should_notify_error:
                    await self.ws_manager.broadcast(
                        {
                            "type": "error",
                            "character_id": character_id,
                            "source": queue_kind,
                            "error_type": type(exc).__name__,
                            "message": f"llama-server通信エラー: {stream_error}",
                        }
                    )
            finally:
                await queue.put(None)

        async def consumer() -> None:
            nonlocal interrupted, pending_directive, last_speaker, stamp_allowed, held_back_stamp
            bubble_idx = 0
            current_speaker: Optional[dict[str, Any]] = members_list[0] if members_list else None
            prev_bubble_text = ""
            prev_sender_id: Optional[int] = None
            prev_sent_at = 0.0

            async def show_typing_while_writing(started_at: float) -> None:
                """Show the typing indicator if the line takes a while to be written."""
                wait_until = max(started_at, prev_sent_at) + _TYPING_INDICATOR_AFTER_SECONDS
                while queue.empty():
                    if time.perf_counter() >= wait_until:
                        self.typing_state[character_id] = True
                        await self.ws_manager.broadcast(
                            {"type": "typing", "character_id": character_id, "status": True}
                        )
                        return
                    await asyncio.sleep(0.05)

            async def deliver(
                line: str, speaker: Optional[dict[str, Any]], writing_seconds: float, stamp: str = ""
            ) -> None:
                """Show one bubble after a natural pause. Sets ``interrupted`` when it must not appear."""
                nonlocal interrupted, bubble_idx, prev_bubble_text, prev_sender_id, prev_sent_at
                sender_id = int(speaker["id"]) if speaker else None
                sender_name = speaker["name"] if speaker else ""

                gap = 0.0
                if bubble_idx > 0:
                    speaker_changed = (
                        sender_id is not None
                        and prev_sender_id is not None
                        and sender_id != prev_sender_id
                    )
                    if self._gap_fn is calculate_inter_bubble_gap:
                        gap = self._gap_fn(prev_bubble_text, line, speaker_changed)
                    else:
                        gap = self._gap_fn()
                typing_delay = self._typing_delay_fn(line)
                if not members_list:
                    # The time spent writing the line already passed as typing time, so slow
                    # models are not delayed twice. Bubbles still stay at least a gap apart.
                    remaining = max(0.0, gap + typing_delay - writing_seconds)
                    if bubble_idx > 0:
                        remaining = max(remaining, gap - (time.perf_counter() - prev_sent_at))
                    typing_delay = min(typing_delay, remaining)
                    gap = remaining - typing_delay

                if gap > 0:
                    if await self._interruptible_sleep(gap, interrupt_event):
                        interrupted = True
                        return
                    if interrupted or (interrupt_event is not None and interrupt_event.is_set()):
                        interrupted = True
                        return

                self.typing_state[character_id] = True
                typing_ev: dict[str, Any] = {
                    "type": "typing",
                    "character_id": character_id,
                    "status": True,
                }
                if sender_id is not None:
                    typing_ev["sender_character_id"] = sender_id
                    typing_ev["sender_name"] = sender_name
                await self.ws_manager.broadcast(typing_ev)

                if await self._interruptible_sleep(typing_delay, interrupt_event):
                    interrupted = True
                    return
                if interrupted or (interrupt_event is not None and interrupt_event.is_set()):
                    interrupted = True
                    return

                meta: dict[str, Any] = {"stamp": stamp} if stamp else {}
                if bubble_idx == 0:
                    if rag_hits:
                        meta["rag_hits"] = [
                            {"id": h["id"], "title": h["title"], "score": h["score"], "reason": h["reason"]}
                            for h in rag_hits
                        ]
                    if topic_seed:
                        meta["topic_seed"] = topic_seed

                now_iso = utc_or_local_iso()
                saved = self.db.add_message(
                    character_id,
                    "assistant",
                    line,
                    sender_character_id=sender_id,
                    is_read=True,
                    user_seen=False,
                    is_proactive=is_proactive,
                    metadata=meta,
                    created_at=now_iso,
                )
                delivered.append(saved)

                self.typing_state[character_id] = False
                await self.ws_manager.broadcast(
                    {"type": "typing", "character_id": character_id, "status": False}
                )
                await self.ws_manager.broadcast(
                    {
                        "type": "message",
                        "message": saved,
                        "unread_count": self.db.get_character_unread_count(character_id),
                    }
                )

                self.db.update_runtime_state(character_id, last_interaction_at=now_iso)
                prev_bubble_text = line
                prev_sender_id = sender_id
                prev_sent_at = time.perf_counter()
                bubble_idx += 1

            while True:
                if interrupted or (interrupt_event is not None and interrupt_event.is_set()):
                    interrupted = True
                    break
                item = await queue.get()
                if isinstance(item, float):
                    # In a group the speaker is unknown until the line is complete
                    if not members_list:
                        await show_typing_while_writing(item)
                    continue
                raw_line, writing_seconds = item if item is not None else (None, 0.0)
                if raw_line is None or interrupted or (interrupt_event is not None and interrupt_event.is_set()):
                    if interrupt_event is not None and interrupt_event.is_set():
                        interrupted = True
                    break

                line, stamp, emoji = extract_directives(raw_line)
                if members_list and current_speaker is not None:
                    speaker, parsed_text = _parse_group_speaker_line(
                        line + _DIRECTIVE_MARK if stamp or emoji else line,
                        members_list,
                        current_speaker,
                        keep_directives=True,
                        user_name=(character or {}).get("user_name") or "あなた",
                    )
                    if not parsed_text:
                        continue
                    current_speaker = speaker
                    last_speaker = speaker
                    line = parsed_text.replace(_DIRECTIVE_MARK, "")

                clean_line, directive = extract_file_directive(line)
                if (
                    directive is not None
                    and pending_directive is None
                    and attachments_enabled
                    and (is_explicit_file_req or not recent_has_att)
                ):
                    pending_directive = {
                        **directive,
                        "speaker": current_speaker,
                    }

                line = _sanitize_bubble(clean_line)
                speaker = current_speaker if members_list else None
                if emoji:
                    await add_reaction(emoji, speaker)
                if line:
                    await deliver(line, speaker, writing_seconds)
                if stamp and not interrupted:
                    if stamp_allowed:
                        stamp_allowed = False
                        await deliver(stamp_text(stamp), speaker, 0.0 if line else writing_seconds, stamp)
                    elif stamps_enabled and held_back_stamp is None:
                        held_back_stamp = (stamp, speaker)
                if interrupted:
                    break

            # Better one stamp or reaction too many than no answer at all
            if held_back_stamp and not delivered and not interrupted:
                await deliver(stamp_text(held_back_stamp[0]), held_back_stamp[1], 0.0, held_back_stamp[0])
            elif held_back_reaction and last_user_msg and not delivered and not interrupted:
                await self.react(last_user_msg, *held_back_reaction)

        producer_task = asyncio.create_task(producer())
        consumer_task = asyncio.create_task(consumer())
        watcher_task: Optional[asyncio.Task[None]] = None
        if interrupt_event is not None:
            async def watch_interrupt() -> None:
                nonlocal interrupted
                await interrupt_event.wait()
                interrupted = True
                if not producer_task.done():
                    producer_task.cancel()
                await queue.put(None)

            watcher_task = asyncio.create_task(watch_interrupt())

        try:
            await consumer_task
            if not interrupted:
                await producer_task
        finally:
            if watcher_task is not None and not watcher_task.done():
                watcher_task.cancel()
            for t in (producer_task, consumer_task, watcher_task):
                if t is not None and not t.done():
                    t.cancel()
            for t in (producer_task, consumer_task, watcher_task):
                if t is not None:
                    try:
                        await t
                    except asyncio.CancelledError:
                        pass
            if self.typing_state.get(character_id):
                self.typing_state[character_id] = False
                await self.ws_manager.broadcast(
                    {"type": "typing", "character_id": character_id, "status": False}
                )

        # Fallback safety net: if user explicitly requested a file and Stage 1 omitted [FILE:]
        if (
            not interrupted
            and stream_error is None
            and pending_directive is None
            and attachments_enabled
            and not is_proactive
            and is_explicit_file_req
            and not self.db.get_unread_user_messages(character_id)
        ):
            base_stem = (char_obj["name"] if char_obj else "memo") + "_メモ"
            fname, ext = sanitize_filename(base_stem, default_ext=preferred_ext)
            pending_directive = {
                "filename": fname,
                "ext": ext,
                "purpose": latest_user_text[:90],
                "speaker": last_speaker,
            }

        # Stage 2: Dedicated bounded LLM call to author and deliver the attachment
        if (
            pending_directive is not None
            and not interrupted
            and stream_error is None
            and char_obj is not None
            and not self.db.get_unread_user_messages(character_id)
        ):
            att_msg = await self._generate_and_deliver_attachment(
                character_id=character_id,
                character=char_obj,
                directive=pending_directive,
                recent_history=hist_list,
                just_said_lines=[d.get("content", "") for d in delivered],
                settings=settings,
                is_proactive=is_proactive,
                interrupt_event=interrupt_event,
            )
            if att_msg is not None:
                delivered.append(att_msg)
            elif interrupt_event is not None and interrupt_event.is_set():
                interrupted = True

        self._last_stream_interrupted[character_id] = interrupted
        if interrupted:
            await self._log_debug(
                "割り込みにより残りの配信を中断",
                {
                    "character_id": character_id,
                    "delivered_so_far": len(delivered),
                    "is_proactive": is_proactive,
                },
            )
        if delivered:
            total_ms = round((time.perf_counter() - t_start) * 1000, 1)
            timings = getattr(self.llm_client, "last_timings", {}) or {}
            detail: dict[str, Any] = {
                "bubbles": len(delivered),
                "is_proactive": is_proactive,
                "ttft_ms": ttft_ms,
                "first_bubble_ms": first_bubble_ms,
                "total_ms": total_ms,
            }
            if timings:
                if "cache_n" in timings:
                    detail["cache_n"] = timings["cache_n"]
                if "prompt_n" in timings:
                    detail["prompt_n"] = timings["prompt_n"]
                if "predicted_per_second" in timings:
                    detail["tok_per_sec"] = round(float(timings["predicted_per_second"]), 2)
            await self._log_debug("吹き出し配信完了", detail)
        elif stream_error is None and not interrupted:
            await self._log_debug("LLM空応答", {"character_id": character_id})
        return delivered

    async def _generate_and_deliver_attachment(
        self,
        *,
        character_id: int,
        character: dict[str, Any],
        directive: dict[str, Any],
        recent_history: list[dict[str, Any]],
        just_said_lines: list[str],
        settings: dict[str, Any],
        is_proactive: bool,
        interrupt_event: Optional[asyncio.Event] = None,
    ) -> Optional[dict[str, Any]]:
        """Run a dedicated bounded Stage-2 LLM call to create and deliver a .md/.txt attachment."""
        speaker = directive.get("speaker")
        sender_id = int(speaker["id"]) if speaker and speaker.get("id") is not None else None
        sender_name = speaker.get("name", "") if speaker else ""

        try:
            att_priority = PRIORITY_PROACTIVE if is_proactive else PRIORITY_USER
            raw_parts: list[str] = []
            async with self.generation_queue.slot(
                character_id=character_id,
                kind="attachment",
                priority=att_priority,
                interrupt_event=interrupt_event,
            ):
                if interrupt_event is not None and interrupt_event.is_set():
                    return None
                self.typing_state[character_id] = True
                typing_ev: dict[str, Any] = {
                    "type": "typing",
                    "character_id": character_id,
                    "status": True,
                }
                if sender_id is not None:
                    typing_ev["sender_character_id"] = sender_id
                    typing_ev["sender_name"] = sender_name
                await self.ws_manager.broadcast(typing_ev)

                att_messages = build_attachment_messages(
                    character=character,
                    speaker_character=speaker,
                    filename=directive["filename"],
                    ext=directive["ext"],
                    purpose=directive.get("purpose", ""),
                    recent_history=recent_history,
                    just_said_lines=just_said_lines,
                    user_name=(character.get("user_name") or "あなた").strip(),
                )
                att_settings = {
                    **settings,
                    "max_tokens": max(512, int(settings.get("max_tokens", 256))),
                    "temperature": min(float(settings.get("temperature", 0.80)), 0.55),
                    "repeat_penalty": max(float(settings.get("repeat_penalty", 1.05)), 1.08),
                    "llm_cache_prompt": False,
                }

                eff_att_ctx = int(
                    getattr(self.llm_client, "detected_n_ctx", None)
                    or settings.get("llm_context_size", 4096)
                    or 4096
                )
                att_messages = fit_messages_to_context(
                    att_messages,
                    n_ctx=eff_att_ctx,
                    max_tokens=reserve_output_tokens(
                        att_messages, att_settings, int(att_settings["max_tokens"])
                    ),
                )

                for att_attempt in range(2):
                    raw_parts = []
                    thought_filter = _ThoughtFilter()
                    emitted_att = False
                    try:
                        async for chunk in self.llm_client.stream_chat_completions(
                            att_messages, att_settings
                        ):
                            if chunk:
                                emitted_att = True
                            if interrupt_event is not None and interrupt_event.is_set():
                                return None
                            clean_chunk = thought_filter.feed(chunk)
                            if clean_chunk:
                                raw_parts.append(clean_chunk)
                        tail = thought_filter.flush()
                        if tail:
                            raw_parts.append(tail)
                        break
                    except ContextSizeExceededError as ctx_exc:
                        if emitted_att or att_attempt >= 1:
                            raise
                        est_att = max(1, estimate_messages_tokens(att_messages))
                        target_att_ctx = int(ctx_exc.n_ctx or eff_att_ctx)
                        att_scale = (
                            max(1.2, (ctx_exc.n_prompt_tokens / est_att) * 1.15)
                            if ctx_exc.n_prompt_tokens > 0
                            else 1.35
                        )
                        att_messages = fit_messages_to_context(
                            att_messages,
                            n_ctx=target_att_ctx,
                            max_tokens=reserve_output_tokens(
                        att_messages, att_settings, int(att_settings["max_tokens"])
                    ),
                            token_scale=att_scale,
                        )

            if interrupt_event is not None and interrupt_event.is_set():
                return None

            raw_doc = "".join(raw_parts)
            max_chars = int(settings.get("attachment_max_chars", 3000))
            cleaned_doc = clean_generated_file_content(
                raw_doc, ext=directive["ext"], max_chars=max_chars
            )
            if not cleaned_doc:
                await self._log_debug(
                    "添付ファイル生成スキップ（空出力）",
                    {"character_id": character_id, "filename": directive["filename"]},
                )
                return None

            saved_att = self.attachment_store.save_text(
                directive["filename"],
                cleaned_doc,
                default_ext=directive["ext"],
                summary_fallback=directive.get("purpose", ""),
            )
            public_att = {k: v for k, v in saved_att.items() if k != "stored_name"}
            now_iso = utc_or_local_iso()
            saved_msg = self.db.add_message(
                character_id,
                "assistant",
                f"📎 {public_att['filename']}",
                sender_character_id=sender_id,
                is_read=True,
                user_seen=False,
                is_proactive=is_proactive,
                metadata={"attachment": public_att},
                created_at=now_iso,
            )
            self.db.add_attachment(
                att_id=saved_att["id"],
                character_id=character_id,
                message_id=saved_msg["id"],
                filename=saved_att["filename"],
                stored_name=saved_att["stored_name"],
                mime_type=saved_att["mime_type"],
                size_bytes=saved_att["size_bytes"],
                summary=saved_att["summary"],
                created_at=now_iso,
            )

            self.typing_state[character_id] = False
            await self.ws_manager.broadcast(
                {"type": "typing", "character_id": character_id, "status": False}
            )
            await self.ws_manager.broadcast(
                {
                    "type": "message",
                    "message": saved_msg,
                    "unread_count": self.db.get_character_unread_count(character_id),
                }
            )
            self.db.update_runtime_state(character_id, last_interaction_at=now_iso)
            await self._log_debug(
                "添付ファイル生成完了",
                {
                    "character_id": character_id,
                    "attachment_id": saved_att["id"],
                    "filename": saved_att["filename"],
                    "size_bytes": saved_att["size_bytes"],
                },
            )
            return saved_msg
        except GenerationQueueCancelled:
            return None
        except Exception as exc:
            await self._log_debug(
                "添付ファイル生成エラー",
                {"character_id": character_id, "error": format_llm_error(exc)},
            )
            return None
        finally:
            if self.typing_state.get(character_id):
                self.typing_state[character_id] = False
                await self.ws_manager.broadcast(
                    {"type": "typing", "character_id": character_id, "status": False}
                )

    async def mark_character_seen(self, character_id: int) -> int:
        updated = self.db.mark_character_seen(character_id)
        await self.ws_manager.broadcast(
            {
                "type": "character_seen",
                "character_id": character_id,
                "unread_count": 0,
            }
        )
        return updated

    # ------------------------------------------------------------------
    # Talkative Boost Mode + Proactive chat loop & manual trigger
    # ------------------------------------------------------------------
    def _record_boost_speaker(self, character_id: int) -> None:
        cid = int(character_id)
        while cid in self._boost_spoken_order:
            self._boost_spoken_order.remove(cid)
        self._boost_spoken_order.append(cid)

    async def start_boost(
        self,
        *,
        duration_minutes: int = 30,
        character_id: Optional[int] = None,
        interval_minutes: float = 1.0,
        fire_immediately: bool = True,
    ) -> dict[str, Any]:
        until_dt = datetime.now() + timedelta(minutes=max(1, duration_minutes))
        until_iso = until_dt.replace(microsecond=0).isoformat()
        updated = self.db.update_settings(
            {
                "boost_until": until_iso,
                "boost_character_id": character_id,
                "boost_interval_minutes": float(interval_minutes),
            }
        )
        target_chars = (
            [self.db.get_character(character_id)]
            if character_id is not None
            else self.db.list_characters()
        )
        for c in target_chars:
            if c:
                self.db.update_runtime_state(int(c["id"]), proactive_unanswered_count=0)

        self._boost_spoken_order.clear()
        if self._boost_kickoff_task and not self._boost_kickoff_task.done():
            self._boost_kickoff_task.cancel()
        self._boost_kickoff_task = None
        self._last_proactive_check = datetime.now()
        status = self.get_live_status(character_id)
        await self._log_debug(
            "おしゃべりブースト開始",
            {
                "duration_minutes": duration_minutes,
                "character_id": character_id,
                "interval_minutes": interval_minutes,
                "until": until_iso,
            },
        )
        await self.ws_manager.broadcast(
            {"type": "settings_updated", "settings": updated, "status": status}
        )

        if fire_immediately:
            async def _kickoff() -> None:
                is_fast = bool(self.db.get_settings().get("debug_fast_mode", False))
                first_delay = 0.05 if is_fast else 1.0
                second_gap = 0.15 if is_fast else 8.0
                try:
                    await asyncio.sleep(first_delay)
                    if character_id is not None:
                        fire_ids = [int(character_id)]
                    else:
                        all_chars = self.db.list_characters()
                        unmuted = [c for c in all_chars if not c.get("is_muted")] or all_chars
                        random.shuffle(unmuted)
                        fire_ids = [int(c["id"]) for c in unmuted[:2]]

                    for idx, fire_cid in enumerate(fire_ids):
                        if idx > 0:
                            await asyncio.sleep(second_gap)
                            cur_boost = self.get_boost_state(self.db.get_settings())
                            if not cur_boost["active"]:
                                break
                        pending = self._pending_read_tasks.get(fire_cid)
                        if (pending and not pending.done()) or self._get_lock(fire_cid).locked():
                            continue
                        if self.db.get_unread_user_messages(fire_cid):
                            continue
                        try:
                            res = await self.trigger_proactive_now(
                                character_id=fire_cid,
                                mode="initial",
                                boost_mode=True,
                                manual=False,
                            )
                            if res.get("count", 0) > 0:
                                self._record_boost_speaker(fire_cid)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            await self._log_debug(
                                "ブースト初回発火エラー",
                                {
                                    "character_id": fire_cid,
                                    "error": format_llm_error(exc),
                                },
                            )
                except asyncio.CancelledError:
                    return

            self._boost_kickoff_task = asyncio.create_task(_kickoff())

        return {"settings": updated, "status": status}

    async def stop_boost(self) -> dict[str, Any]:
        if self._boost_kickoff_task and not self._boost_kickoff_task.done():
            self._boost_kickoff_task.cancel()
        self._boost_kickoff_task = None
        self._boost_spoken_order.clear()
        updated = self.db.update_settings({"boost_until": "", "boost_character_id": None})
        status = self.get_live_status()
        await self._log_debug("おしゃべりブースト停止", {})
        await self.ws_manager.broadcast(
            {"type": "settings_updated", "settings": updated, "status": status}
        )
        return {"settings": updated, "status": status}

    async def proactive_loop(self) -> None:
        """Background task periodically checking whether to initiate proactive chat."""
        self._last_proactive_check = datetime.now()
        try:
            while True:
                await asyncio.sleep(5)
                if self.is_paused:
                    continue
                try:
                    settings = self.db.get_settings()
                    now = datetime.now()
                    boost = self.get_boost_state(settings, now)

                    # Clear expired boost_until automatically
                    if (settings.get("boost_until") or "").strip() and not boost["active"]:
                        updated = self.db.update_settings(
                            {"boost_until": "", "boost_character_id": None}
                        )
                        status = self.get_live_status()
                        await self._log_debug("おしゃべりブースト終了（時間満了）", {})
                        await self.ws_manager.broadcast(
                            {"type": "settings_updated", "settings": updated, "status": status}
                        )
                        settings = updated

                    if not boost["active"] and not settings.get("proactive_enabled", True):
                        continue

                    if (
                        settings.get("cross_char_interaction_enabled", True)
                        and not self.generation_queue.is_busy()
                        and not self._has_active_passive_replies()
                    ):
                        due_events = self.db.get_due_social_notifications(utc_or_local_iso(now))
                        if due_events and await self._is_llm_ready(settings):
                            for ev in due_events:
                                if (
                                    self.generation_queue.is_busy()
                                    or self._has_active_passive_replies()
                                ):
                                    break
                                tcid = int(ev["target_character_id"])
                                pend = self._pending_read_tasks.get(tcid)
                                if (pend and not pend.done()) or self._get_lock(tcid).locked():
                                    continue
                                if self.db.get_unread_user_messages(tcid):
                                    continue
                                await self._execute_social_followup(ev)

                    if boost["active"]:
                        interval_sec = max(20.0, boost["interval_minutes"] * 60.0)
                    elif settings.get("proactive_check_interval_seconds") is not None:
                        interval_sec = max(
                            10.0, float(settings["proactive_check_interval_seconds"])
                        )
                    else:
                        interval_sec = max(
                            10.0,
                            float(settings.get("proactive_check_interval_minutes", 0.5)) * 60.0,
                        )
                    if (
                        self._last_proactive_check is not None
                        and (now - self._last_proactive_check).total_seconds() < interval_sec
                    ):
                        continue
                    if self.generation_queue.is_busy() or self._has_active_passive_replies():
                        continue
                    if not await self._is_llm_ready(settings):
                        continue
                    self._last_proactive_check = now
                    await self.evaluate_proactive_all(now=now)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._log_debug(
                        "自発ループエラー",
                        {
                            "error": format_llm_error(exc),
                            "error_type": type(exc).__name__,
                        },
                    )
        except asyncio.CancelledError:
            return

    async def evaluate_proactive_all(
        self,
        now: Optional[datetime] = None,
        rng: Optional[Callable[[], float]] = None,
    ) -> dict[str, Any]:
        """Evaluate proactive lottery across eligible characters (1 candidate/roll per cycle)."""
        if self.generation_queue.is_busy() or self._has_active_passive_replies():
            return {"triggered": False, "reason": "queue_busy"}
        settings = self.db.get_settings()
        current_real = now or datetime.now()
        boost = self.get_boost_state(settings, current_real)
        if boost["active"]:
            if boost["character_id"] is not None:
                target = self.db.get_character(boost["character_id"])
                ordered = [target] if target else []
            else:
                all_chars = self.db.list_characters()
                pool = [c for c in all_chars if not c.get("is_muted")] or all_chars
                spoken_list = list(self._boost_spoken_order)
                spoken_set = set(spoken_list)
                never_spoken = [c for c in pool if int(c["id"]) not in spoken_set]
                already_spoken = [c for c in pool if int(c["id"]) in spoken_set]
                random.shuffle(never_spoken)
                already_spoken.sort(
                    key=lambda c: (
                        spoken_list.index(int(c["id"])),
                        self.db.get_runtime_state(int(c["id"]))["proactive_unanswered_count"],
                    )
                )
                ordered = never_spoken + already_spoken

            for c in ordered:
                res = await self.evaluate_proactive_once(
                    character_id=c["id"], now=current_real, rng=rng
                )
                if res.get("triggered"):
                    res["character_id"] = c["id"]
                    self._record_boost_speaker(int(c["id"]))
                    return res
            return {"triggered": False, "reason": "none_triggered"}

        if not settings.get("proactive_enabled", True):
            return {"triggered": False, "reason": "disabled"}

        all_chars = self.db.list_characters()
        per_char_cd_min = float(settings.get("proactive_cooldown_minutes", 90))
        group_cd_min = float(settings.get("group_proactive_cooldown_minutes", 20))
        group_max_unans = max(2, int(settings.get("group_proactive_max_unanswered", 5)))
        min_follow_m = float(settings.get("proactive_followup_min_minutes", 360))
        max_follow_m = float(settings.get("proactive_followup_max_minutes", 4320))

        followup_eligible: list[dict[str, Any]] = []
        group_eligible: list[dict[str, Any]] = []
        solo_initial_eligible: list[dict[str, Any]] = []
        for c in all_chars:
            if not c.get("proactive_enabled", True):
                continue
            cid = c["id"]
            pending = self._pending_read_tasks.get(cid)
            if (pending and not pending.done()) or self._get_lock(cid).locked():
                continue
            if self.db.get_unread_user_messages(cid):
                continue

            is_grp = bool(c.get("is_group"))
            cd_min = group_cd_min if is_grp else per_char_cd_min
            st = self.db.get_runtime_state(cid)
            if st.get("last_interaction_at"):
                try:
                    last_int_dt = datetime.fromisoformat(st["last_interaction_at"])
                    if (current_real - last_int_dt).total_seconds() / 60.0 < cd_min:
                        continue
                except ValueError:
                    pass

            unanswered = st["proactive_unanswered_count"]
            if is_grp:
                if unanswered < group_max_unans:
                    group_eligible.append(c)
                elif unanswered == group_max_unans:
                    last_pro_iso = st.get("last_proactive_at")
                    if not last_pro_iso:
                        continue
                    try:
                        mins_since = (
                            current_real - datetime.fromisoformat(last_pro_iso)
                        ).total_seconds() / 60.0
                    except ValueError:
                        continue
                    if min_follow_m <= mins_since <= max_follow_m:
                        followup_eligible.append(c)
            else:
                if unanswered >= 2:
                    continue
                if unanswered == 1:
                    last_pro_iso = st.get("last_proactive_at")
                    if not last_pro_iso:
                        continue
                    try:
                        mins_since = (
                            current_real - datetime.fromisoformat(last_pro_iso)
                        ).total_seconds() / 60.0
                    except ValueError:
                        continue
                    if min_follow_m <= mins_since <= max_follow_m:
                        followup_eligible.append(c)
                else:
                    solo_initial_eligible.append(c)

        if followup_eligible:
            chosen = random.choice(followup_eligible)
            res = await self.evaluate_proactive_once(
                character_id=chosen["id"], now=current_real, rng=rng
            )
            if res.get("triggered"):
                res["character_id"] = chosen["id"]
            return res

        if group_eligible and solo_initial_eligible:
            grp_weight = float(settings.get("group_proactive_slot_weight", 0.45))
            if random.random() < grp_weight:
                chosen = random.choice(group_eligible)
            else:
                chosen = random.choice(solo_initial_eligible)
        elif group_eligible:
            chosen = random.choice(group_eligible)
        elif solo_initial_eligible:
            chosen = random.choice(solo_initial_eligible)
        else:
            return {"triggered": False, "reason": "none_eligible"}

        res = await self.evaluate_proactive_once(
            character_id=chosen["id"], now=current_real, rng=rng
        )
        if res.get("triggered"):
            res["character_id"] = chosen["id"]
        return res

    async def evaluate_proactive_once(
        self,
        character_id: Optional[int] = None,
        now: Optional[datetime] = None,
        rng: Optional[Callable[[], float]] = None,
    ) -> dict[str, Any]:
        """Run one proactive lottery cycle respecting boost mode or cooldown/anti-spam rules."""
        settings = self.db.get_settings()
        current_real = now or datetime.now()
        boost = self.get_boost_state(settings, current_real)

        char = (
            self.db.get_character(character_id)
            if character_id is not None
            else self.db.get_active_character()
        )
        if not char:
            return {"triggered": False, "reason": "no_character"}
        cid = char["id"]

        in_boost = boost["active"] and (
            boost["character_id"] is None or boost["character_id"] == cid
        )

        if not in_boost:
            if not settings.get("proactive_enabled", True):
                return {"triggered": False, "reason": "disabled"}
            if not char.get("proactive_enabled", True):
                return {"triggered": False, "reason": "character_proactive_disabled"}

        pending = self._pending_read_tasks.get(cid)
        if (pending and not pending.done()) or self._get_lock(cid).locked():
            return {"triggered": False, "reason": "busy"}
        if self.db.get_unread_user_messages(cid):
            return {"triggered": False, "reason": "unread_user_messages"}

        is_group = bool(char.get("is_group"))
        state = self.db.get_runtime_state(cid)
        if in_boost:
            cooldown_min = float(settings.get("boost_cooldown_minutes", 2.0))
        elif is_group:
            cooldown_min = float(settings.get("group_proactive_cooldown_minutes", 20))
        else:
            cooldown_min = float(settings.get("proactive_cooldown_minutes", 90))
        if state.get("last_interaction_at"):
            try:
                last_dt = datetime.fromisoformat(state["last_interaction_at"])
                elapsed_min = (current_real - last_dt).total_seconds() / 60.0
                if elapsed_min < cooldown_min:
                    return {
                        "triggered": False,
                        "reason": "cooldown",
                        "remaining_minutes": round(cooldown_min - elapsed_min, 1),
                    }
            except ValueError:
                pass

        schedules = self.db.get_schedules()
        sched_ctx = evaluate_schedule(
            resolve_now(settings.get("debug_time_override", "")) if now is None else current_real,
            schedules,
        )

        rand_fn = rng or random.random
        unanswered = state["proactive_unanswered_count"]

        if in_boost:
            max_unanswered = max(1, int(settings.get("boost_max_unanswered", 4)))
            if unanswered >= max_unanswered:
                return {"triggered": False, "reason": "boost_unanswered_limit"}
            prob = float(settings.get("boost_probability", 0.78))
            roll = rand_fn()
            if roll >= prob:
                await self._log_debug(
                    "ブースト抽選スキップ",
                    {"roll": round(roll, 3), "prob": prob, "character_id": cid},
                )
                return {"triggered": False, "reason": "boost_lottery_missed"}
            if is_group:
                mode = "group_banter" if unanswered > 0 else "initial"
            else:
                mode = "followup" if (unanswered > 0 and unanswered % 2 == 1) else "initial"
            delivered = await self._execute_proactive(
                cid,
                mode=mode,
                sched_ctx=sched_ctx,
                now_real=current_real,
                boost_mode=True,
            )
            return {"triggered": True, "mode": mode, "boost": True, "count": len(delivered)}

        if is_group:
            group_max_unans = max(2, int(settings.get("group_proactive_max_unanswered", 5)))
            if unanswered >= group_max_unans + 1:
                return {"triggered": False, "reason": "unanswered_limit"}
            if unanswered == group_max_unans:
                last_pro_iso = state.get("last_proactive_at")
                if not last_pro_iso:
                    return {"triggered": False, "reason": "unanswered_waiting"}
                try:
                    last_pro_dt = datetime.fromisoformat(last_pro_iso)
                    mins_since_pro = (current_real - last_pro_dt).total_seconds() / 60.0
                except ValueError:
                    return {"triggered": False, "reason": "invalid_timestamp"}
                min_m = float(settings.get("proactive_followup_min_minutes", 360))
                max_m = float(settings.get("proactive_followup_max_minutes", 4320))
                if mins_since_pro < min_m or mins_since_pro > max_m:
                    return {"triggered": False, "reason": "followup_window_missed"}
                prob = float(settings.get("proactive_followup_prob", 0.18))
                if sched_ctx.level == "Low":
                    prob *= 0.5
                roll = rand_fn()
                if roll >= prob:
                    return {"triggered": False, "reason": "followup_lottery_missed"}
                silence_hours = max(1, round(mins_since_pro / 60.0))
                delivered = await self._execute_proactive(
                    cid,
                    mode="followup",
                    sched_ctx=sched_ctx,
                    now_real=current_real,
                    silence_hours=silence_hours,
                )
                return {"triggered": True, "mode": "followup", "count": len(delivered)}

            prob = min(
                0.85,
                get_proactive_probability(sched_ctx.level, settings)
                * float(settings.get("group_proactive_prob_mult", 2.2)),
            )
            roll = rand_fn()
            if roll >= prob:
                await self._log_debug(
                    "グループ自発抽選ハズレ",
                    {"roll": round(roll, 3), "prob": round(prob, 3), "level": sched_ctx.level},
                )
                return {"triggered": False, "reason": "lottery_missed", "level": sched_ctx.level}

            mode = "initial" if unanswered == 0 else "group_banter"
            delivered = await self._execute_proactive(
                cid, mode=mode, sched_ctx=sched_ctx, now_real=current_real
            )
            return {"triggered": True, "mode": mode, "count": len(delivered)}

        if unanswered >= 2:
            return {"triggered": False, "reason": "unanswered_limit"}

        if unanswered == 1:
            last_pro_iso = state.get("last_proactive_at")
            if not last_pro_iso:
                return {"triggered": False, "reason": "unanswered_waiting"}
            try:
                last_pro_dt = datetime.fromisoformat(last_pro_iso)
                mins_since_pro = (current_real - last_pro_dt).total_seconds() / 60.0
            except ValueError:
                return {"triggered": False, "reason": "invalid_timestamp"}

            min_m = float(settings.get("proactive_followup_min_minutes", 360))
            max_m = float(settings.get("proactive_followup_max_minutes", 4320))
            if mins_since_pro < min_m or mins_since_pro > max_m:
                return {"triggered": False, "reason": "followup_window_missed"}

            prob = float(settings.get("proactive_followup_prob", 0.18))
            if sched_ctx.level == "Low":
                prob *= 0.5
            roll = rand_fn()
            if roll >= prob:
                await self._log_debug(
                    "長期未返信催促抽選ハズレ",
                    {"roll": round(roll, 3), "prob": prob, "level": sched_ctx.level},
                )
                return {"triggered": False, "reason": "followup_lottery_missed"}

            silence_hours = max(1, round(mins_since_pro / 60.0))
            delivered = await self._execute_proactive(
                cid,
                mode="followup",
                sched_ctx=sched_ctx,
                now_real=current_real,
                silence_hours=silence_hours,
            )
            return {"triggered": True, "mode": "followup", "count": len(delivered)}

        # unanswered == 0 -> initial proactive lottery
        prob = get_proactive_probability(sched_ctx.level, settings)
        roll = rand_fn()
        if roll >= prob:
            await self._log_debug(
                "自発抽選ハズレ",
                {"roll": round(roll, 3), "prob": prob, "level": sched_ctx.level},
            )
            return {"triggered": False, "reason": "lottery_missed", "level": sched_ctx.level}

        delivered = await self._execute_proactive(
            cid, mode="initial", sched_ctx=sched_ctx, now_real=current_real
        )
        return {"triggered": True, "mode": "initial", "count": len(delivered)}

    def _schedule_group_aftertalk(
        self, character_id: int, *, delay_seconds: Optional[float] = None
    ) -> asyncio.Task[None]:
        """Schedule a natural member-to-member aftertalk follow-up after a group reply."""
        existing = self._group_aftertalk_tasks.pop(character_id, None)
        if existing and not existing.done():
            existing.cancel()

        async def _runner() -> None:
            try:
                settings = self.db.get_settings()
                base_delay = (
                    float(delay_seconds)
                    if delay_seconds is not None
                    else float(settings.get("group_aftertalk_delay_seconds", 18))
                )
                wait_sec = (
                    max(0.0, base_delay)
                    if delay_seconds is not None
                    else max(3.0, base_delay * random.uniform(0.8, 1.2))
                )
                await asyncio.sleep(wait_sec)
                if self.db.get_unread_user_messages(character_id):
                    return
                pending = self._pending_read_tasks.get(character_id)
                if (pending and not pending.done()) or self._get_lock(character_id).locked():
                    return
                if self.generation_queue.is_busy() or self._has_active_passive_replies():
                    return
                cur_settings = self.db.get_settings()
                if not await self._is_llm_ready(cur_settings):
                    return
                schedules = self.db.get_schedules()
                sched_ctx = evaluate_schedule(
                    resolve_now(cur_settings.get("debug_time_override", "")), schedules
                )
                await self._log_debug(
                    "グループ返信後・メンバー同士の余韻会話発火",
                    {"character_id": character_id},
                )
                await self._execute_proactive(
                    character_id,
                    mode="group_banter",
                    sched_ctx=sched_ctx,
                    now_real=datetime.now(),
                    manual=False,
                    queue_priority=PRIORITY_SOCIAL,
                    queue_kind="group_aftertalk",
                )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                await self._log_debug(
                    "グループ余韻会話エラー",
                    {"character_id": character_id, "error": format_llm_error(exc)},
                )
            finally:
                if self._group_aftertalk_tasks.get(character_id) is asyncio.current_task():
                    self._group_aftertalk_tasks.pop(character_id, None)

        task = asyncio.create_task(_runner())
        self._group_aftertalk_tasks[character_id] = task
        return task

    async def trigger_proactive_now(
        self,
        character_id: Optional[int] = None,
        mode: str = "initial",
        boost_mode: bool = False,
        manual: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Force immediate proactive message (used by Debug Panel or Boost start)."""
        char = (
            self.db.get_character(character_id)
            if character_id is not None
            else self.db.get_active_character()
        )
        if not char:
            return {"triggered": False, "reason": "no_character"}

        settings = self.db.get_settings()
        schedules = self.db.get_schedules()
        sched_ctx = evaluate_schedule(
            resolve_now(settings.get("debug_time_override", "")), schedules
        )
        safe_mode = mode if mode in ("followup", "group_banter") else "initial"
        eff_manual = (not boost_mode) if manual is None else bool(manual)
        delivered = await self._execute_proactive(
            char["id"],
            mode=safe_mode,
            sched_ctx=sched_ctx,
            now_real=datetime.now(),
            boost_mode=boost_mode,
            manual=eff_manual,
        )
        return {
            "triggered": True,
            "mode": safe_mode,
            "count": len(delivered),
            "messages": delivered,
        }

    async def _execute_proactive(
        self,
        character_id: int,
        *,
        mode: str,
        sched_ctx: Any,
        now_real: datetime,
        boost_mode: bool = False,
        silence_hours: Optional[int] = None,
        manual: bool = False,
        queue_priority: Optional[int] = None,
        queue_kind: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        lock = self._get_lock(character_id)
        async with lock:
            if self.db.get_unread_user_messages(character_id):
                return []
            character = self.db.get_character(character_id)
            if not character:
                return []
            settings = self.db.get_settings()
            history_limit = max(10, int(settings.get("history_limit", 30)))
            history = self.db.get_messages(character_id, limit=history_limit)
            group_members = (
                self.db.get_group_members(character_id)
                if character.get("is_group")
                else []
            )
            lore_entries = self.db.list_lore(character_id)
            if group_members:
                for gm in group_members:
                    for le in self.db.list_lore(int(gm["id"])):
                        lore_entries.append({**le, "_owner_name": gm["name"]})

            group_memories = (
                self.db.get_group_memories_for_character(character_id, limit_per_group=40)
                if (not group_members and settings.get("share_group_memory_to_solo", True))
                else []
            )
            cross_enabled = bool(settings.get("cross_char_interaction_enabled", True))
            consult_seed: Optional[dict[str, Any]] = None
            social_events: list[dict[str, Any]] = []
            if not group_members and cross_enabled:
                social_events = self.db.get_social_context_for_character(character_id, limit=6)
                has_recent_open_req = False
                for ev in social_events:
                    if (
                        int(ev.get("from_character_id") or 0) == character_id
                        and ev.get("event_type") == "request"
                        and ev.get("status") == "open"
                        and ev.get("created_at")
                    ):
                        try:
                            ev_dt = datetime.fromisoformat(str(ev["created_at"]))
                            ref_dt = now_real.replace(tzinfo=None) if ev_dt.tzinfo is None else now_real
                            if (ref_dt - ev_dt).total_seconds() < 4 * 3600:
                                has_recent_open_req = True
                                break
                        except ValueError:
                            pass
                if (
                    mode == "initial"
                    and not has_recent_open_req
                    and random.random() < float(settings.get("proactive_cross_char_prob", 0.25))
                ):
                    all_solo = [
                        c for c in self.db.list_characters() if not c.get("is_group")
                    ]
                    recent_topics: set[str] = set()
                    for h in history[-14:]:
                        t_val = ((h.get("metadata") or {}).get("topic_seed") or "").strip()
                        if t_val:
                            recent_topics.add(t_val)
                    for ev in social_events:
                        s_val = (ev.get("summary") or "").strip()
                        if s_val:
                            recent_topics.add(s_val)
                    consult_seed = pick_cross_char_consult_seed(
                        character, all_solo, recent_topics=recent_topics
                    )

            pending_report_pairs = [
                (int(ev["id"]), ev.get("parent_event_id"))
                for ev in social_events
                if ev.get("event_type") == "report_back"
                and ev.get("status") == "pending_notify"
            ]

            if hasattr(self.llm_client, "detect_n_ctx"):
                await self.llm_client.detect_n_ctx(settings)

            openai_messages, rag_hits, topic_seed = await build_chat_messages(
                character=character,
                history=history,
                lore_entries=lore_entries,
                schedule_ctx=sched_ctx,
                settings=settings,
                llm_client=self.llm_client,
                db=self.db,
                was_delayed=False,
                proactive_mode=mode,
                boost_mode=boost_mode,
                silence_hours=silence_hours,
                group_members=group_members,
                group_memories=group_memories,
                attachment_excerpt_fn=self._read_attachment_excerpt,
                social_events=social_events,
                proactive_consult_seed=consult_seed,
            )

            await self._log_debug(
                "自発メッセージ発火",
                {
                    "mode": mode,
                    "is_group": bool(group_members),
                    "level": sched_ctx.level,
                    "topic_seed": topic_seed,
                    "group_memories": len(group_memories),
                    "social_consult_target": consult_seed["target_name"] if consult_seed else None,
                    "rag_hits": [h["title"] for h in rag_hits],
                },
            )

            eff_settings = settings
            if group_members:
                eff_settings = {
                    **settings,
                    "max_tokens": max(int(settings.get("max_tokens", 256)), 512),
                }

            eff_priority = (
                queue_priority
                if queue_priority is not None
                else (PRIORITY_MANUAL if manual else PRIORITY_PROACTIVE)
            )
            eff_kind = queue_kind or (
                "proactive_manual" if manual else ("boost" if boost_mode else "proactive")
            )
            interrupt_ev = self._get_interrupt_event(character_id)
            if self.is_paused:
                return []
            interrupt_ev.clear()
            self._proactive_active[character_id] = True
            try:
                delivered = await self._stream_and_deliver(
                    character_id=character_id,
                    openai_messages=openai_messages,
                    settings=eff_settings,
                    is_proactive=True,
                    rag_hits=rag_hits,
                    topic_seed=topic_seed,
                    group_members=group_members,
                    interrupt_event=interrupt_ev,
                    character=character,
                    history=history,
                    queue_priority=eff_priority,
                    queue_kind=eff_kind,
                    notify_user_on_error=manual,
                )
            finally:
                self._proactive_active[character_id] = False

            was_interrupted = self._last_stream_interrupted.get(character_id, False)
            if (
                delivered
                and not was_interrupted
                and not self.db.get_unread_user_messages(character_id)
            ):
                if not group_members and cross_enabled:
                    if pending_report_pairs:
                        for rep_id, parent_id in pending_report_pairs:
                            self.db.update_social_event(rep_id, status="notified")
                            if parent_id:
                                self.db.update_social_event(int(parent_id), status="resolved")
                    if mode == "initial":
                        await self._process_social_turn_effects(
                            character=character,
                            user_text="",
                            delivered=delivered,
                            settings=settings,
                            forced_consult_target=consult_seed["target"] if consult_seed else None,
                        )
                state = self.db.get_runtime_state(character_id)
                now_iso = utc_or_local_iso(now_real)
                self.db.update_runtime_state(
                    character_id,
                    proactive_unanswered_count=state["proactive_unanswered_count"] + 1,
                    last_proactive_at=now_iso,
                    last_interaction_at=now_iso,
                )
            return delivered

    # ------------------------------------------------------------------
    # Inter-character Social Consultation, Relay & Sharing
    # ------------------------------------------------------------------
    def _schedule_social_callback(
        self, event: dict[str, Any], delay_sec: float
    ) -> None:
        target_cid = int(event["target_character_id"])
        existing = self._social_callback_tasks.pop(target_cid, None)
        if existing and not existing.done():
            existing.cancel()

        async def _runner() -> None:
            try:
                await asyncio.sleep(max(0.05, delay_sec))
                await self._execute_social_followup(event)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                await self._log_debug(
                    "キャラ間伝聞フォローエラー",
                    {"character_id": target_cid, "error": format_llm_error(exc)},
                )
            finally:
                if self._social_callback_tasks.get(target_cid) is asyncio.current_task():
                    self._social_callback_tasks.pop(target_cid, None)

        self._social_callback_tasks[target_cid] = asyncio.create_task(_runner())

    async def _execute_social_followup(
        self, event: dict[str, Any]
    ) -> list[dict[str, Any]]:
        ev_id = int(event["id"])
        target_cid = int(event["target_character_id"])
        pending_task = self._pending_read_tasks.get(target_cid)
        if (pending_task and not pending_task.done()) or self.db.get_unread_user_messages(
            target_cid
        ):
            return []

        lock = self._get_lock(target_cid)
        async with lock:
            latest_ev = self.db.get_social_event(ev_id)
            if not latest_ev or latest_ev.get("status") != "pending_notify":
                return []
            if self.db.get_unread_user_messages(target_cid):
                return []

            character = self.db.get_character(target_cid)
            if not character or character.get("is_group") or not character.get("proactive_enabled", True):
                return []

            settings = self.db.get_settings()
            if not settings.get("cross_char_interaction_enabled", True):
                return []
            if not await self._is_llm_ready(settings):
                return []

            schedules = self.db.get_schedules()
            sched_ctx = evaluate_schedule(
                resolve_now(settings.get("debug_time_override", "")), schedules
            )
            history_limit = max(10, int(settings.get("history_limit", 30)))
            history = self.db.get_messages(target_cid, limit=history_limit)
            lore_entries = self.db.list_lore(target_cid)
            group_memories = (
                self.db.get_group_memories_for_character(target_cid, limit_per_group=40)
                if settings.get("share_group_memory_to_solo", True)
                else []
            )

            if hasattr(self.llm_client, "detect_n_ctx"):
                await self.llm_client.detect_n_ctx(settings)

            openai_messages, rag_hits, topic_seed = await build_chat_messages(
                character=character,
                history=history,
                lore_entries=lore_entries,
                schedule_ctx=sched_ctx,
                settings=settings,
                llm_client=self.llm_client,
                db=self.db,
                was_delayed=False,
                proactive_mode="social_followup",
                group_members=[],
                group_memories=group_memories,
                attachment_excerpt_fn=self._read_attachment_excerpt,
                social_report_event=latest_ev,
            )

            await self._log_debug(
                "キャラ間伝聞フォロー発火",
                {
                    "event_id": ev_id,
                    "character_id": target_cid,
                    "from_character_id": latest_ev["from_character_id"],
                    "from_name": latest_ev.get("from_name", ""),
                },
            )

            interrupt_ev = self._get_interrupt_event(target_cid)
            if self.is_paused:
                return []
            interrupt_ev.clear()
            self._proactive_active[target_cid] = True
            try:
                delivered = await self._stream_and_deliver(
                    character_id=target_cid,
                    openai_messages=openai_messages,
                    settings=settings,
                    is_proactive=True,
                    rag_hits=rag_hits,
                    topic_seed=topic_seed,
                    group_members=[],
                    interrupt_event=interrupt_ev,
                    character=character,
                    history=history,
                    queue_priority=PRIORITY_SOCIAL,
                    queue_kind="social_followup",
                    notify_user_on_error=False,
                )
            finally:
                self._proactive_active[target_cid] = False

            was_interrupted = self._last_stream_interrupted.get(target_cid, False)
            if (
                delivered
                and not was_interrupted
                and not self.db.get_unread_user_messages(target_cid)
            ):
                self.db.update_social_event(ev_id, status="notified")
                parent_id = latest_ev.get("parent_event_id")
                if parent_id:
                    self.db.update_social_event(int(parent_id), status="resolved")
                now_iso = utc_or_local_iso()
                self.db.update_runtime_state(
                    target_cid,
                    last_proactive_at=now_iso,
                    last_interaction_at=now_iso,
                )
            return delivered

    async def _process_social_turn_effects(
        self,
        *,
        character: dict[str, Any],
        user_text: str,
        delivered: list[dict[str, Any]],
        settings: dict[str, Any],
        forced_consult_target: Optional[dict[str, Any]] = None,
    ) -> None:
        if not delivered or character.get("is_group"):
            return
        if not settings.get("cross_char_interaction_enabled", True):
            return

        cid = int(character["id"])
        text_bubbles = [
            m.get("content", "")
            for m in delivered
            if not isinstance((m.get("metadata") or {}).get("attachment"), dict) and not stamp_of(m)
        ]
        assistant_text = "\n".join(t for t in text_bubbles if t).strip()
        all_solo = [c for c in self.db.list_characters() if not c.get("is_group")]
        solo_by_id = {int(c["id"]): c for c in all_solo}
        now_dt = datetime.now()
        user_name = (character.get("user_name") or "あなた").strip()

        # Step A: Check whether user's message to this character fulfilled any open requests from others
        if user_text.strip():
            open_reqs = self.db.get_open_requests_for_target(cid, limit=5)
            for req in open_reqs:
                req_from_id = int(req["from_character_id"])
                requester = solo_by_id.get(req_from_id)
                if not match_open_request_action(
                    req, user_text, assistant_text, requester
                ):
                    continue
                self.db.update_social_event(int(req["id"]), status="acted")
                delay_sec = (
                    0.35
                    if settings.get("debug_fast_mode")
                    else float(max(5, int(settings.get("social_callback_delay_seconds", 45))))
                )
                notify_after = (
                    (now_dt + timedelta(seconds=delay_sec))
                    .replace(microsecond=0)
                    .isoformat()
                )
                u_short = " ".join(user_text.splitlines()).strip()[:60]
                a_short = " ".join(assistant_text.splitlines()).strip()[:80]
                rep_summary = (
                    f"{character['name']}が{user_name}から「{u_short}」と言われ、"
                    f"「{a_short or '素直に受け止めた'}」と反応したことを{requester['name'] if requester else '仲間'}に話した"
                )
                rep_ev = self.db.create_social_event(
                    from_character_id=cid,
                    target_character_id=req_from_id,
                    event_type="report_back",
                    status="pending_notify",
                    summary=rep_summary,
                    detail={
                        "original_request": req.get("summary", ""),
                        "user_action": u_short,
                        "target_reaction": a_short,
                    },
                    parent_event_id=int(req["id"]),
                    notify_after=notify_after,
                )
                await self._log_debug(
                    "他キャラへの伝聞イベント生成",
                    {
                        "report_event_id": rep_ev["id"],
                        "from": character["name"],
                        "to": requester["name"] if requester else req_from_id,
                        "delay_sec": delay_sec,
                    },
                )
                if requester and requester.get("proactive_enabled", True):
                    self._schedule_social_callback(rep_ev, delay_sec)

        # Step B: Detect new consultation / request about another character
        req_target_ids: set[int] = set()
        consult = detect_consultation_request(
            assistant_text,
            character,
            all_solo,
            forced_target=forced_consult_target,
        )
        if consult is not None:
            tgt = consult["target"]
            tgt_id = int(tgt["id"])
            since_10m = (now_dt - timedelta(minutes=10)).replace(microsecond=0).isoformat()
            if not self.db.has_recent_social_event(cid, tgt_id, "request", since_10m):
                created_req = self.db.create_social_event(
                    from_character_id=cid,
                    target_character_id=tgt_id,
                    event_type="request",
                    status="open",
                    summary=consult["summary"],
                    detail={"topic_text": consult["topic_text"]},
                )
                req_target_ids.add(tgt_id)
                await self._log_debug(
                    "他キャラ相談・依頼イベント記録",
                    {
                        "request_event_id": created_req["id"],
                        "from": character["name"],
                        "target": tgt["name"],
                    },
                )

        # Step C: Share delivered attachments (.md/.txt) with mentioned characters
        for m in delivered:
            att = (m.get("metadata") or {}).get("attachment")
            if not isinstance(att, dict) or not att.get("id"):
                continue
            combined_ctx = f"{user_text}\n{assistant_text}\n{att.get('filename', '')}\n{att.get('summary', '')}"
            att_targets = find_mentioned_characters(combined_ctx, character, all_solo)
            for tgt in att_targets[:2]:
                tgt_id = int(tgt["id"])
                share_ev = self.db.create_social_event(
                    from_character_id=cid,
                    target_character_id=tgt_id,
                    event_type="data_share",
                    status="shared",
                    summary=f"{att['filename']}（{att.get('summary') or '資料'}）",
                    detail={
                        "attachment_id": att["id"],
                        "filename": att["filename"],
                        "summary": att.get("summary", ""),
                    },
                )
                await self._log_debug(
                    "キャラ間データ共有",
                    {
                        "share_event_id": share_ev["id"],
                        "from": character["name"],
                        "to": tgt["name"],
                        "filename": att["filename"],
                    },
                )

        # Step D: Share conversation snippets with connected characters mentioned
        shares = detect_conversation_share(
            user_text,
            assistant_text,
            character,
            all_solo,
            self.db,
            exclude_target_ids=req_target_ids,
        )
        since_15m = (now_dt - timedelta(minutes=15)).replace(microsecond=0).isoformat()
        for sh in shares:
            tgt = sh["target"]
            tgt_id = int(tgt["id"])
            if self.db.has_recent_social_event(cid, tgt_id, "conversation_share", since_15m):
                continue
            self.db.create_social_event(
                from_character_id=cid,
                target_character_id=tgt_id,
                event_type="conversation_share",
                status="shared",
                summary=sh["summary"],
                detail=sh["detail"],
            )
