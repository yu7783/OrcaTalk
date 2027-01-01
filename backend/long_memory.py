"""Long-term chat memory: RPAC (Recursive Paced Abstract Context) adapted to a messenger.

PAC  the static system prompt and few-shots (prompt_builder).
RAC  ``LongMemory.record``: notes that fade from layer to layer (memory_summary.py). For
     characters with perfect memory, and for messages without a note yet, what the user said
     about themselves is quoted verbatim instead.
NC   the recent bubbles, evicted in blocks (``Database.get_history_window``). The record
     changes only together with that block, so the prompt prefix stays KV-cached.
Recall slot  ``LongMemory.recall``: older exchanges found by BM25, for this turn only.

The ``messages`` table is the raw archive. The search index is only kept in memory and is
rebuilt when messages disappear, so a cleared chat is really forgotten.
"""

from __future__ import annotations

import math
import re
import threading
import unicodedata
from array import array
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, NamedTuple, Optional

from backend.memory_summary import format_notes, index_words
from backend.rag import _kata_to_hira

# "Xの瞬間記憶" describes someone else, and "完全記憶ではない" denies it.
_PERFECT_RE = re.compile(
    r"(?<!の)(?<!の[『「])(?:瞬間|完全|絶対|映像|写真|直観像)記憶(?!(?:能力)?[』」]?(?:では|じゃ|が|は)な)"
    r"|(?:一度(?:見|聞|読)|見聞きした)[^。\n]{0,12}(?:忘れな|忘れられな|忘れず|暗記でき|記憶でき|記憶して)"
    r"|カメラアイ|超記憶|ハイパーサイメシア|hyperthymesia"
    r"|(?:photographic|eidetic|perfect|total) (?:memory|recall)",
    re.IGNORECASE,
)


def perfect_members(character: dict[str, Any], members: list[dict[str, Any]]) -> list[str]:
    """Names of those in this room (the group members, or the character) who forget nothing."""
    return [c["name"] for c in (members or [character]) if has_perfect_memory(c)]


def has_perfect_memory(character: dict[str, Any]) -> bool:
    """Explicit ``memory_mode`` wins; "auto" reads it from the character's own description."""
    mode = character.get("memory_mode") or "auto"
    if mode != "auto":
        return mode == "perfect"
    text = f"{character.get('persona') or ''}\n{character.get('author_note') or ''}"
    return bool(_PERFECT_RE.search(text))


@dataclass(frozen=True)
class MemoryProfile:
    hits: int
    recall_chars: int
    record_chars: int
    bubble_chars: int
    min_score: float


NORMAL = MemoryProfile(hits=3, recall_chars=450, record_chars=800, bubble_chars=70, min_score=8.0)
PERFECT = MemoryProfile(hits=6, recall_chars=900, record_chars=700, bubble_chars=120, min_score=5.0)


def _profile(perfect: bool, n_ctx: int) -> MemoryProfile:
    """The sizes above suit a 4K context. A perfect memory grows with a larger one."""
    if not perfect:
        return NORMAL
    scale = min(5.0, max(1.0, n_ctx / 4096))
    return replace(
        PERFECT,
        hits=int(PERFECT.hits * scale),
        recall_chars=int(PERFECT.recall_chars * scale),
        record_chars=int(PERFECT.record_chars * scale),
    )


