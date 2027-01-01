"""Roleplay prompt builder with KV-cache-friendly static prefix, RAG injection, and role alternation."""

from __future__ import annotations

import asyncio
from datetime import datetime
import random
from typing import Any, Callable, Optional

from backend.attachments import detect_attachment_intent
from backend.config import DEFAULT_TOPIC_SEEDS
from backend.database import history_window_max
from backend.llm_client import reserve_output_tokens
from backend.long_memory import LongMemory, perfect_members, perfect_memory_rule
from backend.rag import _cosine_counter, _normalize, extract_ngrams, retrieve_dual_rag
from backend.schedule import ScheduleContext


CASUAL_CHAT_SEEDS = [
    "特にこれといった用事はないけれど、ふと相手のことが浮かんで少しだけ話したくなって連絡する",
    "作業が一区切りついたタイミングで、用事はないけれど少し雑談したくなって声をかける",
    "大した用件ではないけれど、何となく今どうしているか気になってメッセージを送る",
    "用事があるわけではないけれど、少しだけ相手と話したくなって素直に話しかける",
]

OPEN_TOPIC_ANGLES = [
    "いま目の前の天気・気温・空模様や季節感について思ったこと",
    "今日のご飯・飲み物・おやつ・カフェメニューなど食の話題",
    "最近ハマっていること・見つけた面白い動画や本・音楽などの趣味話",
    "身の回りや作業場でさっき起きたちょっとした小さな一コマ",
    "相手に聞いてみたい気軽な二択や素朴な好みについての質問",
    "最近の小さな失敗談・うっかり話や、ちょっと嬉しかった出来事",
    "次の休みや今週末にやってみたいこと・気になっているお出かけ先",
    "相手の最近の調子や普段の過ごし方についてふと気になったこと",
    "持ち物・文房具・買い物で見かけた気になる雑貨やガジェットの話",
    "この時間帯ならではの気分（眠気・集中・ひと息・夜更かしなど）",
    "自分の得意分野や普段の習慣にまつわる、ちょっとした豆知識や小ネタ",
    "もし〇〇だったらどうするか、というたわいない想像や雑談",
    "最近よく聴いている曲や、ふと思い出した昔の小さな思い出",
    "疲れた時のリフレッシュ方法や、お互いにおすすめしたい気分転換",
    "身近なところで最近ちょっとした話題になっている噂や微笑ましいニュース",
    "今のうちに相手と軽く相談・おしゃべりしておきたい何気ない思いつき",
]

GROUP_OPEN_TOPIC_ANGLES = [
    "おやつ・差し入れ・食事の好みや買い出しをめぐる楽しい相談",
    "メンバーのちょっとした癖や最近のうっかりハプニングいじり",
    "用事のあとや次の休みの日にみんなで何をしたいか決める作戦会議",
    "たわいない二択（「どっち派？」など）をめぐるメンバー同士のミニ討論",
    "いつもの集まり場所で見つけた小さな発見や物の配置をめぐるやり取り",
    "その時間帯の眠気や疲れ・天気に対する各メンバーらしい反応",
    "最近のちょっとした成功やハマっていることの共有とリアクション",
    "それぞれが最近気になっている流行やおすすめアイテムの紹介",
    "普段の作業や担当のちょっとした分担・お礼の掛け合い",
    "ふと思いついた無茶ぶりや「もしも話」から広がるわいわい雑談",
]


def _extract_recent_topic_hints(
    history: list[dict[str, Any]], max_snippets: int = 4
) -> tuple[set[str], list[str]]:
    """Collect recently used topic seeds and concise assistant snippets for anti-repetition."""
    used_seeds: set[str] = set()
    snippets: list[str] = []
    seen_snippets: set[str] = set()

    for msg in reversed(history[-14:]):
        meta = msg.get("metadata") or {}
        seed = (meta.get("topic_seed") or "").strip()
        if seed:
            used_seeds.add(seed)
        if msg.get("role") == "assistant" and len(snippets) < max_snippets:
            raw = (msg.get("content") or "").strip()
            if not raw or raw.startswith("（"):
                continue
            first_line = raw.splitlines()[0].strip()
            if len(first_line) > 42:
                first_line = first_line[:39].rstrip() + "..."
            if first_line and first_line not in seen_snippets:
                seen_snippets.add(first_line)
                snippets.append(first_line)

    return used_seeds, snippets


def _pick_open_angle(is_group: bool, recent_used: set[str]) -> str:
    """Pick an open-ended conversation angle not used recently."""
    pool = GROUP_OPEN_TOPIC_ANGLES if is_group else OPEN_TOPIC_ANGLES
    fresh = [a for a in pool if a not in recent_used]
    return random.choice(fresh or pool)


def _pick_topic_seed(
    character: dict[str, Any],
    schedule_ctx: ScheduleContext,
    recent_used: Optional[set[str]] = None,
) -> str:
    char_seeds = [s.strip() for s in character.get("topic_seeds", []) if s and s.strip()]
    if char_seeds:
        if recent_used:
            fresh = [s for s in char_seeds if s not in recent_used]
            if fresh:
                return random.choice(fresh)
        return random.choice(char_seeds)
    bucket_seeds = list(DEFAULT_TOPIC_SEEDS.get(schedule_ctx.time_bucket, []))
    if not bucket_seeds:
        return "予定や進捗について確認・相談したい用件"
    if recent_used:
        fresh_b = [s for s in bucket_seeds if s not in recent_used]
        if fresh_b:
            return random.choice(fresh_b)
    return random.choice(bucket_seeds)


def _truncate_clean(text: str, max_len: int) -> str:
    """Truncate text cleanly at sentence boundaries where possible."""
    clean = " ".join((text or "").strip().splitlines()).strip()
    if len(clean) <= max_len:
        return clean
    chunk = clean[:max_len]
    cut = max(chunk.rfind("。"), chunk.rfind("！"), chunk.rfind("？"))
    if cut >= int(max_len * 0.45):
        return chunk[: cut + 1].strip()
    return chunk[: max(1, max_len - 1)].rstrip() + "…"


def _compact_group_member_card(member: dict[str, Any], default_user_name: str) -> str:
    """Build a concise per-member profile card that fits 3-4 member groups inside 4K ctx."""
    u_name = (member.get("user_name") or default_user_name or "あなた").strip()
    lines = [
        f"▼ {member['name']}（呼び名：{u_name}）",
        f"性格: {_truncate_clean(member.get('persona') or '', 125)}",
    ]

    raw_speech = (member.get("speech_style") or "").strip()
    if raw_speech:
        speech_lines = [ln.strip() for ln in raw_speech.splitlines() if ln.strip()][:2]
        speech_compact = _truncate_clean(" / ".join(speech_lines), 105)
        if speech_compact:
            lines.append(f"口調: {speech_compact}")

    raw_ng = (member.get("ng_rules") or "").strip()
    if raw_ng:
        skip_tokens = ("ト書き", "吹き出し", "改行", "長々と", "1〜3", "4行")
        ng_lines = [
            ln.strip()
            for ln in raw_ng.splitlines()
            if ln.strip() and not any(tok in ln for tok in skip_tokens)
        ][:2]
        ng_compact = _truncate_clean(" / ".join(ng_lines), 75)
        if ng_compact:
            lines.append(f"注意: {ng_compact}")

    return "\n".join(lines)


