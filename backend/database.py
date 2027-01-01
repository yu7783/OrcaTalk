"""SQLite persistence layer for OrcaTalk."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.config import (
    DB_PATH,
    DEFAULT_SCHEDULE,
    DEFAULT_SETTINGS,
    PRESET_CHARACTERS,
    PRESET_GROUPS,
)


def utc_or_local_iso(dt: Optional[datetime] = None) -> str:
    """Return local ISO-8601 timestamp with seconds precision."""
    target = dt or datetime.now()
    return target.replace(microsecond=0).isoformat()


_SIGNED_SETTINGS = frozenset({"presence_penalty"})


def _coerce_setting(key: str, value: Any) -> tuple[bool, Any]:
    """Validate a settings value against its default's type. Returns (is_valid, value)."""
    if key not in DEFAULT_SETTINGS:
        return True, value
    default = DEFAULT_SETTINGS[key]
    if isinstance(default, bool):
        if isinstance(value, bool):
            return True, value
        if value in (0, 1):
            return True, bool(value)
        text = str(value).strip().lower()
        return text in ("true", "false"), text == "true"
    if isinstance(default, (int, float)):
        if isinstance(value, bool) or value is None:
            return False, None
        if not isinstance(value, (int, float)):
            try:
                value = float(str(value).strip())
            except ValueError:
                return False, None
            if isinstance(default, int) and value.is_integer():
                value = int(value)
        if not math.isfinite(value) or (value < 0 and key not in _SIGNED_SETTINGS):
            return False, None
        return True, value
    if isinstance(default, str):
        return (True, "") if value is None else (isinstance(value, str), value)
    # boost_character_id: an id or None
    return value is None or (isinstance(value, int) and not isinstance(value, bool)), value


def _memory_mode(value: Any) -> str:
    return value if value in ("normal", "perfect") else "auto"


