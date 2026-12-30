"""Character studio projects: the editable form of a World Pack.

A project is one JSON document. Characters are referred to by id, so renaming one keeps its
groups and relations. ``write_pack`` turns a project into the folder layout that
``world_loader`` reads, and ``project_from_pack`` does the reverse.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
from pathlib import Path
from typing import Any, Iterable

from backend.world_loader import _safe_priority

# Lore saved from a chat with "+記憶". It is private, so exports leave it out by default.
MEMORY_CATEGORY = "会話の記憶"
DEFAULT_USER_NAME = "あなた"

_MAX_TEXT = 20_000
_MAX_ITEMS = 300
_MAX_IMAGE = 8_000_000
_IMAGE_RE = re.compile(r"data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)")
_IMAGE_EXT = {"png": "png", "jpeg": "jpg", "webp": "webp"}  # what world_loader looks for
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def _field(key: str, label: str, kind: str = "text", hint: str = "", **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "kind": kind, "hint": hint, **extra}


_PERSON_FIELDS = [
    _field("name", "名前"),
    _field("subtitle", "ひとこと", hint="一覧の名前の下に出る短い文"),
    _field("avatar", "アイコン", "avatar"),
    _field("persona", "人物設定", "area", "性格、立場、好きなもの、相手との関係など。いちばん大事な欄です。"),
    _field("speech_style", "話し方", "area", "一人称、語尾、敬語かタメ口か"),
    _field("ng_rules", "してはいけないこと", "area", "言わせたくない言葉や、守らせたい決まり"),
    _field("author_note", "毎回の念押し", "area", "返信の直前に毎回渡す短い指示。長くすると返信が遅くなります。"),
    _field("relationship_stage", "いまの関係", hint="例：付き合いの長い友だち"),
    _field("current_mood", "いまの気分"),
    _field("current_scenario", "いまの状況", hint="例：放課後のチャット"),
    _field("example_dialogues", "会話の見本", "dialogues", "2〜4組あると口調が安定します。"),
    _field("topic_seeds", "話しかけるときの話題", "lines", "1行に1つ"),
]

# Both clients build their forms from this, so a field is only described here.
SCHEMA: dict[str, list[dict[str, Any]]] = {
    "world": [
        _field("name", "ワールド名"),
        _field("description", "説明", "area"),
        _field("language", "言語", "select", options=[["JA", "日本語"], ["EN", "English"]]),
        _field("default_user_name", "相手の呼び名", hint="キャラがあなたを呼ぶ名前。空なら「あなた」"),
        _field("tags", "タグ", "lines", "1行に1つ"),
    ],
    "characters": _PERSON_FIELDS,
    "groups": [
        *_PERSON_FIELDS[:3],
        _field("members", "メンバー", "members", "2人以上"),
        _field("persona", "グループの説明", "area", "どんな集まりで、だれがどう関わっているか"),
        *_PERSON_FIELDS[4:],
    ],
    "lore": [
        _field("title", "タイトル"),
        _field("category", "分類"),
        _field("keywords", "キーワード", hint="この言葉が会話に出ると思い出します。カンマ区切り"),
        _field("content", "内容", "area"),
        _field("priority", "優先度（1〜10）", "number", min=1, max=10),
        _field("always_include", "いつも思い出しておく", "check"),
    ],
    "relations": [
        _field("source", "だれが", "character"),
        _field("target", "だれを", "character"),
        _field("close", "親しい（相談したり話題にしたりする）", "check"),
        _field("alias", "呼び方", hint="例：店長"),
        _field("topics", "相談ごと", "lines", "その人についてあなたに相談してくる話題。1行に1つ"),
    ],
}


# ----------------------------------------------------------------------
# Cleaning: whatever a client or a pack sends becomes a complete document
# ----------------------------------------------------------------------
def _text(value: Any) -> str:
    return str(value)[:_MAX_TEXT] if isinstance(value, (str, int, float)) else ""


def _items(value: Any) -> list[dict[str, Any]]:
    return [v for v in value[:_MAX_ITEMS] if isinstance(v, dict)] if isinstance(value, list) else []


def _lines(value: Any) -> list[str]:
    values = value[:_MAX_ITEMS] if isinstance(value, list) else []
    return [t for t in (_text(v).strip() for v in values) if t]


def clean_lore(value: Any) -> list[dict[str, Any]]:
    return [
        {
            "title": _text(e.get("title")),
            "category": _text(e.get("category")) or "背景設定",
            "keywords": _text(e.get("keywords")),
            "content": _text(e.get("content")),
            "priority": _safe_priority(e.get("priority"), 5),
            "always_include": bool(e.get("always_include", False)),
        }
        for e in _items(value)
    ]


def _clean_person(p: dict[str, Any], used: set[str]) -> dict[str, Any]:
    pid = _text(p.get("id"))
    if not re.fullmatch(r"[0-9a-f]{8}", pid) or pid in used:
        pid = secrets.token_hex(4)
    used.add(pid)
    image = p.get("avatar_image")
    color = _text(p.get("avatar_color"))
    out: dict[str, Any] = {
        "id": pid,
        "avatar_text": _text(p.get("avatar_text"))[:4],
        "avatar_color": color if _COLOR_RE.fullmatch(color) else "#2391A6",
        "avatar_image": image
        if isinstance(image, str) and len(image) <= _MAX_IMAGE and _IMAGE_RE.fullmatch(image)
        else "",
        "example_dialogues": [
            {"user": _text(d.get("user")), "assistant": _text(d.get("assistant"))}
            for d in _items(p.get("example_dialogues"))
        ],
        "topic_seeds": _lines(p.get("topic_seeds")),
        "lore": clean_lore(p.get("lore")),
    }
    for field in _PERSON_FIELDS:
        if field["kind"] in ("text", "area"):
            out[field["key"]] = _text(p.get(field["key"]))
    return out


def clean_project(data: Any) -> dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    world = data.get("world") if isinstance(data.get("world"), dict) else {}
    used: set[str] = set()
    characters = [_clean_person(c, used) for c in _items(data.get("characters"))]
    known = {c["id"] for c in characters}
    groups = []
    for g in _items(data.get("groups")):
        members = g.get("members") if isinstance(g.get("members"), list) else []
        groups.append(
            {**_clean_person(g, used), "members": [m for m in dict.fromkeys(map(str, members)) if m in known]}
        )
    relations = []
    for r in _items(data.get("relations")):
        source, target = _text(r.get("source")), _text(r.get("target"))
        relations.append(
            {
                "source": source if source in known else "",
                "target": target if target in known else "",
                "close": bool(r.get("close", True)),
                "alias": _text(r.get("alias")),
                "topics": _lines(r.get("topics")),
            }
        )
    language = _text(world.get("language")).upper()
    return {
        "world": {
            "name": _text(world.get("name")),
            "description": _text(world.get("description")),
            "language": language if language in ("JA", "EN") else "JA",
            "default_user_name": _text(world.get("default_user_name")),
            "tags": _lines(world.get("tags")),
        },
        "characters": characters,
        "groups": groups,
        "data_rag": clean_lore(data.get("data_rag")),
        "relations": relations,
    }


# ----------------------------------------------------------------------
# Checks before a project leaves the studio
# ----------------------------------------------------------------------
def find_problems(project: dict[str, Any]) -> list[str]:
    """What has to be fixed before the project can be exported or added to the chats."""
    problems = []
    if not project["world"]["name"].strip():
        problems.append("ワールド名を入れてください。")
    if not project["characters"]:
        problems.append("キャラを1人以上作ってください。")
    for kind, people in (("キャラ", project["characters"]), ("グループ", project["groups"])):
        seen: set[str] = set()
        for p in people:
            name = p["name"].strip()
            if not name:
                problems.append(f"名前のない{kind}があります。")
            elif name in seen:
                problems.append(f"「{name}」という{kind}が2つあります。名前を変えてください。")
            seen.add(name)
            if kind == "キャラ" and not p["persona"].strip():
                problems.append(f"「{name or '名前なし'}」の人物設定が空です。")
            if kind == "グループ" and len(p["members"]) < 2:
                problems.append(f"グループ「{name or '名前なし'}」のメンバーを2人以上選んでください。")
    return list(dict.fromkeys(problems))


def count_memories(project: dict[str, Any]) -> int:
    lists = [project["data_rag"], *(p["lore"] for p in project["characters"] + project["groups"])]
    return sum(e["category"].strip() == MEMORY_CATEGORY for entries in lists for e in entries)


# ----------------------------------------------------------------------
# Project -> pack folder
# ----------------------------------------------------------------------
_RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


def folder_name(name: str, used: set[str]) -> str:
    """A folder name that works on every system and is not in ``used`` yet."""
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" ._")[:60].strip(" .") or "untitled"
    if stem.lower() in _RESERVED or stem.lower() in ("data_rag", "character_rag"):
        stem = f"_{stem}"
    candidate, n = stem, 2
    while candidate.lower() in used:
        candidate, n = f"{stem}_{n}", n + 1
    used.add(candidate.lower())
    return candidate


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _export_lore(entries: list[dict[str, Any]], memories: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    titles: set[str] = set()
    for e in entries:
        if not e["content"].strip() or (not memories and e["category"].strip() == MEMORY_CATEGORY):
            continue
        # The loader keeps one entry per title.
        base = title = e["title"].strip() or e["content"].strip()[:20]
        n = 2
        while title in titles:
            title, n = f"{base} ({n})", n + 1
        titles.add(title)
        out.append({**e, "title": title})
    return out


def _write_person(folder: Path, filename: str, person: dict[str, Any], extra: dict[str, Any], memories: bool) -> None:
    data: dict[str, Any] = {f["key"]: person[f["key"]] for f in _PERSON_FIELDS if f["key"] in person}
    data["name"] = person["name"].strip()
    data["avatar_text"] = person["avatar_text"].strip() or data["name"][:1]
    data["avatar_color"] = person["avatar_color"]
    data["example_dialogues"] = [
        d for d in person["example_dialogues"] if d["user"].strip() and d["assistant"].strip()
    ]
    data.update(extra)
    data["lore"] = _export_lore(person["lore"], memories)
    folder.mkdir(parents=True, exist_ok=True)
    match = _IMAGE_RE.fullmatch(person["avatar_image"])
    if match and match[1] in _IMAGE_EXT:
        try:
            image = base64.b64decode(match[2], validate=True)
        except ValueError:
            image = b""
        if image:
            (folder / f"avatar.{_IMAGE_EXT[match[1]]}").write_bytes(image)
    elif match:
        data["avatar_image"] = person["avatar_image"]
    _write_json(folder / filename, data)


def _social(project: dict[str, Any]) -> dict[str, Any]:
    names = {c["id"]: c["name"].strip() for c in project["characters"]}
    social: dict[str, Any] = {"close_relations": {}, "speaker_aliases": {}, "consult_seeds": {}}
    for r in project["relations"]:
        source, target = names.get(r["source"]), names.get(r["target"])
        if not source or not target or source == target:
            continue
        if r["close"] and target not in social["close_relations"].setdefault(source, []):
            social["close_relations"][source].append(target)
        if r["alias"].strip():
            social["speaker_aliases"].setdefault(source, {})[r["alias"].strip()] = target
        for topic in r["topics"]:
            social["consult_seeds"].setdefault(source, []).append({"target_name": target, "topic": topic})
    return {key: {k: v for k, v in table.items() if v} for key, table in social.items()}


def write_pack(project: dict[str, Any], root: Path, *, memories: bool, user_name: bool) -> Path:
    """Write ``{language}/{world}/...`` below ``root`` and return the world's folder."""
    world = project["world"]
    folder = root / world["language"] / folder_name(world["name"], set())
    meta = {k: world[k] for k in ("name", "description", "language", "tags")}
    meta["name"] = meta["name"].strip()
    if user_name and world["default_user_name"].strip():
        meta["default_user_name"] = world["default_user_name"].strip()
    meta["social"] = _social(project)
    _write_json(folder / "world.json", meta)
    world_lore = _export_lore(project["data_rag"], memories)
    if world_lore:
        _write_json(folder / "data_rag" / "world_lore.json", world_lore)

    names = {c["id"]: c["name"].strip() for c in project["characters"]}
    home: dict[str, Path] = {}  # a character lives in the folder of its first group
    top: set[str] = set()
    for g in project["groups"]:
        path = folder / folder_name(g["name"], top)
        members = [names[m] for m in g["members"]]
        _write_person(path, "group.json", g, {"is_group": True, "member_names": members}, memories)
        for m in g["members"]:
            home.setdefault(m, path)
    taken: dict[Path, set[str]] = {folder: top}
    for c in project["characters"]:
        parent = home.get(c["id"], folder)
        path = parent / folder_name(c["name"], taken.setdefault(parent, set()))
        _write_person(path, "profile.json", c, {}, memories)
    return folder