def estimate_messages_tokens(
    messages: list[dict[str, str]], *, token_scale: float = 1.0
) -> int:
    """Conservatively estimate prompt tokens (Japanese CJK-aware) for context budgeting."""
    total = 32.0
    for msg in messages:
        total += 8.0
        content = msg.get("content") or ""
        for ch in content:
            total += 0.85 if ord(ch) > 0x7F else 0.35
    return max(1, int(total * max(0.5, float(token_scale))))


_OPTIONAL_CONTEXT_PREFIXES = (
    "共有データ参照",
    "直近の添付ファイル参照",
    "参加中のグループチャットでの出来事",
    "他キャラとのつながり",
    "参照されたワールド・資料知識",
    "想起されたキャラクター記憶",
    "想起された記憶・設定",
    "思い出した過去の会話",
    "直近で既に出た話題",
    "話題の広げ方",
)

_BLOCK_HEADER_PREFIXES = (
    "現在時刻:",
    "割り込み状況:",
    "相手が立て続けに",
    "グループ会話方針:",
    "話題の広げ方:",
    "直近で既に出た話題",
    "想起されたキャラクター記憶",
    "参照されたワールド・資料知識",
    "想起された記憶・設定:",
    "思い出した過去の会話",
    "参加中のグループチャットでの出来事",
    "直近の添付ファイル参照",
    "他キャラとのつながり",
    "共有データ参照",
    "添付ファイル要請:",
    "添付ファイル機能:",
    "他キャラからの伝聞・続報",
    "自発メッセージ指示",
    "自発グループ会話指示",
    "メンバー同士の自律会話指示:",
    "長期未返信への",
    "【重要・自発発信ルール】",
)


def _split_context_blocks(context_body: str) -> list[str]:
    blocks: list[str] = []
    for raw_ln in context_body.splitlines():
        if not raw_ln.strip():
            continue
        if any(raw_ln.startswith(pref) for pref in _BLOCK_HEADER_PREFIXES) or not blocks:
            blocks.append(raw_ln)
        else:
            blocks[-1] += "\n" + raw_ln
    return blocks


def _compress_tail_context(
    last_msg: dict[str, str], *, target_drop_chars: int
) -> bool:
    """Drop or shrink optional <context> blocks inside last_msg without touching <reminder>."""
    content = last_msg.get("content") or ""
    ctx_marker = "\n\n<context>\n"
    rem_marker = "\n</context>\n<reminder>\n"
    ctx_pos = content.find(ctx_marker)
    rem_pos = content.find(rem_marker)
    if ctx_pos < 0 or rem_pos < 0 or rem_pos <= ctx_pos:
        return False

    body_before = content[:ctx_pos]
    ctx_body = content[ctx_pos + len(ctx_marker) : rem_pos]
    rem_tail = content[rem_pos:]
    blocks = _split_context_blocks(ctx_body)
    if not blocks:
        return False

    changed = False
    dropped_chars = 0
    for pref in _OPTIONAL_CONTEXT_PREFIXES:
        if dropped_chars >= target_drop_chars:
            break
        for idx, blk in enumerate(list(blocks)):
            if blk.startswith(pref):
                removed = blocks.pop(idx)
                dropped_chars += len(removed) + 1
                changed = True
                break

    if changed:
        last_msg["content"] = body_before + ctx_marker + "\n".join(blocks) + rem_tail
    return changed


def _prompt_budget(n_ctx: int, max_tokens: int) -> int:
    return max(512, int(n_ctx) - int(max_tokens) - 160)


def fit_messages_to_context(
    messages: list[dict[str, str]],
    *,
    n_ctx: int,
    max_tokens: int,
    is_group: bool = False,
    static_fewshot_msgs: int = 0,
    token_scale: float = 1.0,
) -> list[dict[str, str]]:
    """Trim history / optional context / excess few-shots only when exceeding n_ctx budget."""
    _ = is_group
    prompt_budget = _prompt_budget(n_ctx, max_tokens)
    if estimate_messages_tokens(messages, token_scale=token_scale) <= prompt_budget:
        return messages

    work = [{"role": m["role"], "content": m["content"]} for m in messages]

    def _over_budget() -> bool:
        return estimate_messages_tokens(work, token_scale=token_scale) > prompt_budget

    def _repair_alternation() -> None:
        if len(work) <= 1:
            return
        while len(work) > 2 and work[1]["role"] != "user":
            work.pop(1)
        idx = 2
        while idx < len(work):
            if work[idx]["role"] == work[idx - 1]["role"]:
                work[idx - 1]["content"] += "\n" + work[idx]["content"]
                work.pop(idx)
            else:
                idx += 1

    # Stage 1: Drop oldest conversation history turns before the final turn
    hist_start = 1 + max(0, int(static_fewshot_msgs))
    while _over_budget() and len(work) - 1 > hist_start:
        if len(work) - 2 > hist_start and work[hist_start]["role"] == "user" and work[hist_start + 1]["role"] == "assistant":
            del work[hist_start : hist_start + 2]
        else:
            del work[hist_start]
        _repair_alternation()

    # Stage 2: Shrink/drop optional <context> blocks in the final user turn
    while _over_budget() and len(work) > 1:
        est = estimate_messages_tokens(work, token_scale=token_scale)
        need_chars = max(120, int((est - prompt_budget) / max(0.5, 0.85 * token_scale)))
        if not _compress_tail_context(work[-1], target_drop_chars=need_chars):
            break

    # Stage 3: Drop trailing few-shot pairs if still over budget (keep >= 2 pairs first, then 0 if tight)
    min_fewshot_keep = 4
    while _over_budget() and hist_start > 1 + min_fewshot_keep and len(work) > 5:
        drop_at = hist_start - 2
        if drop_at >= 1:
            del work[drop_at : drop_at + 2]
            hist_start -= 2
            _repair_alternation()
        else:
            break
    while _over_budget() and hist_start >= 3 and len(work) > 3:
        drop_at = hist_start - 2
        del work[drop_at : drop_at + 2]
        hist_start -= 2
        _repair_alternation()

    # Stage 4: Final safety net on oversized tail body or system prompt
    if _over_budget() and len(work) > 1:
        tail = work[-1]["content"]
        ctx_marker = "\n\n<context>\n"
        ctx_pos = tail.find(ctx_marker)
        if ctx_pos > 120:
            est = estimate_messages_tokens(work, token_scale=token_scale)
            excess_chars = int((est - prompt_budget) / max(0.5, 0.85 * token_scale)) + 80
            keep = max(80, ctx_pos - excess_chars)
            work[-1]["content"] = "（一部省略）" + tail[ctx_pos - keep :]

    for _ in range(4):
        if not (_over_budget() and work and work[0]["role"] == "system"):
            break
        est = estimate_messages_tokens(work, token_scale=token_scale)
        excess_chars = int((est - prompt_budget) / max(0.35, 0.55 * token_scale)) + 80
        sys_txt = work[0]["content"]
        if len(sys_txt) <= excess_chars + 240:
            break
        work[0]["content"] = sys_txt[: len(sys_txt) - excess_chars].rstrip() + "\n（以下省略）"

    return work