def _history_sizes(settings: dict[str, Any]) -> tuple[int, int]:
    """Return (fewest messages kept, how many leave the prompt at once).

    The window moves between 15 and 24 messages for a ``history_limit`` of 20.
    """
    limit = max(4, int(settings.get("history_limit", 20)))
    block = max(2, limit // 2)
    return limit - block // 2, block


def history_window_max(settings: dict[str, Any]) -> int:
    """The most messages ``Database.get_history_window`` returns."""
    fewest, block = _history_sizes(settings)
    return fewest + block - 1


class Database:
    """Thread-safe SQLite storage manager."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection that commits on success, rolls back on error and is always closed."""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedules (
                    day_group TEXT PRIMARY KEY,
                    slots_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    subtitle TEXT DEFAULT '',
                    avatar_text TEXT DEFAULT '',
                    avatar_color TEXT DEFAULT '#2391A6',
                    avatar_image TEXT DEFAULT '',
                    user_name TEXT DEFAULT 'あなた',
                    persona TEXT NOT NULL,
                    speech_style TEXT DEFAULT '',
                    ng_rules TEXT DEFAULT '',
                    author_note TEXT DEFAULT '',
                    relationship_stage TEXT DEFAULT '',
                    current_mood TEXT DEFAULT '',
                    current_scenario TEXT DEFAULT '',
                    example_dialogues_json TEXT DEFAULT '[]',
                    topic_seeds_json TEXT DEFAULT '[]',
                    group_tag TEXT DEFAULT '友だち',
                    source_world TEXT DEFAULT '',
                    is_favorite INTEGER DEFAULT 0,
                    is_muted INTEGER DEFAULT 0,
                    proactive_enabled INTEGER DEFAULT 1,
                    is_group INTEGER DEFAULT 0,
                    member_ids_json TEXT DEFAULT '[]',
                    memory_mode TEXT DEFAULT 'auto',
                    is_active INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS lore_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT DEFAULT '背景設定',
                    keywords TEXT DEFAULT '',
                    content TEXT NOT NULL,
                    rag_type TEXT DEFAULT 'character_rag',
                    priority INTEGER DEFAULT 5,
                    always_include INTEGER DEFAULT 0,
                    enabled INTEGER DEFAULT 1,
                    embedding_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS memory_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL,
                    layer INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    first_message_id INTEGER NOT NULL,
                    last_message_id INTEGER NOT NULL,
                    first_at TEXT NOT NULL,
                    last_at TEXT NOT NULL,
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    character_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sender_character_id INTEGER,
                    is_read INTEGER DEFAULT 0,
                    user_seen INTEGER DEFAULT 1,
                    is_proactive INTEGER DEFAULT 0,
                    metadata_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    read_at TEXT,
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS runtime_state (
                    character_id INTEGER PRIMARY KEY,
                    proactive_unanswered_count INTEGER DEFAULT 0,
                    last_proactive_at TEXT,
                    last_interaction_at TEXT,
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS paired_devices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_name TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    revoked INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    character_id INTEGER NOT NULL,
                    message_id INTEGER,
                    filename TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    summary TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS social_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_character_id INTEGER NOT NULL,
                    target_character_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    summary TEXT NOT NULL,
                    detail_json TEXT DEFAULT '{}',
                    parent_event_id INTEGER,
                    notify_after TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(from_character_id) REFERENCES characters(id) ON DELETE CASCADE,
                    FOREIGN KEY(target_character_id) REFERENCES characters(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_messages_char_id
                    ON messages(character_id, id);
                CREATE INDEX IF NOT EXISTS idx_lore_char_id
                    ON lore_entries(character_id, enabled);
                CREATE INDEX IF NOT EXISTS idx_attachments_char
                    ON attachments(character_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_social_target_status
                    ON social_events(target_character_id, status, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_social_from_status
                    ON social_events(from_character_id, status, created_at DESC);
                """
            )
            self._migrate_columns(conn)
            self._seed_defaults(conn)

    @staticmethod
    def _migrate_columns(conn: sqlite3.Connection) -> None:
        char_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(characters)").fetchall()
        }
        char_alters = {
            "speech_style": "ALTER TABLE characters ADD COLUMN speech_style TEXT DEFAULT ''",
            "ng_rules": "ALTER TABLE characters ADD COLUMN ng_rules TEXT DEFAULT ''",
            "author_note": "ALTER TABLE characters ADD COLUMN author_note TEXT DEFAULT ''",
            "group_tag": "ALTER TABLE characters ADD COLUMN group_tag TEXT DEFAULT '友だち'",
            "source_world": "ALTER TABLE characters ADD COLUMN source_world TEXT DEFAULT ''",
            "is_favorite": "ALTER TABLE characters ADD COLUMN is_favorite INTEGER DEFAULT 0",
            "is_muted": "ALTER TABLE characters ADD COLUMN is_muted INTEGER DEFAULT 0",
            "proactive_enabled": "ALTER TABLE characters ADD COLUMN proactive_enabled INTEGER DEFAULT 1",
            "is_group": "ALTER TABLE characters ADD COLUMN is_group INTEGER DEFAULT 0",
            "member_ids_json": "ALTER TABLE characters ADD COLUMN member_ids_json TEXT DEFAULT '[]'",
            "memory_mode": "ALTER TABLE characters ADD COLUMN memory_mode TEXT DEFAULT 'auto'",
        }
        for col, sql in char_alters.items():
            if col not in char_cols:
                conn.execute(sql)

        lore_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(lore_entries)").fetchall()
        }
        if "rag_type" not in lore_cols:
            conn.execute(
                "ALTER TABLE lore_entries ADD COLUMN rag_type TEXT DEFAULT 'character_rag'"
            )

        msg_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()
        }
        if "user_seen" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN user_seen INTEGER DEFAULT 1")
        if "sender_character_id" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN sender_character_id INTEGER")

    def _insert_character_with_lore(
        self,
        conn: sqlite3.Connection,
        char_data: dict[str, Any],
        lore_list: list[dict[str, Any]],
        *,
        is_active: bool = False,
    ) -> int:
        now = utc_or_local_iso()
        name = char_data.get("name", "新しいキャラ").strip() or "新しいキャラ"
        cur = conn.execute(
            """
            INSERT INTO characters (
                name, subtitle, avatar_text, avatar_color, avatar_image,
                user_name, persona, speech_style, ng_rules, author_note,
                relationship_stage, current_mood,
                current_scenario, example_dialogues_json, topic_seeds_json,
                group_tag, source_world, is_favorite, is_muted, proactive_enabled,
                is_group, member_ids_json, memory_mode,
                is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                char_data.get("subtitle", ""),
                char_data.get("avatar_text", name[:1]),
                char_data.get("avatar_color", "#2391A6"),
                char_data.get("avatar_image", ""),
                char_data.get("user_name", "あなた"),
                char_data.get("persona", "親しみやすい口調で話すキャラクター。"),
                char_data.get("speech_style", ""),
                char_data.get("ng_rules", ""),
                char_data.get("author_note", ""),
                char_data.get("relationship_stage", "親しい友人"),
                char_data.get("current_mood", "普通"),
                char_data.get("current_scenario", "日常のチャット"),
                json.dumps(char_data.get("example_dialogues", []), ensure_ascii=False),
                json.dumps(char_data.get("topic_seeds", []), ensure_ascii=False),
                char_data.get("group_tag", "友だち"),
                char_data.get("source_world", ""),
                1 if char_data.get("is_favorite", False) else 0,
                1 if char_data.get("is_muted", False) else 0,
                1 if char_data.get("proactive_enabled", True) else 0,
                1 if char_data.get("is_group", False) else 0,
                json.dumps([int(x) for x in (char_data.get("member_ids") or [])]),
                _memory_mode(char_data.get("memory_mode")),
                1 if is_active else 0,
                now,
            ),
        )
        char_id = cur.lastrowid
        conn.execute(
            "INSERT OR IGNORE INTO runtime_state (character_id) VALUES (?)",
            (char_id,),
        )
        for entry in lore_list:
            conn.execute(
                """
                INSERT INTO lore_entries (
                    character_id, title, category, keywords, content,
                    rag_type, priority, always_include, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    char_id,
                    entry["title"],
                    entry.get("category", "背景設定"),
                    entry.get("keywords", ""),
                    entry["content"],
                    entry.get("rag_type", "character_rag"),
                    int(entry.get("priority", 5)),
                    1 if entry.get("always_include", False) else 0,
                    1 if entry.get("enabled", True) else 0,
                    now,
                    now,
                ),
            )
        return int(char_id)

    def _seed_defaults(self, conn: sqlite3.Connection) -> None:
        # Ensure all default settings keys exist
        existing_settings = {
            row["key"] for row in conn.execute("SELECT key FROM settings").fetchall()
        }
        for key, value in DEFAULT_SETTINGS.items():
            if key not in existing_settings:
                conn.execute(
                    "INSERT INTO settings (key, value_json) VALUES (?, ?)",
                    (key, json.dumps(value, ensure_ascii=False)),
                )

        # Seed schedules if missing
        existing_sched = {
            row["day_group"]
            for row in conn.execute("SELECT day_group FROM schedules").fetchall()
        }
        for day_group, slots in DEFAULT_SCHEDULE.items():
            if day_group not in existing_sched:
                conn.execute(
                    "INSERT INTO schedules (day_group, slots_json) VALUES (?, ?)",
                    (day_group, json.dumps(slots, ensure_ascii=False)),
                )

        # Seed preset characters + preset groups + lore if no characters exist
        char_count = conn.execute("SELECT COUNT(*) AS cnt FROM characters").fetchone()["cnt"]
        if char_count == 0:
            name_to_id: dict[str, int] = {}
            for idx, preset in enumerate(PRESET_CHARACTERS):
                cid = self._insert_character_with_lore(
                    conn,
                    preset["character"],
                    preset.get("lore", []),
                    is_active=(idx == 0),
                )
                name_to_id[preset["character"]["name"]] = cid
            for pg in PRESET_GROUPS:
                gdata = dict(pg["group"])
                m_ids = [name_to_id[n] for n in gdata.get("member_names", []) if n in name_to_id]
                if len(m_ids) >= 2:
                    gdata["member_ids"] = m_ids
                    self._insert_character_with_lore(
                        conn,
                        gdata,
                        pg.get("lore", []),
                        is_active=False,
                    )

    def sync_missing_presets(self) -> dict[str, int]:
        """Idempotently add any new preset characters or groups missing from an existing DB."""
        added_chars = 0
        added_groups = 0
        with self._lock, self._connect() as conn:
            existing_rows = conn.execute(
                "SELECT id, name, is_group FROM characters"
            ).fetchall()
            name_to_id: dict[str, int] = {
                r["name"]: int(r["id"]) for r in existing_rows
            }
            for preset in PRESET_CHARACTERS:
                cname = preset["character"]["name"]
                if cname in name_to_id:
                    continue
                cid = self._insert_character_with_lore(
                    conn,
                    preset["character"],
                    preset.get("lore", []),
                    is_active=False,
                )
                name_to_id[cname] = cid
                added_chars += 1

            for pg in PRESET_GROUPS:
                gdata = dict(pg["group"])
                gname = gdata["name"]
                m_ids = [
                    name_to_id[n]
                    for n in gdata.get("member_names", [])
                    if n in name_to_id
                ]
                if gname in name_to_id:
                    existing_grp = self.get_character(name_to_id[gname])
                    if existing_grp and existing_grp.get("is_group"):
                        cur_mids = list(existing_grp.get("member_ids") or [])
                        merged_mids = list(dict.fromkeys(m_ids + cur_mids))
                        if len(merged_mids) > len(cur_mids) or not existing_grp.get("avatar_image"):
                            conn.execute(
                                """
                                UPDATE characters SET
                                    member_ids_json = ?,
                                    avatar_image = CASE WHEN avatar_image = '' THEN ? ELSE avatar_image END
                                WHERE id = ?
                                """,
                                (json.dumps(merged_mids), gdata.get("avatar_image", ""), existing_grp["id"]),
                            )
                    continue
                if len(m_ids) >= 2:
                    gdata["member_ids"] = m_ids
                    gid = self._insert_character_with_lore(
                        conn,
                        gdata,
                        pg.get("lore", []),
                        is_active=False,
                    )
                    name_to_id[gname] = gid
                    added_groups += 1
        return {"added_characters": added_chars, "added_groups": added_groups}

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
            merged = dict(DEFAULT_SETTINGS)
            for row in rows:
                merged[row["key"]] = json.loads(row["value_json"])
            return merged

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        for key, raw in patch.items():
            is_valid, value = _coerce_setting(key, raw)
            if is_valid:
                clean[key] = value
        # The same interval is stored in two units; the loop reads seconds, some UIs edit minutes.
        min_key, sec_key = "proactive_check_interval_minutes", "proactive_check_interval_seconds"
        if min_key in clean and sec_key not in clean:
            clean[sec_key] = max(10, round(float(clean[min_key]) * 60))
        elif sec_key in clean and min_key not in clean:
            clean[min_key] = round(float(clean[sec_key]) / 60, 3)

        with self._lock, self._connect() as conn:
            for key, value in clean.items():
                conn.execute(
                    """
                    INSERT INTO settings (key, value_json) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                    """,
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        return self.get_settings()

    # ------------------------------------------------------------------
    # Schedules
    # ------------------------------------------------------------------
    def get_schedules(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT day_group, slots_json FROM schedules").fetchall()
            result = {k: list(v) for k, v in DEFAULT_SCHEDULE.items()}
            for row in rows:
                result[row["day_group"]] = json.loads(row["slots_json"])
            return result

    def update_schedules(self, schedules: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
        with self._lock, self._connect() as conn:
            for day_group, slots in schedules.items():
                if day_group not in ("weekday", "saturday", "sunday"):
                    continue
                conn.execute(
                    """
                    INSERT INTO schedules (day_group, slots_json) VALUES (?, ?)
                    ON CONFLICT(day_group) DO UPDATE SET slots_json = excluded.slots_json
                    """,
                    (day_group, json.dumps(slots, ensure_ascii=False)),
                )
        return self.get_schedules()

    def reset_schedules(self) -> dict[str, list[dict[str, Any]]]:
        return self.update_schedules(DEFAULT_SCHEDULE)

    # ------------------------------------------------------------------
    # Characters
    # ------------------------------------------------------------------
    @staticmethod
    def _build_char_summary_lookup(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
        rows = conn.execute(
            "SELECT id, name, avatar_text, avatar_color, avatar_image, is_group FROM characters"
        ).fetchall()
        lookup: dict[int, dict[str, Any]] = {}
        for r in rows:
            name = r["name"]
            lookup[int(r["id"])] = {
                "id": int(r["id"]),
                "name": name,
                "avatar_text": r["avatar_text"] or (name[:1] if name else "?"),
                "avatar_color": r["avatar_color"] or "#2391A6",
                "avatar_image": r["avatar_image"] or "",
                "is_group": bool(r["is_group"]) if "is_group" in r.keys() else False,
            }
        return lookup

    @staticmethod
    def _row_to_character(
        row: sqlite3.Row, member_lookup: Optional[dict[int, dict[str, Any]]] = None
    ) -> dict[str, Any]:
        keys = row.keys()
        member_ids = [
            int(x)
            for x in json.loads(
                (row["member_ids_json"] if "member_ids_json" in keys else "[]") or "[]"
            )
        ]
        members: list[dict[str, Any]] = []
        if member_lookup and member_ids:
            for mid in member_ids:
                info = member_lookup.get(mid)
                if info and not info.get("is_group"):
                    members.append(
                        {
                            "id": info["id"],
                            "name": info["name"],
                            "avatar_text": info["avatar_text"],
                            "avatar_color": info["avatar_color"],
                            "avatar_image": info["avatar_image"],
                        }
                    )
        return {
            "id": row["id"],
            "name": row["name"],
            "subtitle": row["subtitle"] or "",
            "avatar_text": row["avatar_text"] or (row["name"][:1] if row["name"] else "?"),
            "avatar_color": row["avatar_color"] or "#2391A6",
            "avatar_image": row["avatar_image"] or "",
            "user_name": row["user_name"] or "あなた",
            "persona": row["persona"],
            "speech_style": (row["speech_style"] if "speech_style" in keys else "") or "",
            "ng_rules": (row["ng_rules"] if "ng_rules" in keys else "") or "",
            "author_note": (row["author_note"] if "author_note" in keys else "") or "",
            "memory_mode": _memory_mode(row["memory_mode"] if "memory_mode" in keys else None),
            "relationship_stage": row["relationship_stage"] or "",
            "current_mood": row["current_mood"] or "",
            "current_scenario": row["current_scenario"] or "",
            "example_dialogues": json.loads(row["example_dialogues_json"] or "[]"),
            "topic_seeds": json.loads(row["topic_seeds_json"] or "[]"),
            "group_tag": (row["group_tag"] if "group_tag" in keys else None) or "友だち",
            "source_world": (row["source_world"] if "source_world" in keys else None) or "",
            "is_favorite": bool(row["is_favorite"]) if "is_favorite" in keys else False,
            "is_muted": bool(row["is_muted"]) if "is_muted" in keys else False,
            "proactive_enabled": bool(row["proactive_enabled"]) if "proactive_enabled" in keys else True,
            "is_group": bool(row["is_group"]) if "is_group" in keys else False,
            "member_ids": member_ids,
            "members": members,
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
        }

    def list_characters(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            lookup = self._build_char_summary_lookup(conn)
            rows = conn.execute("SELECT * FROM characters ORDER BY id ASC").fetchall()
            return [self._row_to_character(r, lookup) for r in rows]

    def list_character_summaries(
        self, typing_state: Optional[dict[int, bool]] = None
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            lookup = self._build_char_summary_lookup(conn)
            rows = conn.execute("SELECT * FROM characters ORDER BY id ASC").fetchall()
            summaries: list[dict[str, Any]] = []
            for r in rows:
                c = self._row_to_character(r, lookup)
                cid = c["id"]
                unread_row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM messages
                    WHERE character_id = ? AND role = 'assistant' AND user_seen = 0
                    """,
                    (cid,),
                ).fetchone()
                last_row = conn.execute(
                    """
                    SELECT id, role, content, created_at, sender_character_id FROM messages
                    WHERE character_id = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (cid,),
                ).fetchone()
                c["unread_count"] = int(unread_row["cnt"]) if unread_row else 0
                c["is_typing"] = bool((typing_state or {}).get(cid, False))
                if last_row:
                    sid = last_row["sender_character_id"]
                    s_info = lookup.get(int(sid)) if sid is not None else None
                    c["last_message"] = {
                        "id": last_row["id"],
                        "role": last_row["role"],
                        "content": last_row["content"],
                        "created_at": last_row["created_at"],
                        "sender_character_id": int(sid) if sid is not None else None,
                        "sender_name": s_info["name"] if s_info else "",
                    }
                else:
                    c["last_message"] = None
                summaries.append(c)

            summaries.sort(
                key=lambda item: (
                    1 if item.get("last_message") else 0,
                    (item.get("last_message") or {}).get("created_at", ""),
                    1 if item.get("is_favorite") else 0,
                    -item["id"],
                ),
                reverse=True,
            )
            return summaries

    def get_character(self, character_id: int) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE id = ?", (character_id,)
            ).fetchone()
            if not row:
                return None
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_character(row, lookup)

    def get_active_character(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM characters WHERE is_active = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT * FROM characters ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if row:
                    conn.execute(
                        "UPDATE characters SET is_active = 1 WHERE id = ?", (row["id"],)
                    )
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_character(row, lookup)

    def create_character(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            char_id = self._insert_character_with_lore(
                conn,
                data,
                data.get("lore", []),
                is_active=False,
            )
            if data.get("activate"):
                conn.execute("UPDATE characters SET is_active = 0")
                conn.execute("UPDATE characters SET is_active = 1 WHERE id = ?", (char_id,))
        return self.get_character(char_id)  # type: ignore[return-value]

    def add_preset_character(self, preset_index: int, activate: bool = False) -> Optional[dict[str, Any]]:
        if preset_index < 0 or preset_index >= len(PRESET_CHARACTERS):
            return None
        preset = PRESET_CHARACTERS[preset_index]
        with self._lock, self._connect() as conn:
            char_id = self._insert_character_with_lore(
                conn,
                preset["character"],
                preset.get("lore", []),
                is_active=False,
            )
            if activate:
                conn.execute("UPDATE characters SET is_active = 0")
                conn.execute("UPDATE characters SET is_active = 1 WHERE id = ?", (char_id,))
        return self.get_character(char_id)

    def update_character(self, character_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        existing = self.get_character(character_id)
        if not existing:
            return None
        fields = {
            "name": data.get("name", existing["name"]),
            "subtitle": data.get("subtitle", existing["subtitle"]),
            "avatar_text": data.get("avatar_text", existing["avatar_text"]),
            "avatar_color": data.get("avatar_color", existing["avatar_color"]),
            "avatar_image": data.get("avatar_image", existing["avatar_image"]),
            "user_name": data.get("user_name", existing["user_name"]),
            "persona": data.get("persona", existing["persona"]),
            "speech_style": data.get("speech_style", existing.get("speech_style", "")),
            "ng_rules": data.get("ng_rules", existing.get("ng_rules", "")),
            "author_note": data.get("author_note", existing.get("author_note", "")),
            "memory_mode": _memory_mode(data.get("memory_mode", existing["memory_mode"])),
            "relationship_stage": data.get("relationship_stage", existing["relationship_stage"]),
            "current_mood": data.get("current_mood", existing["current_mood"]),
            "current_scenario": data.get("current_scenario", existing["current_scenario"]),
            "group_tag": data.get("group_tag", existing.get("group_tag", "友だち")),
            "is_favorite": 1 if data.get("is_favorite", existing.get("is_favorite", False)) else 0,
            "is_muted": 1 if data.get("is_muted", existing.get("is_muted", False)) else 0,
            "proactive_enabled": 1 if data.get("proactive_enabled", existing.get("proactive_enabled", True)) else 0,
            "is_group": 1 if data.get("is_group", existing.get("is_group", False)) else 0,
            "member_ids_json": json.dumps(
                [int(x) for x in data.get("member_ids", existing.get("member_ids", []))]
            ),
            "example_dialogues_json": json.dumps(
                data.get("example_dialogues", existing["example_dialogues"]),
                ensure_ascii=False,
            ),
            "topic_seeds_json": json.dumps(
                data.get("topic_seeds", existing["topic_seeds"]),
                ensure_ascii=False,
            ),
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE characters SET
                    name = :name,
                    subtitle = :subtitle,
                    avatar_text = :avatar_text,
                    avatar_color = :avatar_color,
                    avatar_image = :avatar_image,
                    user_name = :user_name,
                    persona = :persona,
                    speech_style = :speech_style,
                    ng_rules = :ng_rules,
                    author_note = :author_note,
                    memory_mode = :memory_mode,
                    relationship_stage = :relationship_stage,
                    current_mood = :current_mood,
                    current_scenario = :current_scenario,
                    group_tag = :group_tag,
                    is_favorite = :is_favorite,
                    is_muted = :is_muted,
                    proactive_enabled = :proactive_enabled,
                    is_group = :is_group,
                    member_ids_json = :member_ids_json,
                    example_dialogues_json = :example_dialogues_json,
                    topic_seeds_json = :topic_seeds_json
                WHERE id = :id
                """,
                {**fields, "id": character_id},
            )
        return self.get_character(character_id)

    def get_group_members(self, group_id: int) -> list[dict[str, Any]]:
        group = self.get_character(group_id)
        if not group or not group.get("is_group"):
            return []
        members: list[dict[str, Any]] = []
        for mid in group.get("member_ids") or []:
            m = self.get_character(int(mid))
            if m and not m.get("is_group"):
                members.append(m)
        return members

    def create_group(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            raw_ids = [int(x) for x in (data.get("member_ids") or [])]
            valid_members: list[dict[str, Any]] = []
            for mid in dict.fromkeys(raw_ids):
                m = self.get_character(mid)
                if m and not m.get("is_group"):
                    valid_members.append(m)
            if len(valid_members) < 2:
                raise ValueError("グループには2人以上のキャラクターを選択してください。")
            name = (data.get("name") or "").strip() or "新しいグループ"
            member_names = [m["name"] for m in valid_members]
            subtitle = (data.get("subtitle") or "").strip() or f"👥 {'・'.join(member_names)}"
            scenario = (data.get("current_scenario") or "").strip() or "グループチャット"
            persona = (data.get("persona") or "").strip() or (
                f"{'・'.join(member_names)}が参加するグループチャット。"
                "相手との会話だけでなくメンバー同士でも盛んに掛け合いながら、それぞれの個性と口調を保って楽しく会話する。"
            )
            member_user_name = next(
                (m["user_name"] for m in valid_members if m["user_name"] != "あなた"), "あなた"
            )
            payload = {
                "name": name,
                "subtitle": subtitle,
                "avatar_text": (data.get("avatar_text") or name[:1] or "G")[:2],
                "avatar_color": data.get("avatar_color") or "#6366F1",
                "avatar_image": data.get("avatar_image", ""),
                "user_name": data.get("user_name") or member_user_name,
                "source_world": data.get("source_world", ""),
                "persona": persona,
                "speech_style": data.get("speech_style") or "",
                "ng_rules": data.get("ng_rules") or "",
                "author_note": data.get("author_note") or "",
                "relationship_stage": data.get("relationship_stage") or "みんなで賑やかに話す仲間たち",
                "current_mood": data.get("current_mood") or "みんなで会話を楽しんでいる",
                "current_scenario": scenario,
                "group_tag": "グループ",
                "is_favorite": bool(data.get("is_favorite", False)),
                "is_muted": bool(data.get("is_muted", False)),
                "proactive_enabled": bool(data.get("proactive_enabled", True)),
                "is_group": True,
                "member_ids": [m["id"] for m in valid_members],
                "example_dialogues": data.get("example_dialogues") or [],
                "topic_seeds": data.get("topic_seeds") or [
                    f"{member_names[0]}と{member_names[1]}がちょっとした話題で盛り上がりながら掛け合う",
                    f"{member_names[1]}が最近の出来事をグループ内で共有して他のメンバーに話を振る",
                ],
            }
            group_id = self._insert_character_with_lore(
                conn, payload, data.get("lore", []), is_active=False
            )
            if data.get("activate", True):
                conn.execute("UPDATE characters SET is_active = 0")
                conn.execute("UPDATE characters SET is_active = 1 WHERE id = ?", (group_id,))
        return self.get_character(group_id)  # type: ignore[return-value]

    def update_group_members(
        self, group_id: int, member_ids: list[int], patch: Optional[dict[str, Any]] = None
    ) -> Optional[dict[str, Any]]:
        group = self.get_character(group_id)
        if not group or not group.get("is_group"):
            return None
        valid_ids = [
            m["id"]
            for m in (self.get_character(int(mid)) for mid in dict.fromkeys(member_ids))
            if m and not m.get("is_group")
        ]
        if len(valid_ids) < 2:
            raise ValueError("グループには2人以上のメンバーが必要です。")
        upd = dict(patch or {})
        upd["member_ids"] = valid_ids
        upd["is_group"] = True
        return self.update_character(group_id, upd)

    def update_character_flags(
        self, character_id: int, patch: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        return self.update_character(character_id, patch)

    def set_active_character(self, character_id: int) -> Optional[dict[str, Any]]:
        target = self.get_character(character_id)
        if not target:
            return None
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE characters SET is_active = 0")
            conn.execute(
                "UPDATE characters SET is_active = 1 WHERE id = ?", (character_id,)
            )
            conn.execute(
                "INSERT OR IGNORE INTO runtime_state (character_id) VALUES (?)",
                (character_id,),
            )
        return self.get_character(character_id)

    def delete_character(self, character_id: int) -> bool:
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) AS cnt FROM characters").fetchone()["cnt"]
            if total <= 1:
                return False
            was_active = conn.execute(
                "SELECT is_active FROM characters WHERE id = ?", (character_id,)
            ).fetchone()
            if not was_active:
                return False
            conn.execute("DELETE FROM characters WHERE id = ?", (character_id,))
            # Prune deleted character ID from any group rooms
            group_rows = conn.execute(
                "SELECT id, member_ids_json FROM characters WHERE is_group = 1"
            ).fetchall()
            for gr in group_rows:
                m_ids = [int(x) for x in json.loads(gr["member_ids_json"] or "[]")]
                if character_id in m_ids:
                    next_ids = [x for x in m_ids if x != character_id]
                    conn.execute(
                        "UPDATE characters SET member_ids_json = ? WHERE id = ?",
                        (json.dumps(next_ids), gr["id"]),
                    )
            if was_active["is_active"]:
                first = conn.execute(
                    "SELECT id FROM characters ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if first:
                    conn.execute(
                        "UPDATE characters SET is_active = 1 WHERE id = ?", (first["id"],)
                    )
            return True

    # ------------------------------------------------------------------
    # Lore / RAG entries
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_lore(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        emb = json.loads(row["embedding_json"]) if row["embedding_json"] else None
        return {
            "id": row["id"],
            "character_id": row["character_id"],
            "title": row["title"],
            "category": row["category"] or "背景設定",
            "keywords": row["keywords"] or "",
            "content": row["content"],
            "rag_type": (row["rag_type"] if "rag_type" in keys else None) or "character_rag",
            "priority": int(row["priority"]),
            "always_include": bool(row["always_include"]),
            "enabled": bool(row["enabled"]),
            "embedding": emb,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_lore(self, character_id: int) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM lore_entries
                WHERE character_id = ?
                ORDER BY always_include DESC, priority DESC, id ASC
                """,
                (character_id,),
            ).fetchall()
            return [self._row_to_lore(r) for r in rows]

    def get_lore(self, lore_id: int) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM lore_entries WHERE id = ?", (lore_id,)
            ).fetchone()
            return self._row_to_lore(row) if row else None

    def create_lore(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_or_local_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO lore_entries (
                    character_id, title, category, keywords, content,
                    rag_type, priority, always_include, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(data["character_id"]),
                    data["title"].strip(),
                    data.get("category", "背景設定").strip() or "背景設定",
                    data.get("keywords", "").strip(),
                    data["content"].strip(),
                    (data.get("rag_type") or "character_rag").strip() or "character_rag",
                    int(data.get("priority", 5)),
                    1 if data.get("always_include", False) else 0,
                    1 if data.get("enabled", True) else 0,
                    now,
                    now,
                ),
            )
            lore_id = cur.lastrowid
        return self.get_lore(lore_id)  # type: ignore[return-value]

    def update_lore(self, lore_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        existing = self.get_lore(lore_id)
        if not existing:
            return None
        now = utc_or_local_iso()
        content_changed = (
            data.get("title", existing["title"]) != existing["title"]
            or data.get("keywords", existing["keywords"]) != existing["keywords"]
            or data.get("content", existing["content"]) != existing["content"]
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE lore_entries SET
                    title = ?,
                    category = ?,
                    keywords = ?,
                    content = ?,
                    priority = ?,
                    always_include = ?,
                    enabled = ?,
                    embedding_json = CASE WHEN ? THEN NULL ELSE embedding_json END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    data.get("title", existing["title"]).strip(),
                    data.get("category", existing["category"]).strip() or "背景設定",
                    data.get("keywords", existing["keywords"]).strip(),
                    data.get("content", existing["content"]).strip(),
                    int(data.get("priority", existing["priority"])),
                    1 if data.get("always_include", existing["always_include"]) else 0,
                    1 if data.get("enabled", existing["enabled"]) else 0,
                    1 if content_changed else 0,
                    now,
                    lore_id,
                ),
            )
        return self.get_lore(lore_id)

    def update_lore_embedding(self, lore_id: int, embedding: list[float]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE lore_entries SET embedding_json = ? WHERE id = ?",
                (json.dumps(embedding), lore_id),
            )

    def delete_lore(self, lore_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM lore_entries WHERE id = ?", (lore_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_message(
        row: sqlite3.Row, sender_lookup: Optional[dict[int, dict[str, Any]]] = None
    ) -> dict[str, Any]:
        keys = row.keys()
        sid = row["sender_character_id"] if "sender_character_id" in keys else None
        s_info = sender_lookup.get(int(sid)) if (sender_lookup and sid is not None) else None
        msg: dict[str, Any] = {
            "id": row["id"],
            "character_id": row["character_id"],
            "role": row["role"],
            "content": row["content"],
            "sender_character_id": int(sid) if sid is not None else None,
            "is_read": bool(row["is_read"]),
            "user_seen": bool(row["user_seen"]) if "user_seen" in keys else True,
            "is_proactive": bool(row["is_proactive"]),
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "created_at": row["created_at"],
            "read_at": row["read_at"],
        }
        if s_info:
            msg["sender_name"] = s_info["name"]
            msg["sender_avatar_text"] = s_info["avatar_text"]
            msg["sender_avatar_color"] = s_info["avatar_color"]
            msg["sender_avatar_image"] = s_info["avatar_image"]
        return msg

    def add_message(
        self,
        character_id: int,
        role: str,
        content: str,
        *,
        sender_character_id: Optional[int] = None,
        is_read: bool = False,
        user_seen: Optional[bool] = None,
        is_proactive: bool = False,
        metadata: Optional[dict[str, Any]] = None,
        created_at: Optional[str] = None,
    ) -> dict[str, Any]:
        ts = created_at or utc_or_local_iso()
        read_at = ts if is_read else None
        seen_flag = (role == "user") if user_seen is None else bool(user_seen)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    character_id, role, content, sender_character_id,
                    is_read, user_seen, is_proactive,
                    metadata_json, created_at, read_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    character_id,
                    role,
                    content,
                    sender_character_id,
                    1 if is_read else 0,
                    1 if seen_flag else 0,
                    1 if is_proactive else 0,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    ts,
                    read_at,
                ),
            )
            msg_id = cur.lastrowid
            row = conn.execute(
                "SELECT * FROM messages WHERE id = ?", (msg_id,)
            ).fetchone()
            lookup = self._build_char_summary_lookup(conn) if sender_character_id is not None else None
            return self._row_to_message(row, lookup)

    def get_character_unread_count(self, character_id: int) -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE character_id = ? AND role = 'assistant' AND user_seen = 0
                """,
                (character_id,),
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def mark_character_seen(self, character_id: int) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE messages SET user_seen = 1
                WHERE character_id = ? AND role = 'assistant' AND user_seen = 0
                """,
                (character_id,),
            )
            return int(cur.rowcount)

    def get_messages(self, character_id: int, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    WHERE character_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub ORDER BY id ASC
                """,
                (character_id, limit),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_message(r, lookup) for r in rows]

    def get_history_window(
        self, character_id: int, settings: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Return about the latest ``history_limit`` messages, oldest first.

        The start moves one block at a time instead of with every message. Between moves the
        prompt only grows at its end, so the LLM server can reuse its cached prefix.
        """
        fewest, block = _history_sizes(settings)
        with self._lock, self._connect() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE character_id = ?", (character_id,)
            ).fetchone()[0]
            skip = max(0, total - fewest) // block * block
            rows = conn.execute(
                "SELECT * FROM messages WHERE character_id = ? ORDER BY id LIMIT -1 OFFSET ?",
                (character_id, skip),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_message(r, lookup) for r in rows]

    def count_messages(self, character_id: int) -> int:
        with self._lock, self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM messages WHERE character_id = ?", (character_id,)
            ).fetchone()[0]

    def get_messages_for_index(
        self, character_id: int, after_id: int = 0
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, metadata_json, created_at FROM messages
                WHERE character_id = ? AND id > ? ORDER BY id
                """,
                (character_id, after_id),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def get_messages_between(
        self, character_id: int, after_id: int, before_id: int, limit: int
    ) -> list[dict[str, Any]]:
        """Return the oldest ``limit`` messages strictly between two message ids."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages WHERE character_id = ? AND id > ? AND id < ?
                ORDER BY id LIMIT ?
                """,
                (character_id, after_id, before_id, limit),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_message(r, lookup) for r in rows]

    def get_latest_message_time(self) -> Optional[str]:
        """When the last message of any room was written."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT created_at FROM messages ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return row["created_at"] if row else None

    def list_memory_notes(self, character_id: int) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_notes WHERE character_id = ? ORDER BY last_message_id",
                (character_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_memory_note(
        self,
        *,
        character_id: int,
        layer: int,
        content: str,
        first_message_id: int,
        last_message_id: int,
        first_at: str,
        last_at: str,
        replaces: list[int],
    ) -> bool:
        """Store a note in place of the ones it was made from.

        Returns False without changes if the chat was cleared while the note was being written.
        """
        with self._lock, self._connect() as conn:
            if not conn.execute(
                "SELECT 1 FROM messages WHERE id = ? AND character_id = ?",
                (last_message_id, character_id),
            ).fetchone():
                return False
            conn.executemany("DELETE FROM memory_notes WHERE id = ?", [(i,) for i in replaces])
            conn.execute(
                """
                INSERT INTO memory_notes (
                    character_id, layer, content, first_message_id, last_message_id, first_at, last_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (character_id, layer, content, first_message_id, last_message_id, first_at, last_at),
            )
        return True

    def get_messages_by_ids(self, character_id: int, ids: list[int]) -> list[dict[str, Any]]:
        marks = ",".join("?" * len(ids))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM messages WHERE character_id = ? AND id IN ({marks}) ORDER BY id",
                (character_id, *ids),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_message(r, lookup) for r in rows]

    def get_messages_around(self, character_id: int, message_id: int) -> list[dict[str, Any]]:
        """Return a message with the one before and the one after it, oldest first."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (SELECT * FROM messages WHERE character_id = :c AND id <= :m
                               ORDER BY id DESC LIMIT 2)
                UNION ALL
                SELECT * FROM (SELECT * FROM messages WHERE character_id = :c AND id > :m
                               ORDER BY id LIMIT 1)
                ORDER BY id
                """,
                {"c": character_id, "m": message_id},
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_message(r, lookup) for r in rows]

    def get_unread_user_messages(self, character_id: int) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE character_id = ? AND role = 'user' AND is_read = 0
                ORDER BY id ASC
                """,
                (character_id,),
            ).fetchall()
            return [self._row_to_message(r) for r in rows]

    def mark_messages_read(
        self, message_ids: list[int], read_at: Optional[str] = None
    ) -> str:
        ts = read_at or utc_or_local_iso()
        if not message_ids:
            return ts
        placeholders = ",".join("?" for _ in message_ids)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE messages SET is_read = 1, read_at = ? WHERE id IN ({placeholders})",
                [ts, *message_ids],
            )
        return ts

    def get_last_read_or_assistant_message_time(
        self, character_id: int, exclude_message_id: Optional[int] = None
    ) -> Optional[str]:
        with self._lock, self._connect() as conn:
            if exclude_message_id is not None:
                row = conn.execute(
                    """
                    SELECT created_at FROM messages
                    WHERE character_id = ? AND id < ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (character_id, exclude_message_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT created_at FROM messages
                    WHERE character_id = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (character_id,),
                ).fetchone()
            return row["created_at"] if row else None

    def clear_messages(self, character_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE character_id = ?", (character_id,))
            conn.execute("DELETE FROM memory_notes WHERE character_id = ?", (character_id,))
            conn.execute(
                """
                INSERT INTO runtime_state (character_id, proactive_unanswered_count, last_proactive_at, last_interaction_at)
                VALUES (?, 0, NULL, NULL)
                ON CONFLICT(character_id) DO UPDATE SET
                    proactive_unanswered_count = 0,
                    last_proactive_at = NULL,
                    last_interaction_at = NULL
                """,
                (character_id,),
            )

    # ------------------------------------------------------------------
    # Runtime state
    # ------------------------------------------------------------------
    def get_runtime_state(self, character_id: int) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO runtime_state (character_id) VALUES (?)",
                (character_id,),
            )
            row = conn.execute(
                "SELECT * FROM runtime_state WHERE character_id = ?", (character_id,)
            ).fetchone()
            return {
                "character_id": row["character_id"],
                "proactive_unanswered_count": int(row["proactive_unanswered_count"]),
                "last_proactive_at": row["last_proactive_at"],
                "last_interaction_at": row["last_interaction_at"],
            }

    def update_runtime_state(self, character_id: int, **fields: Any) -> dict[str, Any]:
        current = self.get_runtime_state(character_id)
        current.update(fields)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE runtime_state SET
                    proactive_unanswered_count = ?,
                    last_proactive_at = ?,
                    last_interaction_at = ?
                WHERE character_id = ?
                """,
                (
                    int(current["proactive_unanswered_count"]),
                    current["last_proactive_at"],
                    current["last_interaction_at"],
                    character_id,
                ),
            )
        return self.get_runtime_state(character_id)

    # ------------------------------------------------------------------
    # Paired devices (Auth)
    # ------------------------------------------------------------------
    def add_paired_device(self, device_name: str, token_hash: str) -> dict[str, Any]:
        now = utc_or_local_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO paired_devices (device_name, token_hash, created_at, last_seen_at, revoked)
                VALUES (?, ?, ?, ?, 0)
                """,
                (device_name, token_hash, now, now),
            )
            dev_id = cur.lastrowid
            row = conn.execute(
                "SELECT id, device_name, created_at, last_seen_at, revoked FROM paired_devices WHERE id = ?",
                (dev_id,),
            ).fetchone()
            return dict(row)

    def get_device_by_token_hash(self, token_hash: str) -> Optional[dict[str, Any]]:
        now = utc_or_local_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, device_name, created_at, last_seen_at, revoked
                FROM paired_devices
                WHERE token_hash = ? AND revoked = 0
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE paired_devices SET last_seen_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            return dict(row)

    def list_paired_devices(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, device_name, created_at, last_seen_at, revoked
                FROM paired_devices
                WHERE revoked = 0
                ORDER BY id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_paired_device(self, device_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE paired_devices SET revoked = 1 WHERE id = ? AND revoked = 0",
                (device_id,),
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Group-to-Solo Memory Helpers
    # ------------------------------------------------------------------
    def get_groups_for_character(self, character_id: int) -> list[dict[str, Any]]:
        target_id = int(character_id)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE is_group = 1 ORDER BY id ASC"
            ).fetchall()
            groups: list[dict[str, Any]] = []
            for row in rows:
                m_ids = [int(x) for x in json.loads(row["member_ids_json"] or "[]")]
                if target_id in m_ids:
                    groups.append(self._row_to_character(row))
            return groups

    def get_group_memories_for_character(
        self, character_id: int, limit_per_group: int = 40
    ) -> list[dict[str, Any]]:
        groups = self.get_groups_for_character(character_id)
        if not groups:
            return []
        memories: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            lookup = self._build_char_summary_lookup(conn)
            for grp in groups:
                gid = int(grp["id"])
                rows = conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM messages
                        WHERE character_id = ?
                        ORDER BY id DESC
                        LIMIT ?
                    ) sub ORDER BY id ASC
                    """,
                    (gid, max(1, int(limit_per_group))),
                ).fetchall()
                if not rows:
                    continue
                msgs = [self._row_to_message(r, lookup) for r in rows]
                member_names = [
                    lookup[mid]["name"]
                    for mid in grp.get("member_ids", [])
                    if mid in lookup
                ]
                memories.append(
                    {
                        "group_id": gid,
                        "group_name": grp["name"],
                        "user_name": grp.get("user_name") or "あなた",
                        "member_names": member_names,
                        "messages": msgs,
                    }
                )
        return memories

    # ------------------------------------------------------------------
    # Attachments
    # ------------------------------------------------------------------
    def add_attachment(
        self,
        *,
        att_id: str,
        character_id: int,
        message_id: Optional[int],
        filename: str,
        stored_name: str,
        mime_type: str,
        size_bytes: int,
        summary: str = "",
        created_at: Optional[str] = None,
    ) -> dict[str, Any]:
        ts = created_at or utc_or_local_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO attachments (
                    id, character_id, message_id, filename, stored_name,
                    mime_type, size_bytes, summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    att_id,
                    int(character_id),
                    int(message_id) if message_id is not None else None,
                    filename,
                    stored_name,
                    mime_type,
                    int(size_bytes),
                    summary,
                    ts,
                ),
            )
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ?", (att_id,)
            ).fetchone()
            return dict(row)

    def get_attachment(self, att_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ?", (att_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_attachments_for_character(
        self, character_id: int
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM attachments WHERE character_id = ? ORDER BY created_at DESC",
                (int(character_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_attachments_for_character(self, character_id: int) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT stored_name FROM attachments WHERE character_id = ?",
                (int(character_id),),
            ).fetchall()
            stored_names = [r["stored_name"] for r in rows if r["stored_name"]]
            conn.execute(
                "DELETE FROM attachments WHERE character_id = ?",
                (int(character_id),),
            )
            return stored_names

    # ------------------------------------------------------------------
    # Social Events (Inter-character Consultation, Relay & Sharing)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_social_event(
        row: sqlite3.Row, lookup: Optional[dict[int, dict[str, Any]]] = None
    ) -> dict[str, Any]:
        from_id = int(row["from_character_id"])
        target_id = int(row["target_character_id"])
        ev: dict[str, Any] = {
            "id": int(row["id"]),
            "from_character_id": from_id,
            "target_character_id": target_id,
            "event_type": row["event_type"],
            "status": row["status"],
            "summary": row["summary"],
            "detail": json.loads(row["detail_json"] or "{}"),
            "parent_event_id": (
                int(row["parent_event_id"]) if row["parent_event_id"] is not None else None
            ),
            "notify_after": row["notify_after"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if lookup:
            if from_id in lookup:
                ev["from_name"] = lookup[from_id]["name"]
            if target_id in lookup:
                ev["target_name"] = lookup[target_id]["name"]
        return ev

    def create_social_event(
        self,
        *,
        from_character_id: int,
        target_character_id: int,
        event_type: str,
        summary: str,
        detail: Optional[dict[str, Any]] = None,
        status: str = "open",
        parent_event_id: Optional[int] = None,
        notify_after: Optional[str] = None,
        created_at: Optional[str] = None,
    ) -> dict[str, Any]:
        ts = created_at or utc_or_local_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO social_events (
                    from_character_id, target_character_id, event_type, status,
                    summary, detail_json, parent_event_id, notify_after,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(from_character_id),
                    int(target_character_id),
                    event_type,
                    status,
                    summary,
                    json.dumps(detail or {}, ensure_ascii=False),
                    int(parent_event_id) if parent_event_id is not None else None,
                    notify_after,
                    ts,
                    ts,
                ),
            )
            ev_id = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM social_events WHERE id = ?", (ev_id,)
            ).fetchone()
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_social_event(row, lookup)

    def update_social_event(
        self, event_id: int, **fields: Any
    ) -> Optional[dict[str, Any]]:
        now = utc_or_local_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM social_events WHERE id = ?", (int(event_id),)
            ).fetchone()
            if not row:
                return None
            new_status = fields.get("status", row["status"])
            new_summary = fields.get("summary", row["summary"])
            if "detail" in fields:
                new_detail_json = json.dumps(fields["detail"] or {}, ensure_ascii=False)
            else:
                new_detail_json = row["detail_json"]
            new_notify = fields.get("notify_after", row["notify_after"])
            conn.execute(
                """
                UPDATE social_events SET
                    status = ?,
                    summary = ?,
                    detail_json = ?,
                    notify_after = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_status, new_summary, new_detail_json, new_notify, now, int(event_id)),
            )
            upd = conn.execute(
                "SELECT * FROM social_events WHERE id = ?", (int(event_id),)
            ).fetchone()
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_social_event(upd, lookup)

    def get_social_event(self, event_id: int) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM social_events WHERE id = ?", (int(event_id),)
            ).fetchone()
            if not row:
                return None
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_social_event(row, lookup)

    def get_open_requests_for_target(
        self, target_character_id: int, limit: int = 5
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM social_events
                WHERE target_character_id = ?
                  AND event_type = 'request'
                  AND status = 'open'
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(target_character_id), int(limit)),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_social_event(r, lookup) for r in rows]

    def get_pending_report_backs_for_character(
        self, target_character_id: int
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM social_events
                WHERE target_character_id = ?
                  AND event_type = 'report_back'
                  AND status = 'pending_notify'
                ORDER BY id ASC
                """,
                (int(target_character_id),),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_social_event(r, lookup) for r in rows]

    def get_due_social_notifications(self, now_iso: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM social_events
                WHERE event_type = 'report_back'
                  AND status = 'pending_notify'
                  AND (notify_after IS NULL OR notify_after <= ?)
                ORDER BY id ASC
                """,
                (now_iso,),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_social_event(r, lookup) for r in rows]

    def has_recent_social_event(
        self,
        from_character_id: int,
        target_character_id: int,
        event_type: str,
        since_iso: str,
    ) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM social_events
                WHERE from_character_id = ?
                  AND target_character_id = ?
                  AND event_type = ?
                  AND created_at >= ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (int(from_character_id), int(target_character_id), event_type, since_iso),
            ).fetchone()
            if not row:
                return None
            lookup = self._build_char_summary_lookup(conn)
            return self._row_to_social_event(row, lookup)

    def get_social_context_for_character(
        self, character_id: int, limit: int = 6
    ) -> list[dict[str, Any]]:
        cid = int(character_id)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM social_events
                WHERE (
                    target_character_id = ?
                    AND event_type = 'report_back'
                    AND status IN ('pending_notify', 'notified')
                ) OR (
                    target_character_id = ?
                    AND event_type IN ('conversation_share', 'data_share')
                ) OR (
                    from_character_id = ?
                    AND event_type = 'request'
                    AND status IN ('open', 'acted')
                )
                ORDER BY id DESC
                LIMIT ?
                """,
                (cid, cid, cid, int(limit)),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_social_event(r, lookup) for r in rows]

    def list_social_events(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM social_events ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            lookup = self._build_char_summary_lookup(conn)
            return [self._row_to_social_event(r, lookup) for r in rows]

    def delete_social_events_for_character(self, character_id: int) -> None:
        cid = int(character_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                DELETE FROM social_events
                WHERE from_character_id = ? OR target_character_id = ?
                """,
                (cid, cid),
            )

    def upsert_character_from_pack(
        self, char_data: dict[str, Any], lore_list: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Idempotently install or update a character and its Dual-RAG lore from a World Pack."""
        name = (char_data.get("name") or "").strip()
        if not name:
            raise ValueError("Character name is required")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM characters WHERE name = ? AND is_group = 0 ORDER BY id ASC LIMIT 1",
                (name,),
            ).fetchone()
            if row is None:
                cid = self._insert_character_with_lore(
                    conn, char_data, lore_list, is_active=False
                )
            else:
                cid = int(row["id"])
                conn.execute(
                    """
                    UPDATE characters SET
                        subtitle = ?,
                        avatar_text = ?,
                        avatar_color = ?,
                        avatar_image = CASE WHEN ? != '' THEN ? ELSE avatar_image END,
                        user_name = ?,
                        persona = ?,
                        speech_style = ?,
                        ng_rules = ?,
                        author_note = ?,
                        memory_mode = CASE WHEN ? THEN ? ELSE memory_mode END,
                        relationship_stage = ?,
                        current_mood = ?,
                        current_scenario = ?,
                        group_tag = ?,
                        source_world = ?,
                        example_dialogues_json = ?,
                        topic_seeds_json = ?
                    WHERE id = ?
                    """,
                    (
                        char_data.get("subtitle", ""),
                        char_data.get("avatar_text", name[:1]),
                        char_data.get("avatar_color", "#2391A6"),
                        char_data.get("avatar_image", ""),
                        char_data.get("avatar_image", ""),
                        char_data.get("user_name", "あなた"),
                        char_data.get("persona", ""),
                        char_data.get("speech_style", ""),
                        char_data.get("ng_rules", ""),
                        char_data.get("author_note", ""),
                        1 if "memory_mode" in char_data else 0,
                        _memory_mode(char_data.get("memory_mode")),
                        char_data.get("relationship_stage", ""),
                        char_data.get("current_mood", ""),
                        char_data.get("current_scenario", "日常のチャット"),
                        char_data.get("group_tag", "友だち"),
                        char_data.get("source_world", ""),
                        json.dumps(char_data.get("example_dialogues", []), ensure_ascii=False),
                        json.dumps(char_data.get("topic_seeds", []), ensure_ascii=False),
                        cid,
                    ),
                )
                existing_titles = {
                    (r["title"], r["rag_type"] or "character_rag")
                    for r in conn.execute(
                        "SELECT title, rag_type FROM lore_entries WHERE character_id = ?",
                        (cid,),
                    ).fetchall()
                }
                now = utc_or_local_iso()
                for entry in lore_list:
                    rag_type = (entry.get("rag_type") or "character_rag").strip() or "character_rag"
                    if (entry["title"], rag_type) in existing_titles:
                        continue
                    conn.execute(
                        """
                        INSERT INTO lore_entries (
                            character_id, title, category, keywords, content,
                            rag_type, priority, always_include, enabled, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cid,
                            entry["title"],
                            entry.get("category", "背景設定"),
                            entry.get("keywords", ""),
                            entry["content"],
                            rag_type,
                            int(entry.get("priority", 5)),
                            1 if entry.get("always_include", False) else 0,
                            1 if entry.get("enabled", True) else 0,
                            now,
                            now,
                        ),
                    )
        return self.get_character(cid)  # type: ignore[return-value]

    def upsert_group_from_pack(
        self,
        group_data: dict[str, Any],
        member_names: list[str],
        lore_list: list[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """Idempotently install or update a group chat room from a World Pack."""
        gname = (group_data.get("name") or "").strip()
        if not gname:
            raise ValueError("Group name is required")
        with self._lock, self._connect() as conn:
            char_rows = conn.execute(
                "SELECT id, name FROM characters WHERE is_group = 0"
            ).fetchall()
            name_to_id = {r["name"]: int(r["id"]) for r in char_rows}
            member_ids = [name_to_id[n] for n in member_names if n in name_to_id]
            if len(member_ids) < 2:
                return None

            row = conn.execute(
                "SELECT id, member_ids_json FROM characters WHERE name = ? AND is_group = 1 ORDER BY id ASC LIMIT 1",
                (gname,),
            ).fetchone()
            payload = dict(group_data)
            payload["is_group"] = True
            payload["member_ids"] = member_ids
            if row is None:
                gid = self._insert_character_with_lore(
                    conn, payload, lore_list, is_active=False
                )
            else:
                gid = int(row["id"])
                cur_ids = json.loads(row["member_ids_json"] or "[]")
                merged_ids = list(dict.fromkeys([int(x) for x in member_ids] + [int(x) for x in cur_ids]))
                conn.execute(
                    """
                    UPDATE characters SET
                        subtitle = ?,
                        avatar_image = CASE WHEN ? != '' THEN ? ELSE avatar_image END,
                        persona = ?,
                        speech_style = ?,
                        ng_rules = ?,
                        author_note = ?,
                        source_world = ?,
                        member_ids_json = ?
                    WHERE id = ?
                    """,
                    (
                        payload.get("subtitle", ""),
                        payload.get("avatar_image", ""),
                        payload.get("avatar_image", ""),
                        payload.get("persona", ""),
                        payload.get("speech_style", ""),
                        payload.get("ng_rules", ""),
                        payload.get("author_note", ""),
                        payload.get("source_world", ""),
                        json.dumps(merged_ids),
                        gid,
                    ),
                )
        return self.get_character(gid)
