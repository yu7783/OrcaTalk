"""Inter-character social graph, consultation relay, and conversation/data sharing."""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any, Optional

from backend.rag import _cosine_counter, _normalize, extract_ngrams

if TYPE_CHECKING:
    from backend.database import Database


CLOSE_RELATIONS: dict[str, list[str]] = {}

SPEAKER_SPECIFIC_ALIASES: dict[str, dict[str, str]] = {}

CROSS_CHAR_CONSULT_SEEDS: dict[str, list[dict[str, str]]] = {}


def register_world_social_data(social: dict[str, Any]) -> None:
    """Merge world-defined social relations, aliases, and consult seeds into runtime registries."""
    if not isinstance(social, dict):
        return
    for name, peers in (social.get("close_relations") or {}).items():
        if not isinstance(peers, list):
            continue
        cur = CLOSE_RELATIONS.setdefault(str(name), [])
        for p in peers:
            ps = str(p)
            if ps and ps not in cur:
                cur.append(ps)
    for speaker, aliases in (social.get("speaker_aliases") or {}).items():
        if isinstance(aliases, dict):
            cur_map = SPEAKER_SPECIFIC_ALIASES.setdefault(str(speaker), {})
            for k, v in aliases.items():
                cur_map[str(k)] = str(v)
    for speaker, seeds in (social.get("consult_seeds") or {}).items():
        if isinstance(seeds, list):
            cur_seeds = CROSS_CHAR_CONSULT_SEEDS.setdefault(str(speaker), [])
            for s in seeds:
                if isinstance(s, dict) and s.get("target_name") and s.get("topic"):
                    entry = {
                        "target_name": str(s["target_name"]),
                        "topic": str(s["topic"]),
                    }
                    if entry not in cur_seeds:
                        cur_seeds.append(entry)


def clear_world_social_data() -> None:
    """Reset dynamic social registries (useful in isolated unit tests)."""
    CLOSE_RELATIONS.clear()
    SPEAKER_SPECIFIC_ALIASES.clear()
    CROSS_CHAR_CONSULT_SEEDS.clear()

_KATA_GIVEN_RE = re.compile(r"([ァ-ヴー]{2,})$")
_REQUEST_CUE_RE = re.compile(
    r"(?:注意|叱|言って|伝えて|頼め|お願い|相談|止めて|止め|声.*かけ|フォロー|励まし|"
    r"釘を刺|確認して|様子を見|見守|休むよう|手伝って|渡して|諭して|叱って)"
)
_EXPLICIT_SHARE_RE = re.compile(
    r"(?:伝えて|共有|話しといて|話しておいて|教えてあげて|見せてあげて|渡して)"
)

_ADMONISH_REQ_RE = re.compile(
    r"(?:注意|叱|サボ|締め切り|ゲーム|止め|釘を刺|無茶|やりすぎ|無理な)"
)
_ADMONISH_ACTION_RE = re.compile(
    r"(?:注意|ダメ|だめ|やめ|ちゃんと|締め切り|サボ|作業|怒られ|やりすぎ|控え|ほどほど|反省|申請)"
)
_CARE_REQ_RE = re.compile(r"(?:休|心配|無理|励|元気|食事|栄養|夜更かし|落ち込|過労)")
_CARE_ACTION_RE = re.compile(
    r"(?:休|無理|大丈夫|心配|元気|食べ|寝|頑張|応援|無理し|体|体調)"
)
_GENERIC_GREETING_RE = re.compile(
    r"^(?:おはよう(?:ございます)?|こんにちは|こんばんは|お疲れ様(?:です)?|お疲れ|やあ|ハロー|ただいま)[!！。.\s]*$"
)