def _compute_time_gap_note(history: list[dict[str, Any]]) -> str:
    """Return a concise Japanese note when there is a noticeable gap since the prior exchange."""
    if not history:
        return ""
    idx = len(history) - 1
    latest_user_dt: Optional[datetime] = None
    while idx >= 0 and history[idx].get("role") == "user":
        raw_ts = (history[idx].get("created_at") or "").strip()
        if latest_user_dt is None and raw_ts:
            try:
                latest_user_dt = datetime.fromisoformat(raw_ts)
            except ValueError:
                pass
        idx -= 1
    if latest_user_dt is None or idx < 0:
        return ""

    prior_ts = (history[idx].get("created_at") or "").strip()
    if not prior_ts:
        return ""
    try:
        prior_dt = datetime.fromisoformat(prior_ts)
    except ValueError:
        return ""

    if (latest_user_dt.tzinfo is None) != (prior_dt.tzinfo is None):
        latest_user_dt = latest_user_dt.replace(tzinfo=None)
        prior_dt = prior_dt.replace(tzinfo=None)

    delta_min = (latest_user_dt - prior_dt).total_seconds() / 60.0
    if delta_min < 30.0:
        return ""
    if delta_min < 180.0:
        if delta_min >= 60.0:
            hours = max(1, round(delta_min / 60.0))
            return f"前回のやり取りから約{hours}時間ぶり"
        return f"前回のやり取りから約{round(delta_min)}分ぶり"
    hours = delta_min / 60.0
    if hours < 20.0:
        return f"前回の会話から約{max(3, round(hours))}時間ぶり"
    days = max(1, round(hours / 24.0))
    return f"前回の会話から約{days}日ぶり（久しぶりに連絡が来た）"


def _select_group_memory_lines(
    group_memories: list[dict[str, Any]],
    char_name: str,
    query: str,
    *,
    max_chars: int = 560,
) -> list[str]:
    """Select compact, relevant + recent group chat snippets within a strict character budget."""
    if not group_memories:
        return []

    flat_items: list[dict[str, Any]] = []
    q_norm = _normalize(query or "")
    q_grams = extract_ngrams(query or "") if q_norm else None

    for grp in group_memories:
        g_name = grp.get("group_name") or "グループ"
        u_name = grp.get("user_name") or "あなた"
        member_names = grp.get("member_names") or []
        msgs = grp.get("messages") or []
        group_hit = bool(q_norm and _normalize(g_name) in q_norm) or (
            "グループ" in (query or "")
        )
        member_hit = any(
            _normalize(m) in q_norm
            for m in member_names
            if m and m != char_name and _normalize(m)
        ) if q_norm else False

        for local_idx, m in enumerate(msgs):
            role = m.get("role")
            raw_text = (m.get("content") or "").strip()
            att = (m.get("metadata") or {}).get("attachment")
            if isinstance(att, dict) and att.get("filename"):
                snippet_src = f"[添付「{att['filename']}」: {att.get('summary') or '資料'}]"
            else:
                snippet_src = " ".join(raw_text.splitlines()).strip()
            if not snippet_src or role not in ("user", "assistant"):
                continue

            if role == "user":
                speaker = u_name
            else:
                sname = (m.get("sender_name") or "").strip()
                speaker = "あなた" if (sname == char_name or not sname) else sname

            if len(snippet_src) > 75:
                snippet_src = snippet_src[:72].rstrip() + "..."

            created_at = m.get("created_at") or ""
            hhmm = created_at[11:16] if len(created_at) >= 16 else "--:--"
            line = f"- [グループ「{g_name}」 {hhmm}] {speaker}: {snippet_src}"

            score = 0.0
            if q_grams is not None:
                doc_grams = extract_ngrams(f"{g_name} {speaker} {snippet_src}")
                score = _cosine_counter(q_grams, doc_grams)
                if group_hit or member_hit:
                    score += 0.12

            flat_items.append(
                {
                    "group_id": grp.get("group_id"),
                    "local_idx": local_idx,
                    "created_at": created_at,
                    "msg_id": int(m.get("id") or 0),
                    "score": score,
                    "line": line,
                }
            )

    if not flat_items:
        return []

    chosen_keys: list[tuple[Any, int]] = []
    seen: set[tuple[Any, int]] = set()
    used_chars = 0

    def _try_add(item: dict[str, Any]) -> bool:
        nonlocal used_chars
        key = (item["group_id"], item["local_idx"])
        if key in seen:
            return True
        line_len = len(item["line"]) + 1
        if used_chars + line_len > max_chars and chosen_keys:
            return False
        seen.add(key)
        chosen_keys.append(key)
        used_chars += line_len
        return True

    # 1. Relevant hits from query similarity (plus 1 prior context turn if room)
    if q_grams is not None:
        by_group_idx = {(it["group_id"], it["local_idx"]): it for it in flat_items}
        ranked = sorted(flat_items, key=lambda x: (x["score"], x["msg_id"]), reverse=True)
        for cand in ranked:
            if cand["score"] < 0.22:
                break
            prev_item = by_group_idx.get((cand["group_id"], cand["local_idx"] - 1))
            if prev_item is not None:
                _try_add(prev_item)
            if not _try_add(cand):
                break
            if len(chosen_keys) >= 4:
                break

    # 2. Most recent group continuity (up to 3 latest items)
    recent_sorted = sorted(flat_items, key=lambda x: (x["created_at"], x["msg_id"]))
    for item in reversed(recent_sorted[-4:]):
        if len(chosen_keys) >= 6:
            break
        if not _try_add(item):
            break

    # Output in chronological order
    item_by_key = {(it["group_id"], it["local_idx"]): it for it in flat_items}
    selected = [item_by_key[k] for k in chosen_keys]
    selected.sort(key=lambda x: (x["created_at"], x["msg_id"]))
    return [it["line"] for it in selected]


def _pick_recalled_attachment(
    history: list[dict[str, Any]], query: str
) -> Optional[dict[str, Any]]:
    """Return attachment dict if the user query appears to reference a recent attachment."""
    recent_atts: list[dict[str, Any]] = []
    for msg in reversed(history):
        att = (msg.get("metadata") or {}).get("attachment")
        if isinstance(att, dict) and att.get("id") and att.get("filename"):
            recent_atts.append(att)
            if len(recent_atts) >= 3:
                break
    if not recent_atts:
        return None

    q = (query or "").strip()
    if not q:
        return None
    q_norm = _normalize(q)
    for att in recent_atts:
        fname = att["filename"]
        stem = fname.rsplit(".", 1)[0]
        if (_normalize(fname) and _normalize(fname) in q_norm) or (
            len(_normalize(stem)) >= 2 and _normalize(stem) in q_norm
        ):
            return att

    ref_words = ("ファイル", "添付", "メモ", "資料", "さっきの", "中身", "内容", "修正", "直して", "書き直")
    if any(w in q for w in ref_words):
        return recent_atts[0]
    return None


