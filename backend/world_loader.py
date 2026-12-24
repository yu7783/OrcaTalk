"""Recursive multi-tier World Pack loader for OrcaTalk.

Supports arbitrary directory nesting under ``examples/`` and ``worlds/``:
    {lang}/{WorldName}/
        world.json
        data_rag/
        ... (any depth of category folders) .../
            {GroupName}/
                group.json
                data_rag/ (optional category/group lore)
                {CharacterName}/
                    profile.json
                    avatar.png (or avatar.jpg)
                    character_rag/ (optional extra character lore)
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_AVATAR_CANDIDATES = ("avatar.png", "avatar.jpg", "avatar.jpeg", "avatar.webp")


def load_avatar_data_url(path: Path) -> str:
    """Load an avatar image file as a base64 data URL, or return '' if missing."""
    if not path or not path.is_file():
        return ""
    mime = _IMAGE_MIME.get(path.suffix.lower())
    if not mime:
        return ""
    raw = path.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _safe_priority(value: Any, default: int) -> int:
    try:
        return min(10, max(1, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _find_avatar_in_dir(folder: Path, explicit_rel: str = "") -> str:
    if explicit_rel:
        cand = folder / explicit_rel
        # Packs come from third parties: never follow a path out of the pack folder.
        if cand.is_file() and cand.resolve().is_relative_to(folder.resolve()):
            return load_avatar_data_url(cand)
    for fname in _AVATAR_CANDIDATES:
        cand = folder / fname
        if cand.is_file():
            return load_avatar_data_url(cand)
    return ""


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_rag_dir(rag_dir: Path, rag_type: str = "data_rag") -> list[dict[str, Any]]:
    """Load lore entries from a ``data_rag/`` or ``character_rag/`` directory."""
    if not rag_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for path in sorted(rag_dir.rglob("*")):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext == ".json":
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            items = raw if isinstance(raw, list) else raw.get("entries", []) if isinstance(raw, dict) else []
            for item in items:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or path.stem).strip()
                content = str(item.get("content") or "").strip()
                if not content:
                    continue
                entries.append(
                    {
                        "title": title,
                        "category": str(item.get("category") or ("世界設定" if rag_type == "data_rag" else "キャラクター設定")),
                        "keywords": str(item.get("keywords") or ""),
                        "content": content,
                        "priority": _safe_priority(item.get("priority"), 6),
                        "always_include": bool(item.get("always_include", False)),
                        "enabled": bool(item.get("enabled", True)),
                        "rag_type": str(item.get("rag_type") or rag_type),
                    }
                )
        elif ext in (".md", ".txt"):
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                continue
            title = path.stem.replace("_", " ").replace("-", " ").strip() or "Lore"
            entries.append(
                {
                    "title": title,
                    "category": "世界設定" if rag_type == "data_rag" else "キャラクター設定",
                    "keywords": title,
                    "content": text,
                    "priority": 6,
                    "always_include": False,
                    "enabled": True,
                    "rag_type": rag_type,
                }
            )
    return entries


def _merge_lore_lists(*lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for lst in lists:
        for item in lst:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            if not title or not content:
                continue
            key = (title, str(item.get("rag_type") or "character_rag"))
            if key in seen:
                continue
            seen.add(key)
            merged.append(
                {
                    "title": title,
                    "category": str(item.get("category") or "背景設定"),
                    "keywords": str(item.get("keywords") or ""),
                    "content": content,
                    "priority": _safe_priority(item.get("priority"), 5),
                    "always_include": bool(item.get("always_include", False)),
                    "enabled": bool(item.get("enabled", True)),
                    "rag_type": str(item.get("rag_type") or "character_rag"),
                }
            )
    return merged


def _merge_social(dst: dict[str, Any], src: dict[str, Any]) -> None:
    if not isinstance(src, dict):
        return
    for name, peers in (src.get("close_relations") or {}).items():
        if not isinstance(peers, list):
            continue
        cur = dst["close_relations"].setdefault(str(name), [])
        for p in peers:
            ps = str(p)
            if ps and ps not in cur:
                cur.append(ps)
    for speaker, aliases in (src.get("speaker_aliases") or {}).items():
        if isinstance(aliases, dict):
            cur_map = dst["speaker_aliases"].setdefault(str(speaker), {})
            for k, v in aliases.items():
                cur_map[str(k)] = str(v)
    for speaker, seeds in (src.get("consult_seeds") or {}).items():
        if isinstance(seeds, list):
            cur_seeds = dst["consult_seeds"].setdefault(str(speaker), [])
            for s in seeds:
                if isinstance(s, dict) and s.get("target_name") and s.get("topic"):
                    if s not in cur_seeds:
                        cur_seeds.append(
                            {
                                "target_name": str(s["target_name"]),
                                "topic": str(s["topic"]),
                            }
                        )


def _walk_world_subtree(
    folder: Path,
    *,
    world_name: str,
    world_meta: dict[str, Any],
    inherited_data_rag: list[dict[str, Any]],
    characters_out: list[dict[str, Any]],
    groups_out: list[dict[str, Any]],
) -> None:
    local_data_rag = load_rag_dir(folder / "data_rag", rag_type="data_rag")
    combined_data_rag = _merge_lore_lists(inherited_data_rag, local_data_rag)

    profile_path = folder / "profile.json"
    if profile_path.is_file():
        prof = _read_json_dict(profile_path)
        char_data = dict(prof.get("character") if isinstance(prof.get("character"), dict) else prof)
        char_data.pop("lore", None)
        char_data.pop("character_rag", None)
        if world_meta.get("default_user_name") and not char_data.get("user_name"):
            char_data["user_name"] = world_meta["default_user_name"]
        if not char_data.get("avatar_image"):
            char_data["avatar_image"] = _find_avatar_in_dir(
                folder, str(char_data.get("avatar_file") or "")
            )
        char_data["source_world"] = world_name
        raw_char_lore = prof.get("lore") or prof.get("character_rag") or []
        char_lore = [
            {**dict(entry), "rag_type": str(entry.get("rag_type") or "character_rag")}
            for entry in raw_char_lore
            if isinstance(entry, dict)
        ]
        extra_char_rag = load_rag_dir(folder / "character_rag", rag_type="character_rag")
        all_lore = _merge_lore_lists(char_lore, extra_char_rag, combined_data_rag)
        if char_data.get("name"):
            characters_out.append({"character": char_data, "lore": all_lore})

    group_path = folder / "group.json"
    if group_path.is_file():
        grp_raw = _read_json_dict(group_path)
        grp_data = dict(grp_raw.get("group") if isinstance(grp_raw.get("group"), dict) else grp_raw)
        grp_data.pop("lore", None)
        grp_data["is_group"] = True
        if world_meta.get("default_user_name") and not grp_data.get("user_name"):
            grp_data["user_name"] = world_meta["default_user_name"]
        if not grp_data.get("avatar_image"):
            grp_data["avatar_image"] = _find_avatar_in_dir(
                folder, str(grp_data.get("avatar_file") or "")
            )
        grp_data["source_world"] = world_name
        raw_grp_lore = grp_raw.get("lore") or []
        grp_lore = [
            {**dict(entry), "rag_type": str(entry.get("rag_type") or "character_rag")}
            for entry in raw_grp_lore
            if isinstance(entry, dict)
        ]
        all_grp_lore = _merge_lore_lists(grp_lore, combined_data_rag)
        if grp_data.get("name"):
            groups_out.append({"group": grp_data, "lore": all_grp_lore})

    for sub in sorted(folder.iterdir()):
        if not sub.is_dir():
            continue
        if sub.name in ("data_rag", "character_rag", "__pycache__", ".git"):
            continue
        _walk_world_subtree(
            sub,
            world_name=world_name,
            world_meta=world_meta,
            inherited_data_rag=combined_data_rag,
            characters_out=characters_out,
            groups_out=groups_out,
        )


def scan_worlds_root(root_dir: Path) -> dict[str, Any]:
    """Recursively scan a directory tree containing World Packs at any depth."""
    worlds: list[dict[str, Any]] = []
    characters: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    social: dict[str, Any] = {
        "close_relations": {},
        "speaker_aliases": {},
        "consult_seeds": {},
    }

    if not root_dir.is_dir():
        return {
            "worlds": worlds,
            "characters": characters,
            "groups": groups,
            "social": social,
        }

    # Find all world.json markers recursively (sorted for deterministic ordering)
    world_files = sorted(root_dir.rglob("world.json"))
    for wf in world_files:
        wdir = wf.parent
        wmeta = _read_json_dict(wf)
        wname = str(wmeta.get("name") or wdir.name).strip()
        worlds.append(
            {
                "name": wname,
                "path": wdir.relative_to(root_dir).as_posix(),
                "description": str(wmeta.get("description") or ""),
                "language": str(wmeta.get("language") or ""),
                "tags": wmeta["tags"] if isinstance(wmeta.get("tags"), list) else [],
            }
        )
        # One malformed pack must not stop the others (or the whole app) from loading.
        w_chars: list[dict[str, Any]] = []
        w_groups: list[dict[str, Any]] = []
        try:
            _merge_social(social, wmeta.get("social") or {})
            _walk_world_subtree(
                wdir,
                world_name=wname,
                world_meta=wmeta,
                inherited_data_rag=[],
                characters_out=w_chars,
                groups_out=w_groups,
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
            logger.warning("Skipping malformed world pack %s: %s", wdir, exc)
            continue
        characters.extend(w_chars)
        groups.extend(w_groups)

    return {
        "worlds": worlds,
        "characters": characters,
        "groups": groups,
        "social": social,
    }


def load_default_presets(
    base_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Load default original sample presets from ``examples/`` (plus ``worlds/`` social data)."""
    examples_ja = base_dir / "examples" / "JA"
    examples_en = base_dir / "examples" / "EN"
    examples_root = base_dir / "examples"

    target = examples_ja if examples_ja.is_dir() else (examples_en if examples_en.is_dir() else examples_root)
    scanned = scan_worlds_root(target)

    # Also register any locally installed worlds under worlds/
    worlds_dir = base_dir / "worlds"
    if worlds_dir.is_dir():
        extra = scan_worlds_root(worlds_dir)
        _merge_social(scanned["social"], extra["social"])

    return scanned["characters"], scanned["groups"], scanned["social"]