# ----------------------------------------------------------------------
# Pack or installed characters -> project
# ----------------------------------------------------------------------
def project_from_pack(
    world: dict[str, Any],
    characters: Iterable[dict[str, Any]],
    groups: Iterable[dict[str, Any]],
    social: dict[str, Any],
) -> dict[str, Any]:
    """``characters`` and ``groups`` have the shape that ``scan_worlds_root`` returns.

    The world's knowledge was copied to every character when the pack was read or installed;
    here it becomes one list again.
    """
    data_rag: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def own_lore(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        own = []
        for e in entries:
            if e.get("rag_type") != "data_rag":
                own.append(e)
            elif (key := (str(e.get("title")).strip(), str(e.get("content")).strip())) not in seen:
                seen.add(key)
                data_rag.append(e)
        return own

    ids: dict[str, str] = {}
    people = []
    for item in characters:
        c = item["character"]
        if c["name"] in ids:
            continue
        ids[c["name"]] = secrets.token_hex(4)
        people.append({**c, "id": ids[c["name"]], "lore": own_lore(item.get("lore") or [])})
    rooms = [
        {
            **item["group"],
            "id": "",
            "members": [ids[n] for n in item["group"].get("member_names") or [] if n in ids],
            "lore": own_lore(item.get("lore") or []),
        }
        for item in groups
    ]

    relations: dict[tuple[str, str], dict[str, Any]] = {}

    def relation(source: str, target: str) -> dict[str, Any]:
        """The pair's row; a throwaway one when somebody is not part of the project."""
        blank = {"source": ids.get(source, ""), "target": ids.get(target, ""), "close": False, "alias": "", "topics": []}
        return relations.setdefault((source, target), blank) if source in ids and target in ids else blank

    for source, targets in (social.get("close_relations") or {}).items():
        for target in targets:
            relation(source, target)["close"] = True
    extra_aliases = []
    for source, aliases in (social.get("speaker_aliases") or {}).items():
        for alias, target in aliases.items():
            row = relation(source, target)
            if row["alias"]:
                extra_aliases.append({**row, "close": False, "alias": alias, "topics": []})
            row["alias"] = row["alias"] or alias
    for source, seeds in (social.get("consult_seeds") or {}).items():
        for seed in seeds:
            relation(source, seed["target_name"])["topics"].append(seed["topic"])

    return clean_project(
        {
            "world": world,
            "characters": people,
            "groups": rooms,
            "data_rag": data_rag,
            "relations": [*relations.values(), *(a for a in extra_aliases if a["source"] and a["target"])],
        }
    )