def _format_social_context_lines(
    social_events: list[dict[str, Any]],
    *,
    query: str,
    user_name: str = "あなた",
    attachment_excerpt_fn: Optional[Callable[[str], Optional[str]]] = None,
    max_chars: int = 480,
) -> tuple[list[str], Optional[tuple[str, str]]]:
    """Build compact budget-capped social context lines and optional shared attachment excerpt."""
    if not social_events:
        return [], None

    def _priority(ev: dict[str, Any]) -> int:
        et = ev.get("event_type")
        st = ev.get("status")
        if et == "report_back" and st == "pending_notify":
            return 0
        if et == "data_share":
            return 1
        if et == "conversation_share":
            return 2
        if et == "report_back":
            return 3
        return 4

    ordered = sorted(
        social_events,
        key=lambda e: (_priority(e), -int(e.get("id") or 0)),
    )
    lines: list[str] = []
    used = 0
    for ev in ordered:
        et = ev.get("event_type")
        st = ev.get("status")
        from_name = ev.get("from_name") or "他キャラ"
        summary = (ev.get("summary") or "").strip()
        if not summary:
            continue
        if et == "report_back" and st == "pending_notify":
            line = f"- 【最新・{from_name}から聞いた話】{summary}（この機会に{user_name}へ自然にお礼や反応を伝えてよい）"
        elif et == "report_back":
            line = f"- [{from_name}から聞いた話] {summary}"
        elif et == "data_share":
            detail = ev.get("detail") or {}
            fname = detail.get("filename") or "資料"
            line = f"- [{from_name}から共有されたデータ] 『{fname}』（{summary}）"
        elif et == "conversation_share":
            line = f"- [{from_name}とのやり取り・伝聞] {summary}"
        elif et == "request":
            line = f"- [あなたが以前{user_name}に相談した件] {summary}"
        else:
            line = f"- {summary}"

        if used + len(line) + 1 > max_chars and lines:
            break
        lines.append(line)
        used += len(line) + 1

    # On-demand shared attachment excerpt recall when user asks about shared data
    shared_excerpt: Optional[tuple[str, str]] = None
    if attachment_excerpt_fn is not None and query:
        q_norm = _normalize(query)
        ref_words = ("データ", "資料", "ファイル", "メモ", "共有", "送って", "見せて", "中身")
        has_generic_ref = any(w in query for w in ref_words)
        for ev in ordered:
            if ev.get("event_type") != "data_share":
                continue
            detail = ev.get("detail") or {}
            att_id = str(detail.get("attachment_id") or "")
            fname = str(detail.get("filename") or "")
            from_name = str(ev.get("from_name") or "")
            if not att_id or not fname:
                continue
            stem = fname.rsplit(".", 1)[0]
            fname_hit = (_normalize(fname) in q_norm) or (
                len(_normalize(stem)) >= 2 and _normalize(stem) in q_norm
            )
            sender_hit = bool(from_name and _normalize(from_name) in q_norm)
            if fname_hit or (has_generic_ref and (sender_hit or True)):
                try:
                    raw_ex = attachment_excerpt_fn(att_id)
                except Exception:
                    raw_ex = None
                if raw_ex:
                    if len(raw_ex) > 350:
                        raw_ex = raw_ex[:347].rstrip() + "..."
                    shared_excerpt = (f"{from_name}共有『{fname}』", raw_ex)
                    break

    return lines, shared_excerpt


def build_attachment_messages(
    *,
    character: dict[str, Any],
    speaker_character: Optional[dict[str, Any]],
    filename: str,
    ext: str,
    purpose: str,
    recent_history: list[dict[str, Any]],
    just_said_lines: list[str],
    user_name: str = "あなた",
) -> list[dict[str, str]]:
    """Build a compact Stage-2 OpenAI prompt to author a clean .md/.txt/.csv/.json file."""
    author_char = speaker_character or character
    author_name = author_char.get("name") or character["name"]
    persona = (author_char.get("persona") or character.get("persona") or "").strip()
    if len(persona) > 220:
        persona = persona[:217].rstrip() + "..."

    fmt_rules = {
        ".md": "見出し(#, ##)、箇条書き(- )、チェックリスト(- [ ])を使った見やすいMarkdown形式で書くこと。",
        ".txt": "Markdown記号(# や **)は使わず、見出し行・区切り線・箇条書き・メモ形式の読みやすいプレーンテキスト(TXT)で書くこと。",
        ".csv": "1行目にヘッダー行を置き、2行目以降にUTF-8のカンマ区切りデータを書くこと。",
        ".json": "有効なJSONオブジェクトまたはJSON配列のみを出力すること。",
    }
    fmt_guide = fmt_rules.get(ext.lower(), fmt_rules[".md"])

    system_msg = (
        f"あなたは「{author_name}」として、{user_name}に渡す添付ファイル「{filename}」の本文を作成する。\n"
        f"キャラ概要: {persona}\n"
        f"形式ルール: {fmt_guide}\n"
        "出力ルール（厳守）:\n"
        "- ファイルの本文データだけをそのまま出力すること。\n"
        "- ```markdown や ``` などのコードブロック囲み、前置き（「はい、作りました」）、挨拶、解説は一切書かないこと。\n"
        "- 実用的で読みやすく、適度にキャラクターらしい視点・丁寧さを含めること（冗長すぎず400〜1200字程度を目安に簡潔にまとめる）。"
    )

    turn_snippets: list[str] = []
    for msg in recent_history[-5:]:
        r = msg.get("role")
        if r not in ("user", "assistant"):
            continue
        att = (msg.get("metadata") or {}).get("attachment")
        if isinstance(att, dict) and att.get("filename"):
            txt = f"[添付: {att['filename']} ({att.get('summary') or ''})]"
        else:
            txt = " ".join((msg.get("content") or "").splitlines()).strip()
        if not txt:
            continue
        if len(txt) > 120:
            txt = txt[:117].rstrip() + "..."
        who = user_name if r == "user" else (msg.get("sender_name") or author_name)
        turn_snippets.append(f"{who}: {txt}")

    if just_said_lines:
        said_block = "\n".join(f"- {ln}" for ln in just_said_lines[-3:])
    else:
        said_block = "（特になし）"

    user_msg = (
        f"作成するファイル名: {filename}\n"
        f"作成目的・内容: {purpose or '会話の流れに沿った実用的なメモ・資料'}\n\n"
        "直近の会話:\n"
        + ("\n".join(turn_snippets) if turn_snippets else "（初回作成）")
        + f"\n\n直前にあなたが送ったチャット発言:\n{said_block}\n\n"
        "上記を踏まえ、添付ファイル本文のみを出力してください。"
    )
    return [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_msg},
    ]