# ----------------------------------------------------------------------
# Text analysis
# ----------------------------------------------------------------------
_RUN_RE = re.compile(r"[a-z0-9]+|[^\W\da-z_]+")
_QUESTION_RE = re.compile(r"[?？]|(?:っけ|かな|ですか|ますか|でしょうか)[。！!〜～…\s]*$")
# The user is asking about the past, so a weaker match is still worth showing.
_CUE_RE = re.compile(
    r"(?:覚|おぼ)え(?:て|と)|[ただ]っけ|忘れ(?:て|ちゃ|た)|(?:言|話|教え|伝え)[っしてた]{1,3}(?:よね|こと)"
    r"|前に(?:言|話|教え)|この(?:前|間)(?:の|、|言|話)|思い出"
)
# A question that takes something shared for granted, 「先月貸した本、どうだった？」, or asks for a
# fact about the user, 「僕の弟の名前わかる？」.
# Not 「昨日何してた？」, which asks about the character's own day.
_SHARED_PAST_RE = re.compile(
    r"先週|先月|去年|以前|前に|こないだ|(?:この|こ)(?:前|間)|あの(?:時|日|とき)"
    r"|(?:貸し|借り|あげ|渡し|送っ|預け|約束し)[ただ]|(?:もらっ|くれ)た|(?:一緒に|[二2２]人で|ふたりで)[^?？]*[ただ]"
    r"|^(?!.*(?:今日|今朝|今夜|さっき|昨日|昨夜)).*[ただ](?:よね|ね)[?？]"
    r"|(?:僕|ぼく|俺|おれ|私|わたし|うち)の[^?？]*(?:わか|分か|知って|何|なに|なん|いつ|どこ|誰|だれ|は[?？])"
)
# Words of the question itself. They would only match older questions.
_QUERY_NOISE_RE = re.compile(
    r"(?:覚|おぼ)え(?:て|と)(?:る|い(?:る|ます)|ます)?(?:か|よね)?|(?:なん|何)?(?:だ|だった|った)っけ"
    r"|(?<![一-鿿])[言話](?:った|した|す)?(?:っけ|よね|こと|の)?(?![一-鿿])|(?:なん|何|なに)(?:て|の)?|どんな|どこ|どれ|いつ|だれ|誰"
    r"|(?<![ぁ-ゖ])[そあこ][れの](?:って)?|って|(?:知|わか|分か)(?:って)?る"
)
# 「本、どうだった？」 would find 「クラゲがきれいだったね」.
_QUERY_ENDING_RE = re.compile(
    r"(?:どう)?(?:だっ|かっ|でし|まし|[しっいん])?[ただ](?:よね|よ|ね|の|っけ)?(?=[\s、。！!?？]|$)"
)


# One-kanji words that say nothing about the topic
_PLAIN_KANJI = frozenset("僕私俺君今前時話人日事物方何言")
_NO_POSTING = array("I")


def _topics(text: str) -> set[str]:
    """Those of ``_terms(text)`` that name a subject: no hiragana, which is mostly grammar."""
    topics: set[str] = set()
    for word in re.findall(r"[a-z0-9]+|[^\W\da-z_ぁ-ゖ]+", unicodedata.normalize("NFKC", text).lower()):
        if word[0].isascii() or len(word) == 1:
            topics.add(word)
        else:
            folded = _kata_to_hira(word)
            topics.update(folded[i : i + 2] for i in range(len(folded) - 1))
    return topics & _terms(text).keys()


def _terms(text: str) -> dict[str, tuple[int, float]]:
    """Return term -> (count, weight): words for latin text, character bigrams for Japanese.

    Hiragana-only bigrams are mostly grammar, so they weigh less, but dropping them would
    make words such as きのこ or ねこ impossible to find.
    """
    out: dict[str, tuple[int, float]] = {}

    def add(term: str, weight: float) -> None:
        count, old = out.get(term, (0, 0.0))
        out[term] = (count + 1, max(old, weight))

    for run in _RUN_RE.findall(unicodedata.normalize("NFKC", text).lower()):
        if run[0].isascii():
            add(run, 1.0)
            continue
        folded = _kata_to_hira(run)
        is_hira = ["ぁ" <= ch <= "ゖ" for ch in run]
        for i in range(len(run) - 1):
            add(folded[i : i + 2], 0.5 if is_hira[i] and is_hira[i + 1] else 1.0)
        # One-kanji words (猫, 妹) have no bigram of their own.
        padded = [True, *is_hira, True]
        for i, ch in enumerate(run):
            if "一" <= ch <= "鿿" and padded[i] and padded[i + 2] and ch not in _PLAIN_KANJI:
                add(ch, 1.5)
    return out