def _char_match_tokens(char_obj: dict[str, Any], speaker_name: str = "") -> list[str]:
    """Return normalized tokens that identify ``char_obj`` in Japanese text."""
    full_name = (char_obj.get("name") or "").strip()
    if not full_name:
        return []
    tokens: list[str] = [full_name]

    if " " in full_name or "　" in full_name:
        parts = [p for p in re.split(r"[\s　]+", full_name) if len(p) >= 2]
        tokens.extend(parts)
    else:
        m = _KATA_GIVEN_RE.search(full_name)
        if m and len(m.group(1)) >= 2:
            tokens.append(m.group(1))

    if speaker_name:
        for alias, target_full in SPEAKER_SPECIFIC_ALIASES.get(speaker_name, {}).items():
            if target_full == full_name:
                tokens.append(alias)

    dedup: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        n = _normalize(t)
        if len(n) >= 2 and n not in seen:
            seen.add(n)
            dedup.append(n)
    return dedup


def pick_cross_char_consult_seed(
    character: dict[str, Any],
    all_solo_chars: list[dict[str, Any]],
    *,
    recent_topics: Optional[set[str]] = None,
    open_angle_prob: float = 0.55,
) -> Optional[dict[str, Any]]:
    """Pick an inter-character consultation seed for ``character`` with anti-repetition and open angles."""
    char_id = int(character["id"])
    char_name = character.get("name", "")
    by_name = {c["name"]: c for c in all_solo_chars if not c.get("is_group")}
    used = {str(t).strip() for t in (recent_topics or set()) if str(t).strip()}

    fixed_candidates: list[dict[str, Any]] = []
    for seed in CROSS_CHAR_CONSULT_SEEDS.get(char_name, []):
        tgt = by_name.get(seed["target_name"])
        if tgt and int(tgt["id"]) != char_id:
            fixed_candidates.append(
                {
                    "target": tgt,
                    "target_id": int(tgt["id"]),
                    "target_name": tgt["name"],
                    "topic": seed["topic"],
                }
            )

    fresh_fixed = [
        c for c in fixed_candidates
        if c["topic"] not in used and not any(c["topic"][:18] in u or u in c["topic"] for u in used)
    ]

    open_candidates: list[dict[str, Any]] = []
    for rel_name in CLOSE_RELATIONS.get(char_name, []):
        tgt = by_name.get(rel_name)
        if tgt and int(tgt["id"]) != char_id:
            open_topic = (
                f"身近な仲間「{tgt['name']}」の最近のちょっとした様子や出来事について、"
                "定型ネタにせずあなた自身の視点で新しい雑談・相談・お願いを自由に考えて相手に話しかける"
            )
            open_candidates.append(
                {
                    "target": tgt,
                    "target_id": int(tgt["id"]),
                    "target_name": tgt["name"],
                    "topic": open_topic,
                }
            )

    if open_candidates and (not fresh_fixed or random.random() < open_angle_prob):
        return random.choice(open_candidates)
    if fresh_fixed:
        return random.choice(fresh_fixed)
    if open_candidates:
        return random.choice(open_candidates)
    if fixed_candidates:
        return random.choice(fixed_candidates)
    return None