async def build_chat_messages(
    *,
    character: dict[str, Any],
    history: list[dict[str, Any]],
    lore_entries: list[dict[str, Any]],
    schedule_ctx: ScheduleContext,
    settings: dict[str, Any],
    llm_client: Any = None,
    db: Any = None,
    was_delayed: bool = False,
    was_interrupted: bool = False,
    batched_user_count: int = 1,
    proactive_mode: Optional[str] = None,  # None | "initial" | "followup" | "social_followup"
    boost_mode: bool = False,
    silence_hours: Optional[int] = None,
    proactive_casual: Optional[bool] = None,
    proactive_free_topic: Optional[bool] = None,
    group_members: Optional[list[dict[str, Any]]] = None,
    group_memories: Optional[list[dict[str, Any]]] = None,
    attachment_excerpt_fn: Optional[Callable[[str], Optional[str]]] = None,
    social_events: Optional[list[dict[str, Any]]] = None,
    social_report_event: Optional[dict[str, Any]] = None,
    proactive_consult_seed: Optional[dict[str, Any]] = None,
    memory: Optional[LongMemory] = None,
    memory_log: Optional[list[dict[str, Any]]] = None,
) -> tuple[list[dict[str, str]], list[dict[str, Any]], Optional[str]]:
    """Build OpenAI chat messages list, returning (messages, rag_hits, topic_seed).

    ``memory`` adds the long-term record and recall; what was recalled goes to ``memory_log``.
    """
    user_name = (character.get("user_name") or "あなた").strip()
    char_name = character["name"]
    is_group = bool(character.get("is_group") and group_members)
    members_list = list(group_members or [])

    # Build sharply focused RAG query & inspect recent topic hints for anti-repetition
    recent_user_texts = [
        m["content"] for m in history[-6:] if m.get("role") == "user"
    ]
    used_seeds, recent_snippets = _extract_recent_topic_hints(history)
    topic_seed: Optional[str] = None
    is_casual_proactive = False
    is_free_topic = False
    if proactive_mode == "social_followup" and social_report_event is not None:
        topic_seed = (social_report_event.get("summary") or "").strip() or "仲間から聞いた感謝・続報"
        rag_query = topic_seed
    elif proactive_mode == "initial":
        casual_prob = float(settings.get("proactive_casual_chat_prob", 0.25))
        if boost_mode:
            casual_prob = max(casual_prob, 0.55)
        is_casual_proactive = (
            proactive_casual if proactive_casual is not None else (random.random() < casual_prob)
        )
        if is_casual_proactive:
            casual_angle = _pick_open_angle(is_group, used_seeds)
            topic_seed = casual_angle
            rag_query = f"{char_name} {casual_angle} {schedule_ctx.slot_label}"
        elif proactive_consult_seed and proactive_consult_seed.get("topic"):
            topic_seed = str(proactive_consult_seed["topic"])
            rag_query = f"{proactive_consult_seed.get('target_name', '')} {topic_seed}".strip()
        else:
            if proactive_free_topic is not None:
                is_free_topic = bool(proactive_free_topic)
            elif proactive_casual is False:
                is_free_topic = False
            else:
                free_prob = float(settings.get("proactive_free_topic_prob", 0.70))
                is_free_topic = random.random() < free_prob

            if is_free_topic:
                topic_seed = _pick_open_angle(is_group, used_seeds)
                rag_query = f"{char_name} {topic_seed} {schedule_ctx.slot_label}"
            else:
                topic_seed = _pick_topic_seed(character, schedule_ctx, recent_used=used_seeds)
                rag_query = topic_seed
    elif proactive_mode == "group_banter":
        recent_asst_lines = [
            " ".join((m.get("content") or "").splitlines()).strip()
            for m in history[-6:]
            if m.get("role") == "assistant" and (m.get("content") or "").strip()
        ]
        if recent_asst_lines and random.random() < 0.55:
            last_asst = recent_asst_lines[-1][:60]
            topic_seed = "直前の会話の続き・別メンバーの合流"
            rag_query = f"{char_name} {last_asst}".strip()
        else:
            topic_seed = _pick_open_angle(True, used_seeds)
            rag_query = f"{char_name} {topic_seed} {schedule_ctx.slot_label}"
    elif proactive_mode == "followup":
        rag_query = " ".join(recent_user_texts[-1:] + ["気遣い 追撃"])
    elif recent_user_texts:
        latest = recent_user_texts[-1].strip()
        if len(latest) <= 6 and len(recent_user_texts) >= 2:
            rag_query = f"{recent_user_texts[-2].strip()} {latest}"
        else:
            rag_query = latest
    else:
        rag_query = ""

    owner_by_lore_id = {
        int(e["id"]): e["_owner_name"]
        for e in lore_entries
        if e.get("id") is not None and e.get("_owner_name")
    }

    eff_rag_settings = (
        {**settings, "rag_top_k": max(4, int(settings.get("rag_top_k", 2)))}
        if is_group
        else settings
    )
    dual_hits = await retrieve_dual_rag(
        rag_query,
        lore_entries,
        eff_rag_settings,
        llm_client=llm_client,
        db=db,
        max_per_owner=2 if is_group else None,
    )
    char_rag_hits = dual_hits["character_rag"]
    data_rag_hits = dual_hits["data_rag"]
    rag_hits = char_rag_hits + data_rag_hits

    core_lore = [h for h in char_rag_hits if h.get("always_include")]
    dynamic_lore = [h for h in char_rag_hits if not h.get("always_include")]
    core_data_lore = [h for h in data_rag_hits if h.get("always_include")]
    dynamic_data_lore = [h for h in data_rag_hits if not h.get("always_include")]

    # Static system prefix (byte-identical across turns so llama.cpp KV cache hits maximally)
    sections: list[str] = []
    if is_group:
        member_names_str = "・".join(m["name"] for m in members_list)
        sections.append(
            f"あなたはOrcaTalkのグループチャット「{char_name}」（参加メンバー：{member_names_str}）の複数キャラクターを一括で演じ、相手（呼び名：{user_name}）とのやり取りだけでなくメンバー同士でも盛んに会話・掛け合いを行う。\n"
            f"【グループ概要】\n{character['persona'].strip()}"
        )
        member_cards: list[str] = [
            _compact_group_member_card(m, user_name) for m in members_list
        ]
        sections.append("【参加キャラクター個別設定（厳守）】\n" + "\n\n".join(member_cards))

        group_core = [h for h in core_lore if h["id"] not in owner_by_lore_id]
        if group_core:
            sections.append(
                "【グループ共通設定】\n"
                + "\n".join(f"- [{item['title']}] {item['content']}" for item in group_core)
            )
    else:
        sections.append(
            f"あなたは「{char_name}」として、相手（呼び名：{user_name}）とOrcaTalk（チャットアプリ）でリアルタイムに会話する。\n"
            f"【キャラクター設定】\n{character['persona'].strip()}"
        )

    speech_style = (character.get("speech_style") or "").strip()
    if speech_style:
        sections.append(f"【口調・話し方ルール（厳守）】\n{speech_style}")

    ng_rules = (character.get("ng_rules") or "").strip()
    if ng_rules:
        sections.append(f"【厳守事項・キャラ崩壊防止】\n{ng_rules}")

    state_lines: list[str] = []
    if character.get("relationship_stage"):
        state_lines.append(f"- 関係性: {character['relationship_stage']}")
    if character.get("current_mood"):
        state_lines.append(f"- 普段の傾向: {character['current_mood']}")
    if character.get("current_scenario"):
        state_lines.append(f"- 主な活動場所・雰囲気: {character['current_scenario']}")
    if state_lines:
        state_lines.append(
            "- 運用: 毎回この状況に固定せず、時刻や会話の流れで場所・気分・話題を自由に変化させてよい"
        )
        sections.append("【基本の関係性・普段の雰囲気（目安）】\n" + "\n".join(state_lines))

    if not is_group and core_lore:
        core_lines = [f"- [{item['title']}] {item['content']}" for item in core_lore]
        sections.append("【キャラクターの基本設定・知識（CharacterRAG）】\n" + "\n".join(core_lines))

    if core_data_lore:
        data_core_lines = [f"- [{item['title']}] {item['content']}" for item in core_data_lore]
        sections.append("【ワールド基本設定・共有知識（DataRAG）】\n" + "\n".join(data_core_lines))

    if is_group:
        first_member = members_list[0]["name"]
        second_member = members_list[1]["name"] if len(members_list) >= 2 else first_member
        sections.append(
            "【グループ返信フォーマット（必須）】\n"
            f"必ず各行の先頭を「メンバー名: 台詞」の形式で書き、吹き出しを分けたい箇所で実際の改行を入れること（「\\n」の文字ではなく実改行を使う）。\n"
            f"例：\n{first_member}: ねぇねぇ{second_member}、これどう思う？\n{second_member}: ちょっと待って、勝手なこと言わないでよ！\n"
            f"全員が順番に{user_name}へ一言ずつ返事するだけにせず、キャラ同士が名前を呼び合い、直前の他メンバーの発言にツッコミ・同意・からかい・質問を返しながら盛んに掛け合うこと（半分以上の吹き出しをキャラ同士の直接のやり取りにし、適宜{user_name}も巻き込む）。\n"
            f"1回の返答で話題に合う2〜4人が計4〜6吹き出し（同じキャラがツッコミ返し等で複数回発言してよい）でテンポよく掛け合うこと。{user_name}: などユーザー側の台詞は絶対に書かないこと。全員の口調・一人称を混ぜず、ト書きや行動描写（*〜* や（〜））は絶対に使わないこと。"
        )
    else:
        sections.append(
            "【返信スタイル（必須）】\n"
            "メッセンジャーアプリのような短いチャットとして返信すること。吹き出しを分けたい箇所で改行を入れること（「\\n」という文字そのものではなく実際の改行で区切ること）。1吹き出しは1〜2文以内に収めること。\n"
            "自然な会話のテンポ（1〜3吹き出し程度）を心がけ、ト書きや地の文（*〜* や（行動描写））は使わず台詞だけを送ること。"
        )

    sections.append(
        "【会話の多様性・話題づくり（重要）】\n"
        "直後に続く会話例（Few-shot）は口調・一人称・テンポの見本専用であり、例の話題や決まり文句は使い回さないこと。"
        "毎回同じ定番ネタに固定せず、キャラの日常・興味・時間帯・会話の流れからAI自身が新しい話題・感想・素朴な質問を自由に考えて広げること。"
    )

    sliced = history[-history_window_max(settings) :]
    eff_n_ctx = int(
        getattr(llm_client, "detected_n_ctx", None)
        or settings.get("llm_context_size", 4096)
        or 4096
    )
    if not (settings.get("memory_recall_enabled", True) and sliced and sliced[0].get("id")):
        memory = None

    system_prompt = "\n\n".join(sections)
    openai_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]

    # Static few-shot dialogue examples right after system prompt (KV-cached on Turn 2+)
    ex_limit = 4 if is_group else 6
    static_fewshot_msgs = 0
    for ex in character.get("example_dialogues", [])[:ex_limit]:
        u_txt = (ex.get("user") or "").strip()
        a_txt = (ex.get("assistant") or "").strip()
        if u_txt and a_txt:
            openai_messages.append({"role": "user", "content": u_txt})
            openai_messages.append({"role": "assistant", "content": a_txt})
            static_fewshot_msgs += 2

    # Conversation history with strict role alternation (merges consecutive user/assistant bubbles with '\n')
    merged_history: list[dict[str, str]] = []
    for msg in sliced:
        role = msg.get("role")
        att = (msg.get("metadata") or {}).get("attachment")
        if isinstance(att, dict) and att.get("filename"):
            att_summary = (att.get("summary") or "テキスト資料").strip()
            content = f"（添付ファイル「{att['filename']}」を送信済み：{att_summary}）"
        else:
            content = (msg.get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        if is_group and role == "assistant":
            sname = (msg.get("sender_name") or "").strip()
            if sname and not content.startswith(f"{sname}:") and not content.startswith(f"{sname}："):
                content = f"{sname}: {content}"
        if merged_history and merged_history[-1]["role"] == role:
            merged_history[-1]["content"] += f"\n{content}"
        else:
            merged_history.append({"role": role, "content": content})

    elapsed_desc = (
        f"約{silence_hours}時間ほど返事がない"
        if silence_hours
        else "長時間返事がない"
    )

    # Always close out any lingering user turn and append a clear proactive initiation trigger
    if proactive_mode:
        if merged_history and merged_history[-1]["role"] == "user":
            merged_history.append(
                {"role": "assistant", "content": "（前回のやり取りから時間が経過した）"}
            )
        if proactive_mode == "social_followup" and social_report_event is not None:
            rep_from = social_report_event.get("from_name") or "仲間"
            pro_reason = (
                f"{rep_from}から先ほどの件の話を聞き、{user_name}へお礼や反応を伝えたくて自分から連絡する"
            )
        elif proactive_mode == "group_banter":
            if topic_seed == "直前の会話の続き・別メンバーの合流":
                pro_reason = (
                    f"{user_name}はまだ見ていないが、直前のグループ内の話を受けて別メンバーがツッコミや反応を返し、メンバー同士で会話を広げる"
                )
            else:
                pro_reason = (
                    f"切り口ヒント「{topic_seed}」などを着想にして、グループ内のメンバー同士で自然な日常雑談・掛け合いを始める"
                )
        elif proactive_mode == "followup":
            if is_group:
                pro_reason = (
                    f"前回の連絡から{elapsed_desc}。メンバー同士で『{user_name}忙しいのかな』『今のうちにこっちの話を進めよう』等と掛け合いながら気遣う"
                )
            else:
                pro_reason = f"前回の連絡から{elapsed_desc}。用件のさりげない催促か相手を心配する連絡を1回だけ送る"
        elif is_casual_proactive:
            if is_group:
                pro_reason = f"特に大きな用事はないが、ヒント「{topic_seed}」などを着想にしてグループ内で日常の雑談・掛け合いを始め、流れで相手にも声をかける"
            else:
                pro_reason = f"特に大きな用事はないが、ヒント「{topic_seed}」などをゆるい着想にして自分から新鮮な雑談を話しかける"
        elif is_free_topic:
            if is_group:
                pro_reason = f"切り口ヒント「{topic_seed}」だけをゆるい着想にして、具体的な話題はメンバー自身で自由に考えながら会話を始める"
            else:
                pro_reason = f"切り口ヒント「{topic_seed}」だけをゆるい着想にして、具体的な話題をあなた自身でゼロから考えて自分から話しかける"
        else:
            if is_group:
                pro_reason = f"話題「{topic_seed}」をめぐってグループ内でメンバー同士が盛り上がりながら会話を始める"
            else:
                pro_reason = f"具体的な用件・相談「{topic_seed}」があって自分から連絡する"

        if proactive_mode == "group_banter":
            trigger_text = (
                f"[システム通知：グループチャット内でメンバー同士が自然に会話・掛け合いを行うターンです（{user_name}は今は発言していません）]\n"
                f"時刻: {schedule_ctx.time_str}（{schedule_ctx.slot_label}）\n"
                f"今回の流れ: {pro_reason}"
            )
        else:
            if is_group:
                trigger_head = (
                    f"[システム通知：相手（{user_name}）からは現在メッセージは届いていません。"
                    "返信ではなく、グループ内でメンバーたちが自分たちから会話を始めるターンです]\n"
                )
            else:
                trigger_head = (
                    f"[システム通知：相手（{user_name}）からは現在メッセージは届いていません。"
                    "返信ではなく、あなたから最初に話しかけるターンです]\n"
                )
            trigger_text = (
                trigger_head
                + f"時刻: {schedule_ctx.time_str}（{schedule_ctx.slot_label}）\n"
                + f"今回あなたから話しかけるきっかけ: {pro_reason}"
            )
        merged_history.append({"role": "user", "content": trigger_text})

    # Ensure role alternation across example_dialogues -> merged_history boundary
    # and guarantee first non-system turn is always 'user' (required by Gemma 4 template).
    if len(openai_messages) == 1 and merged_history and merged_history[0]["role"] == "assistant":
        openai_messages.append({"role": "user", "content": "（会話開始）"})

    for item in merged_history:
        if len(openai_messages) > 1 and openai_messages[-1]["role"] == item["role"]:
            openai_messages[-1]["content"] += f"\n{item['content']}"
        else:
            openai_messages.append({"role": item["role"], "content": item["content"]})

    # Per-turn dynamic context & post-history reminder appended at the very end so prior turns stay KV-cached
    context_lines: list[str] = []
    time_line = (
        f"現在時刻: {schedule_ctx.date_str}（{schedule_ctx.weekday_ja}） {schedule_ctx.time_str}"
        f" / 活動レベル {schedule_ctx.level}: {schedule_ctx.context_text}"
    )
    if not proactive_mode:
        gap_note = _compute_time_gap_note(sliced)
        if gap_note:
            time_line += f" / {gap_note}"
    if was_delayed:
        time_line += " / 少し手が離せず返信が遅れた状況なので自然に一言触れてもよい"
    context_lines.append(time_line)

    if was_interrupted:
        context_lines.append(
            "割り込み状況: 相手があなたの返信の途中で続けてメッセージを送ってきた。直前に自分が送った内容と重複せず、新しい発言に自然に反応して会話を続けること。"
        )
    if not proactive_mode and batched_user_count >= 2:
        context_lines.append(
            f"相手が立て続けに{batched_user_count}件メッセージを送ってきたので、すべての内容に目を通した上でまとめて自然に返答すること。"
        )
    if not proactive_mode and is_group:
        context_lines.append(
            f"グループ会話方針: 全員が順番に{user_name}へ返事するだけでなく、直前の他メンバーの発言にツッコミ・同意・からかい・質問を返しながらキャラ同士の掛け合いを盛んに展開すること（計4〜6吹き出し、{user_name}役の発言禁止）。"
        )
    if not proactive_mode:
        context_lines.append(
            "話題の広げ方: 定型的な相槌や毎回同じ定番ネタだけで終わらせず、キャラ自身の視点から新しい感想・日常の小ネタ・相手への素朴な質問を自然に交えて会話を広げてよい（Few-shotの話題使い回し禁止）。"
        )
    if recent_snippets and (proactive_mode or len(history) >= 4):
        anti_lines = "\n".join(f"- {s}" for s in recent_snippets)
        context_lines.append(
            "直近で既に出た話題（同じネタ・言い回しの繰り返し禁止）:\n" + anti_lines
        )

    if dynamic_lore:
        lore_lines = []
        for item in dynamic_lore:
            owner = owner_by_lore_id.get(item["id"])
            tag = f"{owner} / {item['title']}" if owner else item["title"]
            lore_lines.append(f"- [{tag}] {item['content']}")
        context_lines.append("想起されたキャラクター記憶（CharacterRAG）:\n" + "\n".join(lore_lines))

    if dynamic_data_lore:
        data_lines = [
            f"- [{item['title']}] {item['content']}" for item in dynamic_data_lore
        ]
        context_lines.append("参照されたワールド・資料知識（DataRAG）:\n" + "\n".join(data_lines))

    # Group-to-solo memory recall (strictly inside <context> so KV-cache static prefix stays intact)
    if (
        not is_group
        and settings.get("share_group_memory_to_solo", True)
        and group_memories
    ):
        group_lines = _select_group_memory_lines(
            group_memories,
            char_name,
            rag_query,
            max_chars=560,
        )
        if group_lines:
            context_lines.append(
                "参加中のグループチャットでの出来事（個人チャットでも自然に覚えていてよい。"
                "ただし今は1対1の個人チャットなので「名前: 台詞」形式は使わず、あなた一人の台詞だけ返すこと）:\n"
                + "\n".join(group_lines)
            )

    # On-demand attachment excerpt recall (only when user references a recent attachment)
    if attachment_excerpt_fn is not None and not proactive_mode:
        recalled_att = _pick_recalled_attachment(sliced, rag_query)
        if recalled_att is not None:
            try:
                excerpt = attachment_excerpt_fn(str(recalled_att["id"]))
            except Exception:
                excerpt = None
            if excerpt:
                context_lines.append(
                    f"直近の添付ファイル参照（「{recalled_att['filename']}」抜粋）:\n{excerpt}"
                )

    # Cross-character social relay & shared conversation/data context (solo chats)
    if (
        not is_group
        and settings.get("cross_char_interaction_enabled", True)
        and social_events
        and proactive_mode != "social_followup"
    ):
        soc_lines, shared_excerpt = _format_social_context_lines(
            social_events,
            query=rag_query,
            user_name=user_name,
            attachment_excerpt_fn=attachment_excerpt_fn if not proactive_mode else None,
            max_chars=480,
        )
        if soc_lines:
            context_lines.append(
                "他キャラとのつながり・最近の伝聞・共有情報（自然に記憶として活かしてよい）:\n"
                + "\n".join(soc_lines)
            )
        if shared_excerpt is not None:
            s_label, s_body = shared_excerpt
            context_lines.append(f"共有データ参照（{s_label} 抜粋）:\n{s_body}")

    # Gated attachment directive cue (only when file/document intent or initial proactive topic)
    if settings.get("attachments_enabled", True):
        latest_u = recent_user_texts[-1].strip() if recent_user_texts else ""
        is_hint, is_explicit, pref_ext = detect_attachment_intent(latest_u)
        if not proactive_mode and is_explicit:
            context_lines.append(
                f"添付ファイル要請: 相手はファイル（{pref_ext}等）の送付を求めている。"
                f"短い返答の最終行に必ず [FILE: 分かりやすいファイル名{pref_ext} | 内容の短い要約] を1行だけ書くこと。"
                "ファイル本文はチャット吹き出しに絶対に書かないこと。"
            )
        elif (not proactive_mode and is_hint) or proactive_mode == "initial":
            context_lines.append(
                "添付ファイル機能: メモ・一覧・レシピ・議事録・資料などをファイルで渡すのが自然な時だけ、"
                "最終行に [FILE: ファイル名.md | 内容の短い要約] を1行だけ付けてよい"
                "（本文は書かず、普段の雑談では無理に使わないこと）。"
            )

    if proactive_mode == "social_followup" and social_report_event is not None:
        rep_from = social_report_event.get("from_name") or "仲間"
        rep_detail = social_report_event.get("detail") or {}
        orig_req = (rep_detail.get("original_request") or "以前相談した件").strip()
        rep_sum = (social_report_event.get("summary") or "").strip()
        context_lines.append(
            "他キャラからの伝聞・続報（今まさにこの件で自分から連絡する場面）:\n"
            f"- 元の依頼・相談: {orig_req}\n"
            f"- {rep_from}から聞いた話: {rep_sum}\n"
            f"自発メッセージ指示: {rep_from}からその話を聞いた流れで、{user_name}へのお礼・感謝（または続報・感想）をキャラらしい口調で1〜2吹き出しで自然に送ること。"
        )
    elif proactive_mode == "initial":
        boost_note = (
            " 今は特に相手とおしゃべりしたい気分でテンションが高め。"
            if boost_mode
            else ""
        )
        if is_group:
            if is_casual_proactive:
                context_lines.append(
                    f"自発グループ会話指示: 今回はメンバー同士の自然な日常雑談・掛け合いから始める場面。ゆるい着想ヒント「{topic_seed}」などを参考に、具体的な内容はメンバー自身で自由に考え、名前を呼び合いながら楽しげにやり取りして計4〜6吹き出しで始めること（全員が{user_name}だけに話しかけないこと）。{boost_note}"
                )
            elif is_free_topic:
                context_lines.append(
                    f"自発グループ会話指示（AI自由話題）: 切り口ヒント「{topic_seed}」だけをゆるい着想にして、具体的な話題はメンバー自身で自由に考え、キャラ同士で名前を呼び合いながら盛んに掛け合って計4〜6吹き出しで会話を始めること（必要なら{user_name}も巻き込む）。{boost_note}"
                )
            else:
                context_lines.append(
                    f"自発グループ会話指示: 話題「{topic_seed}」をきっかけに、メンバー同士でツッコミや相談を交えて盛んに掛け合いながら（必要なら{user_name}も巻き込みつつ）計4〜6吹き出しで会話を始めること（※定型文にせず自分たちなりの切り口を膨らませてよい）。{boost_note}"
                )
        elif is_casual_proactive:
            context_lines.append(
                f"自発メッセージ指示: 今回は具体的な用事や相談ではなく、「特に用事があるわけじゃないけど、ちょっと話したくて／気になって連絡した」という素直な気持ちを表現しつつ、ゆるい着想ヒント「{topic_seed}」などを参考に毎回同じ挨拶にせずあなた自身で新鮮な雑談ネタを考えて1〜2吹き出しで自然に話しかけること。{boost_note}"
            )
        elif is_free_topic:
            context_lines.append(
                f"自発メッセージ指示（AI自由話題）: 切り口ヒント「{topic_seed}」だけをゆるい着想にして、具体的な話題・日常の出来事・素朴な質問はあなた自身でゼロから自由に考えて1〜2吹き出しで話しかけること（定番ネタやFew-shotの焼き直しは禁止）。{boost_note}"
            )
        else:
            context_lines.append(
                f"自発メッセージ指示: 具体的な用件・相談・報告「{topic_seed}」を自然な理由として切り出し、1〜2吹き出しで簡潔に送ること（※定型文にせず、自分なりの新しい切り口や小ネタを自由に膨らませてよい）。{boost_note}"
            )
    elif proactive_mode == "group_banter":
        boost_note = (
            " 今はグループチャットが盛り上がっている気分で少しテンションが高め。"
            if boost_mode
            else ""
        )
        context_lines.append(
            f"メンバー同士の自律会話指示: 今は{user_name}が発言していない間に、グループ内のメンバーたち同士で自然に会話・掛け合いを楽しんでいる場面。"
            f"{user_name}への挨拶や呼びかけは基本的に不要（最後に軽く一言振る程度まで）。"
            f"メンバー同士で名前を呼び合い、ツッコミ・同意・ボケ・相談だけで計4〜6吹き出しをテンポよく展開すること。{boost_note}"
        )
    elif proactive_mode == "followup":
        boost_note = (
            " おしゃべりしたい気分が続いているので軽やかに話題を広げてよい。"
            if boost_mode
            else ""
        )
        if is_group:
            context_lines.append(
                f"長期未返信へのグループ会話指示: 前回の連絡から{elapsed_desc}状況。メンバー同士で{user_name}の様子を気遣ったり前回の話題を軽く続けたりしながら、責めすぎず3〜5吹き出しで掛け合うこと。{boost_note}"
            )
        else:
            context_lines.append(
                f"長期未返信への催促・心配指示: 前回の連絡から{elapsed_desc}状況。前回の用件のさりげない催促、または体調や忙しさを気遣う心配の一言を、責めすぎずキャラらしい距離感で1〜2吹き出しで送ること。{boost_note}"
            )

    if proactive_mode:
        if is_group:
            context_lines.append(
                f"【重要・自発発信ルール】今は{user_name}からメッセージが来たわけではなく、グループ内でメンバーたちが自分たちから会話を始める場面。"
                f"{user_name}の発言への受動的な返事（「はい、わかりました」「ありがとうございます」等）や「{user_name}:」の台詞は絶対に書かず、"
                "キャラ同士の掛け合いや話題提起から始めること。"
            )
        else:
            context_lines.append(
                "【重要・自発発信ルール】今は相手からメッセージが来たわけではなく、あなたから先にチャットを送る場面。"
                "相手の発言への返事（「はい、わかりました」「ありがとうございます」「どうしましたか？」「了解です」等の受動的な相槌・回答）は絶対にせず、"
                "自分から呼びかけて話題を切り出すこと。"
            )

    author_note = (character.get("author_note") or "").strip()
    if not author_note:
        if is_group:
            sample_names = " / ".join(m["name"] for m in members_list[:4])
            author_note = (
                f"[グループ会話形式({sample_names}): 各行必ず「メンバー名: 台詞」で書き、{user_name}への発言だけでなくキャラ同士で盛んに掛け合いながら計4〜6吹き出しで返すこと。{user_name}役の発言・ト書き禁止。]"
            )
        else:
            author_note = (
                f"[{char_name}の口調と性格を厳守し、相手を「{user_name}」と呼び、ト書きなしの1〜3吹き出しを実際の改行区切りで返すこと。]"
            )
    if proactive_mode:
        author_note = author_note.replace("として返信", "として自分から話しかける")
        if proactive_mode == "group_banter":
            author_note += (
                f"（※メンバー同士の掛け合いを楽しむターン。{user_name}への挨拶だけの並びや{user_name}役の発言は禁止）"
            )
        elif is_group:
            author_note += (
                f"（※{user_name}への返信ではなく、グループ内でキャラ同士が掛け合いながら自分たちから会話を始める場面。{user_name}役の発言禁止）"
            )
        else:
            author_note += "（※相手への返信ではなく、自分から先に話しかける初回メッセージとして送ること）"

    def _dynamic_suffix() -> str:
        return (
            "\n\n<context>\n"
            + "\n".join(context_lines)
            + "\n</context>\n<reminder>\n"
            + author_note
            + "\n</reminder>"
        )

    if len(openai_messages) == 1:
        openai_messages.append({"role": "user", "content": ""})
    tail = openai_messages[-1]
    last_turn = tail["content"]
    tail["content"] = (last_turn + _dynamic_suffix()).strip()

    eff_max_tokens = (
        max(int(settings.get("max_tokens", 256)), 512)
        if is_group
        else int(settings.get("max_tokens", 256))
    )
    output_tokens = reserve_output_tokens(openai_messages, settings, eff_max_tokens)
    if memory is not None:
        # Memory gets the room that is left, so that it does not push out the recent talk. Only
        # a matching recall may take a little more, in exchange for the oldest bubbles.
        free = (
            _prompt_budget(eff_n_ctx, output_tokens) - estimate_messages_tokens(openai_messages)
        ) / 0.85
        if free + sum(len(m["content"]) for m in merged_history) / 2 < 500:
            memory = None  # too full: this would cost most of the recent talk
    if memory is not None:
        perfect_names = perfect_members(character, members_list)
        if perfect_names:
            rule = perfect_memory_rule(perfect_names, is_group)
            openai_messages[0]["content"] += f"\n\n{rule}"
            free -= len(rule)
        # In steps of 200, so that a slightly longer turn does not change the cached prefix.
        # 600: room for the recall block and the heading of the record.
        record = await asyncio.to_thread(
            memory.record, character, sliced, members_list, eff_n_ctx, int(free - 600) // 200 * 200
        )
        if record:
            openai_messages[0]["content"] += f"\n\n{record}"
            free -= len(record)
        if not proactive_mode:
            recall, recalled = await asyncio.to_thread(
                memory.recall,
                character,
                sliced,
                members_list,
                group_memories or [],
                eff_n_ctx,
                max(300, int(free) - 200),  # 200: the heading of the block
            )
            if recall:
                context_lines.append(recall)
                tail["content"] = (last_turn + _dynamic_suffix()).strip()
            if memory_log is not None:
                memory_log.extend(recalled)
    openai_messages = fit_messages_to_context(
        openai_messages,
        n_ctx=eff_n_ctx,
        max_tokens=output_tokens,
        is_group=is_group,
        static_fewshot_msgs=static_fewshot_msgs,
    )

    return openai_messages, rag_hits, topic_seed