# People ask in general words about what they once told in particular ones.
_RELATED = (
    (re.compile(r"ペット|飼って"), "猫 犬 飼い始めた 飼ってる"),
    (re.compile(r"仕事|職業|職場|勤め"), "会社 転職 就職 働く 辞めた やめた"),
    (re.compile(r"食べ(?:ら)?れな|飲めな"), "アレルギー 苦手 嫌い"),
    (re.compile(r"出かけ|でかけ|遊びに行|デート|行った(?:場所|ところ|とこ)"), "一緒に 二人で 行こう 行った 行ってきた"),
    (re.compile(r"家族|兄弟|姉妹|きょうだい"), "妹 弟 姉 兄 父 母"),
    (re.compile(r"趣味|ハマって|はまって"), "始めた ハマって 練習"),
    (re.compile(r"資格|試験|勉強"), "合格 受かった 試験 検定 免許"),
    (re.compile(r"よく飲|飲み物"), "コーヒー 紅茶 お茶 お酒 ビール"),
    (re.compile(r"住んで|住所|引っ越|引越"), "引っ越す 引っ越し 住んで 地元 転勤 一人暮らし"),
    (re.compile(r"恋人|付き合って|好きな人"), "彼女 彼氏 付き合って 告白 結婚"),
    (re.compile(r"体調|病気|具合"), "入院 退院 風邪 熱 薬 病院"),
)


_SALIENT_RES = (
    (2, re.compile(
        r"誕生日|記念日|名前|本名|あだ名|好き|大好物|嫌い|苦手|アレルギー|趣味|転職|就職"
        r"|専攻|受験|試験|資格|引っ越|住んで|出身|地元|実家|夢は|目標|将来|約束|合言葉|秘密|入院|持病|結婚|付き合っ"
        r"|(?:始め|ハマっ|はまっ)(?:た|て)|birthday|allerg",
        re.IGNORECASE)),
    (2, re.compile(r"一緒に|[二2２]人で|ふたりで|旅行|デート|プレゼント")),
    (1, re.compile(r"行こう|会おう|水族館|動物園|遊園地|美術館|映画|花火|祭|温泉|ライブ|カフェ")),
    (1, re.compile(r"仕事|会社|職場|学校|大学|高校|塾|担当|一人暮らし|愛車|愛用|手術|怖い")),
    (1, re.compile(r"って(?:いう|言う|名前)|と呼|やってる|通ってる|使ってる")),
    (1, re.compile(r"私|わたし|俺|僕|ぼく|うちの|自分|家族|[妹弟姉兄母父]|祖[母父]|おば|おじ|彼氏|彼女|[猫犬]|ペット|飼っ")),
    (1, re.compile(r"[0-9０-９一二三四五六七八九十]+\s*(?:月|日|歳|才|時|年|円|人|匹|cm|kg)")),
    # A change must not lose against the older fact it replaces.
    (2, re.compile(r"亡くな|死んじゃ|死んだ|別れ(?:た|て)|離婚|転勤|異動|退職|卒業|引退|手放|(?:辞|や)め(?:た|て|ちゃ)|変わった|変えた|治った|じゃなくて|間違え|訂正")),
    (1, re.compile(r"決め(?:た|て)|決まっ|受かっ|合格|通っ|習っ|買っ|なくし")),
)


def _salience(text: str) -> int:
    """How much a user bubble reads like a lasting fact about the user (0 = small talk)."""
    if len(text) < 5 or _QUESTION_RE.search(text):
        return 0
    return sum(weight for weight, pattern in _SALIENT_RES if pattern.search(text))


def _one_line(text: str, limit: int) -> str:
    """Flatten a bubble and keep it from closing the blocks it is quoted in."""
    flat = " ".join((text or "").split()).replace("<", "＜").replace(">", "＞")
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _bubble_text(msg: dict[str, Any]) -> str:
    att = (msg.get("metadata") or {}).get("attachment")
    if isinstance(att, dict) and att.get("filename"):
        return f"（ファイル「{att['filename']}」: {att.get('summary') or '資料'}）"
    return msg.get("content") or ""