def find_mentioned_characters(
    text: str, speaker_char: dict[str, Any], all_solo_chars: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return non-group characters (excluding speaker) mentioned in ``text``."""
    t_norm = _normalize(text or "")
    if not t_norm:
        return []
    speaker_id = int(speaker_char["id"])
    speaker_name = speaker_char.get("name", "")
    found: list[dict[str, Any]] = []
    for c in all_solo_chars:
        if c.get("is_group") or int(c["id"]) == speaker_id:
            continue
        for tok in _char_match_tokens(c, speaker_name=speaker_name):
            if tok in t_norm:
                found.append(c)
                break
    return found


def are_characters_connected(
    char_a: dict[str, Any], char_b: dict[str, Any], db: Database
) -> bool:
    """Return True if characters know each other closely or share a group room."""
    name_a = char_a.get("name", "")
    name_b = char_b.get("name", "")
    if name_b in CLOSE_RELATIONS.get(name_a, []) or name_a in CLOSE_RELATIONS.get(name_b, []):
        return True
    groups_a = {int(g["id"]) for g in db.get_groups_for_character(int(char_a["id"]))}
    groups_b = {int(g["id"]) for g in db.get_groups_for_character(int(char_b["id"]))}
    return bool(groups_a & groups_b)


def _compact_snippet(text: str, max_len: int = 120) -> str:
    flat = " ".join((text or "").splitlines()).strip()
    if len(flat) <= max_len:
        return flat
    return flat[: max_len - 3].rstrip() + "..."


def detect_consultation_request(
    assistant_text: str,
    speaker_char: dict[str, Any],
    all_solo_chars: list[dict[str, Any]],
    *,
    forced_target: Optional[dict[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """Detect whether ``assistant_text`` contains a consultation/request about another character."""
    clean_text = (assistant_text or "").strip()
    if not clean_text:
        return None

    mentioned = find_mentioned_characters(clean_text, speaker_char, all_solo_chars)
    target = forced_target or (mentioned[0] if mentioned else None)
    if target is None or int(target["id"]) == int(speaker_char["id"]):
        return None

    if forced_target is None and not _REQUEST_CUE_RE.search(clean_text):
        return None

    snippet = _compact_snippet(clean_text, max_len=115)
    summary = f"{speaker_char['name']}から{target['name']}についての相談・依頼「{snippet}」"
    return {
        "target": target,
        "summary": summary,
        "topic_text": clean_text,
    }


def detect_conversation_share(
    user_text: str,
    assistant_text: str,
    speaker_char: dict[str, Any],
    all_solo_chars: list[dict[str, Any]],
    db: Database,
    *,
    exclude_target_ids: Optional[set[int]] = None,
) -> list[dict[str, Any]]:
    """Detect substantive mentions or explicit relays to share with connected characters."""
    clean_reply = (assistant_text or "").strip()
    if not clean_reply:
        return []
    excluded = exclude_target_ids or set()
    combined = f"{user_text or ''}\n{clean_reply}"
    mentioned = find_mentioned_characters(combined, speaker_char, all_solo_chars)
    explicit_relay = bool(_EXPLICIT_SHARE_RE.search(user_text or ""))

    shares: list[dict[str, Any]] = []
    for target in mentioned:
        tid = int(target["id"])
        if tid in excluded:
            continue
        connected = are_characters_connected(speaker_char, target, db)
        if not explicit_relay and (not connected or len(clean_reply) < 14):
            continue
        snippet = _compact_snippet(clean_reply, max_len=105)
        summary = f"{speaker_char['name']}との会話で{target['name']}の話題が出た「{snippet}」"
        shares.append(
            {
                "target": target,
                "summary": summary,
                "detail": {
                    "speaker_reply": _compact_snippet(clean_reply, 180),
                    "user_prompt": _compact_snippet(user_text or "", 100),
                },
            }
        )
        if len(shares) >= 2:
            break
    return shares


def match_open_request_action(
    req: dict[str, Any],
    user_text: str,
    target_reply_text: str,
    requester_char: Optional[dict[str, Any]],
) -> bool:
    """Return True if the user's message to the target likely fulfilled an open request."""
    clean_u = (user_text or "").strip()
    if not clean_u:
        return False

    detail = req.get("detail") or {}
    topic_text = (detail.get("topic_text") or req.get("summary") or "").strip()

    # 1. Explicit mention of requester name / alias in user message
    if requester_char is not None:
        u_norm = _normalize(clean_u)
        for tok in _char_match_tokens(requester_char):
            if tok in u_norm:
                return True

    # Guard against short generic greetings unless requester or topic matched above
    if _GENERIC_GREETING_RE.match(clean_u):
        return False

    # 2. Topic similarity via kana-invariant Japanese N-grams
    if topic_text:
        sim = _cosine_counter(extract_ngrams(clean_u), extract_ngrams(topic_text))
        if sim >= 0.14:
            return True

    # 3. Intent category alignment (admonition vs. care/rest)
    if _ADMONISH_REQ_RE.search(topic_text) and _ADMONISH_ACTION_RE.search(clean_u):
        return True
    if _CARE_REQ_RE.search(topic_text) and _CARE_ACTION_RE.search(clean_u):
        return True

    return False