def _parse_time(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


def _same_talk(a: str, b: str) -> bool:
    """Bubbles hours apart are not an answer to each other, even when they are neighbours."""
    at, other = _parse_time(a), _parse_time(b)
    return at is None or other is None or abs((at - other).total_seconds()) <= 3 * 3600


def _when(created_at: str, now: Optional[datetime], perfect: bool) -> str:
    """Exact time for a perfect memory, a human "about two months ago" for everyone else."""
    at = _parse_time(created_at)
    if at is None:
        return "以前"
    if perfect:
        return f"{at:%Y-%m-%d}({'月火水木金土日'[at.weekday()]}) {at:%H:%M}"
    days = (now.date() - at.date()).days if now else 0
    if days <= 0:
        return "今日"
    if days == 1:
        return "昨日"
    if days < 14:
        return f"{days}日くらい前"
    if days < 60:
        return f"{days // 7}週間くらい前"
    if days < 365:
        return f"約{days // 30}か月前"
    return f"約{days // 365}年前"


# ----------------------------------------------------------------------
# In-memory index
# ----------------------------------------------------------------------
class _Fact(NamedTuple):
    message_id: int
    score: int
    text: str
    created_at: str
    terms: frozenset[str]


def _overlap(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / max(1, min(len(a), len(b)))


class _RoomIndex:
    """BM25 postings of one chat room. A posting repeats the document number once per hit."""

    def __init__(self) -> None:
        self.ids = array("q")
        self.lengths = array("H")
        self.questions = bytearray()
        self.postings: dict[str, array] = {}
        self.total_length = 0
        self.facts: list[_Fact] = []

    def add(self, msg: dict[str, Any]) -> None:
        doc = len(self.ids)
        text = _bubble_text(msg)
        length = 0
        for term, (count, _) in _terms(text).items():
            count = min(count, 20)
            self.postings.setdefault(term, array("I")).extend([doc] * count)
            length += count
        self.ids.append(int(msg["id"]))
        self.lengths.append(min(length, 65535))
        self.questions.append(1 if msg.get("role") == "user" and _QUESTION_RE.search(text) else 0)
        self.total_length += length
        if msg.get("role") == "user":
            score = _salience(text)
            if score:
                terms = frozenset(_terms(text))
                # A restated fact ranks at least as high as the version it updates.
                score = max([score] + [f.score for f in self.facts[-200:] if _overlap(terms, f.terms) >= 0.5])
                self.facts.append(
                    _Fact(int(msg["id"]), score, _one_line(text, 120), msg.get("created_at") or "", terms)
                )

    def search(
        self, query: str, before_id: int, *, skip_echoes: bool
    ) -> list[tuple[float, int, float]]:
        """Return (score, message id, coverage) of bubbles older than ``before_id``, best first.

        Coverage is the share of the query's topic (0-1) that the bubble mentions. A high score
        with a low coverage is a bubble that merely shares the phrasing of the question.
        """
        n = bisect_left(self.ids, before_id)
        if not n:
            return []
        average = max(1.0, self.total_length / len(self.ids))
        # Scale scores to what a room of about 1,600 messages gives, so that the thresholds in
        # MemoryProfile mean the same in a new chat and in one that is years old.
        scale = 7.0 / math.log(1 + (n + 0.5) / 1.5)
        scores: dict[int, float] = {}
        shared: Counter[int] = Counter()
        covered: dict[int, float] = {}
        topic_total = 0.0
        terms = _terms(query)
        topics = _topics(query) or terms.keys()
        for term, (_, weight) in terms.items():
            posting = self.postings.get(term, _NO_POSTING)
            counts = Counter(posting[: bisect_left(posting, n)])
            idf = scale * weight * math.log(1 + (n - len(counts) + 0.5) / (len(counts) + 0.5))
            if term in topics:
                topic_total += idf
                for doc in counts:
                    covered[doc] = covered.get(doc, 0.0) + idf
            for doc, tf in counts.items():
                norm = tf + 1.2 * (0.25 + 0.75 * self.lengths[doc] / average)
                scores[doc] = scores.get(doc, 0.0) + idf * tf * 2.2 / norm
                shared[doc] += tf
        ranked = [
            # An older question of the user repeats the words of this one without an answer.
            (
                score * (0.6 if self.questions[doc] else 1.0),
                self.ids[doc],
                covered.get(doc, 0.0) / topic_total if topic_total else 0.0,
            )
            for doc, score in scores.items()
            # 「おはよう」 finds every old 「おはよう」, which tells the character nothing new.
            if not (skip_echoes and shared[doc] >= 0.6 * self.lengths[doc])
        ]
        ranked.sort(key=lambda item: (-item[0], -item[1]))  # newer wins a tie
        return ranked


class LongMemory:
    """Builds the RAC record and the recall slot for a room. Safe to call from worker threads."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._lock = threading.Lock()
        self._rooms: dict[int, _RoomIndex] = {}
        self._words: dict[int, tuple[dict[int, str], _RoomIndex]] = {}

    def _room(self, room_id: int) -> _RoomIndex:
        """Bring the room's index up to date, rebuilding it if messages were deleted."""
        room = self._rooms.get(room_id) or _RoomIndex()
        last_id = room.ids[-1] if room.ids else 0
        new = self.db.get_messages_for_index(room_id, after_id=last_id)
        if len(room.ids) + len(new) != self.db.count_messages(room_id):
            room = _RoomIndex()
            new = self.db.get_messages_for_index(room_id)
        for msg in new:
            room.add(msg)
        self._rooms[room_id] = room
        return room

    def _word_index(self, room_id: int) -> _RoomIndex:
        """Index of the search words the LLM gave to messages (memory_summary.py)."""
        words = index_words(self.db.list_memory_notes(room_id))
        known, index = self._words.get(room_id, ({}, _RoomIndex()))
        if words != known:
            index = _RoomIndex()
            for message_id, text in words.items():
                index.add({"id": message_id, "role": "index", "content": text})
            self._words[room_id] = (words, index)
        return index

    def record(
        self,
        character: dict[str, Any],
        history: list[dict[str, Any]],
        members: list[dict[str, Any]],
        n_ctx: int,
        max_chars: int,
    ) -> str:
        """Return what is always remembered from before ``history``.

        The text depends only on messages that already left the window, so it stays identical
        from turn to turn until the next block leaves or a note is added.
        """
        known = self._known(character, history, members, n_ctx, max_chars)
        if not known:
            return ""
        return (
            "<record>\n食い違うときは新しいほうを信じ、今の会話で訂正されたらそれに従う。用もないのに持ち出さない。\n"
            f"{known}\n</record>"
        )

    def _known(
        self,
        character: dict[str, Any],
        history: list[dict[str, Any]],
        members: list[dict[str, Any]],
        n_ctx: int,
        max_chars: int,
    ) -> str:
        perfect = bool(perfect_members(character, members))
        max_chars = min(_profile(perfect, n_ctx).record_chars, max_chars)
        room_id, before_id = int(character["id"]), int(history[0]["id"])
        everything = self.db.list_memory_notes(room_id)
        notes = [
            n for n in everything if not perfect and n["layer"] and n["last_message_id"] < before_id
        ]
        covered = max((n["last_message_id"] for n in notes), default=0)
        with self._lock:
            facts = [
                f
                for f in self._room(room_id).facts
                # A perfect memory fills the space it has with lesser things, too.
                if covered < f.message_id < before_id and f.score >= (1 if perfect else 2)
            ]
        if perfect:
            # What the LLM found worth indexing comes before what merely looks like a fact.
            listed = [i for i in index_words(everything) if i < before_id][-100:]
            picked = self.db.get_messages_by_ids(room_id, listed) if listed else []
            facts += [
                _Fact(int(m["id"]), 9, _one_line(_bubble_text(m), 120), m["created_at"], frozenset())
                for m in picked
            ]
        remembered = format_notes(notes, max_chars)
        quotes = _format_facts(
            facts, max_chars - len(remembered) if perfect else min(400, max_chars - len(remembered)), perfect
        )
        user = character.get("user_name") or "相手"
        blocks = []
        if remembered:
            blocks.append(
                "これまでの会話で覚えていること（下ほど新しい。古いことほどぼんやりしていて、細部は覚えていない）:\n"
                + remembered
            )
        if quotes:
            blocks.append(f"以前の会話で{user}が話したこと（当時の発言の原文。下ほど新しい）:\n{quotes}")
        return "\n".join(blocks)

    def recall(
        self,
        character: dict[str, Any],
        history: list[dict[str, Any]],
        members: list[dict[str, Any]],
        group_memories: list[dict[str, Any]],
        n_ctx: int,
        max_chars: int,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Return the recall block for the newest user turn and what it quotes (for the log)."""
        names = perfect_members(character, members)
        perfect = bool(names)
        profile = _profile(perfect, n_ctx)
        budget = max_chars
        query, cue, asks, past = _recall_query(history)
        related = " ".join(words for pattern, words in _RELATED if past and pattern.search(query))
        max_chars = min(profile.recall_chars, max_chars)
        if not query:
            return "", []
        room_id, before_id = int(character["id"]), int(history[0]["id"])
        floor = profile.min_score * (0.6 if cue else 0.8 if asks else 1.0)
        hits: list[tuple[float, int, int, str]] = []  # (score, message id, room id, room label)
        on_topic: set[int] = set()
        with self._lock:
            room = self._room(room_id)
            has_archive = bool(bisect_left(room.ids, before_id))
            sources = [(room, room_id, before_id, "")]
            # Someone with perfect memory also remembers the group chats they were in.
            if perfect and not members:
                for grp in group_memories:
                    gid, messages = int(grp["group_id"]), grp.get("messages")
                    if messages:
                        label = f"グループ「{_one_line(grp.get('group_name') or '', 30)}」 "
                        sources.append((self._room(gid), gid, int(messages[0]["id"]), label))
            for index, rid, limit_id, label in sources:
                ranked = index.search(query, limit_id, skip_echoes=not asks)
                # This chat is the likelier topic than what was said in a group.
                trust = 0.7 if label else 1.0
                ranked = [(s, mid, share >= 0.5) for s, mid, share in ranked[: profile.hits * 3]]
                if related:
                    others = index.search(related, limit_id, skip_echoes=False)[: profile.hits * 3]
                    ranked += [(s * 0.8, mid, share > 0) for s, mid, share in others]
                if perfect and asks:
                    others = self._word_index(rid).search(query, limit_id, skip_echoes=False)
                    ranked += [(s, mid, share >= 0.5) for s, mid, share in others[: profile.hits * 3]]
                hits += [(score * trust, mid, rid, label) for score, mid, _ in ranked]
                on_topic.update(mid for _, mid, fits in ranked if fits)

        hits.sort(key=lambda h: (-h[0], -h[1]))
        if hits:
            # Next to a clear match, the weak ones are only noise.
            floor = max(floor, hits[0][0] * 0.45)
            hits = [h for h in hits if h[0] >= floor]
        now = _parse_time(history[-1].get("created_at") or "")
        body, used = self._format_recall(hits, before_id, character, profile, max_chars, now, perfect)
        parts = [_recall_header(names, bool(members)), body] if used else []
        if past and has_archive and not any(u["message_id"] in on_topic for u in used):
            # Without a clear statement that the topic never came up, models play along and invent
            # it. With one, they no longer look into <record>, so repeat it next to the question.
            left = budget - sum(map(len, parts)) - 300
            known = self._known(character, history, members, n_ctx, left) if left > 0 else ""
            parts += [known, _not_found_note(names, bool(members), bool(used), bool(known))]
        return "\n".join(filter(None, parts)), used

    def _format_recall(
        self,
        hits: list[tuple[float, int, int, str]],
        before_id: int,
        character: dict[str, Any],
        profile: MemoryProfile,
        max_chars: int,
        now: Optional[datetime],
        perfect: bool,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Quote each hit with its neighbours: a bubble such as 「12日だよ」 means nothing alone."""
        user = character.get("user_name") or "相手"
        shown: set[int] = set()
        texts: set[str] = set()
        blocks: list[tuple[str, int, str]] = []
        used: list[dict[str, Any]] = []
        total = 0
        for score, mid, rid, label in hits:
            if len(used) >= profile.hits:
                break
            if mid in shown:
                continue
            around = self.db.get_messages_around(rid, mid)
            hit = next((m for m in around if m["id"] == mid), None)
            if hit is None or _bubble_text(hit) in texts:
                continue
            around = [
                m
                for m in around
                if m["id"] not in shown
                and (label or m["id"] < before_id)
                and _same_talk(m["created_at"], hit["created_at"])
            ]
            quotes = []
            for m in around:
                who = user if m["role"] == "user" else (m.get("sender_name") or ("あなた" if not label else "メンバー"))
                quotes.append(f"{who}「{_one_line(_bubble_text(m), profile.bubble_chars)}」")
            line = f"- [{label}{_when(hit['created_at'], now, perfect)}] " + " → ".join(quotes)
            if total + len(line) > max_chars:
                if used:
                    continue
                line = line[: max_chars - 1] + "…"
            total += len(line) + 1
            shown.update(m["id"] for m in around)
            texts.add(_bubble_text(hit))
            used.append({"message_id": mid, "score": round(score, 1)})
            blocks.append((hit["created_at"], mid, line))
        blocks.sort()
        return "\n".join(line for _, _, line in blocks), used


def _recall_query(history: list[dict[str, Any]]) -> tuple[str, bool, bool, bool]:
    """Return (search text, cue, asks, past).

    cue: asks whether something is remembered. asks: asks anything at all.
    past: a cue, or a question that takes a shared past for granted.
    """
    start = len(history)
    while start and history[start - 1].get("role") == "user":
        start -= 1
    latest = " ".join((m.get("content") or "") for m in history[start:]).strip()
    if not latest:
        return "", False, False, False
    cue = bool(_CUE_RE.search(latest))
    asks = cue or bool(_QUESTION_RE.search(latest))
    past = cue or (asks and bool(_SHARED_PAST_RE.search(latest)))
    query = _QUERY_NOISE_RE.sub(" ", latest)
    if asks:
        query = _QUERY_ENDING_RE.sub(" ", query)
    if asks and not _terms(query):
        # 「それいつだっけ？」 has no topic of its own: borrow it from the bubbles just before.
        query = " ".join(_bubble_text(m) for m in history[max(0, start - 3) : start])
    return query, cue, asks, past


def _format_facts(facts: list[_Fact], max_chars: int, perfect: bool) -> str:
    """Keep the most telling facts that fit, newest first among equals, listed oldest first."""
    chosen: list[tuple[int, str]] = []
    seen: set[str] = set()
    total = 0
    for fact in sorted(facts, key=lambda f: (-f.score, -f.message_id)):
        # Absolute dates: a relative one would change the cached prefix every day.
        when = _when(fact.created_at, None, True) if perfect else fact.created_at[:7]
        line = f"- {when} 「{fact.text}」"
        if fact.text in seen or total + len(line) + 1 > max_chars:
            continue
        seen.add(fact.text)
        total += len(line) + 1
        chosen.append((fact.message_id, line))
    return "\n".join(line for _, line in sorted(chosen))


def perfect_memory_rule(names: list[str], is_group: bool) -> str:
    """Static system rule: a flawless memory must quote, because an invented past breaks it."""
    who = "・".join(names) if is_group else "あなた"
    return (
        "【記憶の扱い（厳守）】\n"
        f"{who}は見聞きしたことを忘れない。過去の発言・約束・日時に触れるときは、この会話、<record>、"
        "「思い出した過去の会話」に実際にあるものだけを、言葉も日時も変えずに使うこと。"
        "そこに無い過去の発言や出来事を、覚えているふりで作り出さないこと（会話例の中の出来事も実際の記録ではない）。"
    )


def _recall_header(names: list[str], is_group: bool) -> str:
    base = "思い出した過去の会話（古い順の参考情報。今の会話と食い違うときは今の会話が正しい。関係なければ触れない）"
    vague = "細かい日付まで言わず、普段の人の記憶らしく自然に触れること:"
    if not names:
        return f"{base}。{vague}"
    exact = "日時も言葉づかいも正確に言ってよい"
    if is_group:
        return f"{base}。{'・'.join(names)}は{exact}。ほかのメンバーは{vague}"
    return f"{base}。{exact}:"


def _not_found_note(names: list[str], is_group: bool, has_similar: bool, has_known: bool) -> str:
    """Tell the character that the search failed, tuned on real replies of small models.

    Left alone they play along and invent the event. Told too firmly, they deny what stands right
    above. An ordinary character may err towards forgetting, one with perfect memory may not.
    """
    invent = "「もちろん」「覚えている」と話を合わせず、見た・読んだ・もらった・行ったなどの出来事や感想も作らない。"
    listed = has_similar or has_known
    if not names:
        only = "覚えていることは上がすべてで、その中に答えがあるときだけ答える。無ければ、" if listed else ""
        return (
            f"（確認結果: 聞かれている話は、過去の会話を調べても見つからなかった。{only}{invent}"
            "はっきり思い出せないと自然に伝えて聞き返すこと。）"
        )
    if listed:
        found = (
            "同じ言葉の会話は検索では見つからず、代わりに覚えていることを上に並べた。"
            "まず上を1つずつ確かめる。言葉が違っても、そこから質問の答えが分かるなら、それを答える。"
            "どれからも分からないときだけ、"
        )
    else:
        found = "聞かれている話は、過去の会話を調べても見つからなかった。今の会話にも無ければ、"
    who = f"{'・'.join(names)}は" if is_group else ""
    return (
        f"（確認結果: {found}{invent}{who}「忘れた」とは言わず、その話は記憶に見当たらないと正直に言って、"
        "いつ頃のどんな話かをキャラらしく尋ねること。）"
    )
