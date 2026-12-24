"""Remote & local World Pack catalog client, search, and one-click installer."""

from __future__ import annotations

import json
import time
from pathlib import Path, PureWindowsPath
from typing import Any, Optional
from urllib.parse import urlparse, urlsplit, urlunsplit

import httpx

from backend.config import DEFAULT_WORLD_REPO_URL, WORLDS_DIR
from backend.database import Database
from backend.social_network import register_world_social_data
from backend.world_loader import (
    _read_json_dict,
    scan_worlds_root,
)


def _derive_repo_base(repo_url: str) -> str:
    """Return the folder that holds the manifest (whatever the manifest file is called)."""
    url = (repo_url or DEFAULT_WORLD_REPO_URL).strip()
    if _is_remote(url):
        parts = urlsplit(url)
        path = parts.path
        if path.lower().endswith(".json"):
            path = path.rpartition("/")[0]
        return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))
    if url.lower().endswith(".json"):
        cut = max(url.rfind("/"), url.rfind("\\"))
        return url[:cut] if cut > 0 else "."
    return url.rstrip("/")


def _is_remote(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _resolve_inside(root: Path, rel: str) -> Optional[Path]:
    """Join a manifest-supplied relative path, or return None if it would leave ``root``."""
    win = PureWindowsPath(rel)
    if not rel or win.drive or win.root or ".." in win.parts:
        return None
    dst = (root / rel).resolve()
    return dst if dst.is_relative_to(root.resolve()) else None


def _is_local_source(url: str) -> Optional[Path]:
    if not url:
        return None
    if url.startswith("file://"):
        parsed = urlparse(url)
        raw_path = parsed.path
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return Path(raw_path)
    p = Path(url)
    if p.exists():
        return p
    return None


async def _fetch_bytes(source: str, rel_path: str = "") -> bytes:
    local_root = _is_local_source(source)
    if local_root is not None:
        target = local_root / rel_path if rel_path else local_root
        if not target.is_file():
            raise FileNotFoundError(f"Local file not found: {target}")
        return target.read_bytes()

    url = f"{source.rstrip('/')}/{rel_path.lstrip('/')}" if rel_path else source
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        return resp.content


class WorldStore:
    """Manages fetching, searching, and installing World Packs from OrcaTalk-worlds."""

    def __init__(self, worlds_dir: Path = WORLDS_DIR) -> None:
        self.worlds_dir = Path(worlds_dir)
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._cache_ttl = 300.0

    async def fetch_catalog(
        self, repo_url: str = DEFAULT_WORLD_REPO_URL, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        url = (repo_url or DEFAULT_WORLD_REPO_URL).strip()
        url_path = urlsplit(url).path if _is_remote(url) else url
        if not url_path.lower().endswith(".json") and not _is_local_source(url):
            url = url.rstrip("/") + "/manifest.json"
        local_p = _is_local_source(url)
        if local_p is not None and local_p.is_dir():
            url = str(local_p / "manifest.json")

        now = time.monotonic()
        if not force_refresh and url in self._cache:
            ts, cached = self._cache[url]
            if now - ts < self._cache_ttl:
                return cached

        raw = await _fetch_bytes(url)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid manifest.json format")
        self._cache[url] = (now, data)
        return data

    @staticmethod
    def search_catalog(
        catalog: dict[str, Any], query: str = "", lang: str = "all"
    ) -> dict[str, Any]:
        """Filter worlds, groups, and characters by keyword and language."""
        q = (query or "").strip().lower()
        lang_filter = (lang or "all").strip().upper()
        worlds_out: list[dict[str, Any]] = []

        for w in catalog.get("worlds") or []:
            w_lang = str(w.get("language") or w.get("lang") or "").upper()
            if lang_filter not in ("ALL", "") and w_lang != lang_filter:
                continue

            w_blob = " ".join(
                [
                    str(w.get("name") or ""),
                    str(w.get("description") or ""),
                    str(w.get("path") or ""),
                    " ".join(str(t) for t in (w.get("tags") or [])),
                ]
            ).lower()
            w_matched = (not q) or (q in w_blob)

            matched_groups: list[dict[str, Any]] = []
            for g in w.get("groups") or []:
                g_blob = " ".join(
                    [
                        w_blob,
                        str(g.get("name") or ""),
                        str(g.get("subtitle") or ""),
                        str(g.get("path") or ""),
                        " ".join(str(m) for m in (g.get("member_names") or [])),
                    ]
                ).lower()
                g_matched = w_matched or (q in g_blob)

                matched_chars: list[dict[str, Any]] = []
                for c in g.get("characters") or []:
                    c_blob = " ".join(
                        [
                            g_blob,
                            str(c.get("name") or ""),
                            str(c.get("subtitle") or ""),
                            str(c.get("path") or ""),
                        ]
                    ).lower()
                    if g_matched or (q in c_blob):
                        matched_chars.append(c)

                if g_matched or matched_chars:
                    g_copy = dict(g)
                    g_copy["characters"] = matched_chars if not g_matched else list(g.get("characters") or [])
                    matched_groups.append(g_copy)

            matched_standalone: list[dict[str, Any]] = []
            for c in w.get("characters") or []:
                c_blob = " ".join(
                    [
                        w_blob,
                        str(c.get("name") or ""),
                        str(c.get("subtitle") or ""),
                        str(c.get("path") or ""),
                    ]
                ).lower()
                if w_matched or (q in c_blob):
                    matched_standalone.append(c)

            if w_matched or matched_groups or matched_standalone:
                w_copy = dict(w)
                w_copy["groups"] = matched_groups
                w_copy["characters"] = matched_standalone
                worlds_out.append(w_copy)

        return {
            "schema_version": catalog.get("schema_version", 1),
            "generated_at": catalog.get("generated_at", ""),
            "languages": catalog.get("languages") or [],
            "worlds": worlds_out,
        }

    def _collect_files_for_install(
        self,
        catalog: dict[str, Any],
        item_type: str,
        item_path: str,
    ) -> tuple[Optional[dict[str, Any]], list[str]]:
        """Find target world metadata and all relative file paths needed for installation."""
        norm_path = item_path.strip("/")
        for w in catalog.get("worlds") or []:
            w_path = str(w.get("path") or "").strip("/")
            if item_type == "world" and w_path == norm_path:
                files = list(w.get("all_files") or [])
                return w, files

            base_world_files: list[str] = []
            if w.get("world_file"):
                base_world_files.append(str(w["world_file"]))
            base_world_files.extend(str(f) for f in (w.get("data_rag_files") or []))

            for g in w.get("groups") or []:
                g_path = str(g.get("path") or "").strip("/")
                if item_type == "group" and g_path == norm_path:
                    files = list(base_world_files)
                    files.extend(str(f) for f in (g.get("files") or []))
                    for c in g.get("characters") or []:
                        files.extend(str(f) for f in (c.get("files") or []))
                    return w, list(dict.fromkeys(files))

                for c in g.get("characters") or []:
                    c_path = str(c.get("path") or "").strip("/")
                    if item_type == "character" and c_path == norm_path:
                        files = list(base_world_files)
                        files.extend(str(f) for f in (g.get("data_rag_files") or []))
                        files.extend(str(f) for f in (c.get("files") or []))
                        return w, list(dict.fromkeys(files))

            for c in w.get("characters") or []:
                c_path = str(c.get("path") or "").strip("/")
                if item_type == "character" and c_path == norm_path:
                    files = list(base_world_files)
                    files.extend(str(f) for f in (c.get("files") or []))
                    return w, list(dict.fromkeys(files))

        return None, []

    async def install_item(
        self,
        *,
        repo_url: str,
        item_type: str,
        item_path: str,
        db: Database,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Download files for a world, group, or character and import them into SQLite."""
        catalog = await self.fetch_catalog(repo_url, force_refresh=force_refresh)
        world_entry, files = self._collect_files_for_install(catalog, item_type, item_path)
        if world_entry is None or not files:
            raise ValueError(f"Target {item_type} not found in manifest: {item_path}")

        base_src = _derive_repo_base(repo_url)
        self.worlds_dir.mkdir(parents=True, exist_ok=True)
        for rel in files:
            dst = _resolve_inside(self.worlds_dir, str(rel))
            if dst is None:
                continue
            raw = await _fetch_bytes(base_src, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw)

        # Scan only the downloaded world folder to resolve inherited DataRAG + social graph
        world_local_dir = _resolve_inside(self.worlds_dir, str(world_entry["path"]))
        if world_local_dir is None:
            raise ValueError(f"Invalid world path in manifest: {world_entry['path']}")
        scanned = scan_worlds_root(world_local_dir)
        register_world_social_data(scanned["social"])

        target_norm = (self.worlds_dir / item_path.strip("/")).resolve()
        installed_chars: list[dict[str, Any]] = []
        installed_groups: list[dict[str, Any]] = []

        # Import matching characters first so groups can resolve member IDs
        world_name = str(world_entry.get("name") or "")
        for item in scanned["characters"]:
            cdata = dict(item["character"])
            if item_type != "world" and cdata.get("source_world") != world_name:
                continue
            # Filter to requested scope if installing a single character or group
            if item_type == "character":
                # Check if character directory is inside target_norm
                char_name = cdata["name"]
                prof_matches = any(
                    p.parent.resolve() == target_norm
                    for p in world_local_dir.rglob("profile.json")
                    if (_read_json_dict(p).get("name") or _read_json_dict(p).get("character", {}).get("name")) == char_name
                )
                if not prof_matches:
                    continue
            elif item_type == "group":
                # Check if character belongs to this group path
                char_name = cdata["name"]
                in_group = any(
                    p.parent.resolve() == target_norm or target_norm in p.parent.resolve().parents
                    for p in world_local_dir.rglob("profile.json")
                    if (_read_json_dict(p).get("name") or _read_json_dict(p).get("character", {}).get("name")) == char_name
                )
                if not in_group:
                    continue

            saved = db.upsert_character_from_pack(cdata, item.get("lore", []))
            installed_chars.append(saved)

        if item_type in ("world", "group"):
            for gitem in scanned["groups"]:
                gdata = dict(gitem["group"])
                if item_type == "group":
                    gname = gdata["name"]
                    grp_matches = any(
                        p.parent.resolve() == target_norm
                        for p in world_local_dir.rglob("group.json")
                        if (_read_json_dict(p).get("name") or _read_json_dict(p).get("group", {}).get("name")) == gname
                    )
                    if not grp_matches:
                        continue
                saved_g = db.upsert_group_from_pack(
                    gdata,
                    list(gdata.get("member_names") or []),
                    gitem.get("lore", []),
                )
                if saved_g is not None:
                    installed_groups.append(saved_g)

        return {
            "ok": True,
            "world": world_name,
            "item_type": item_type,
            "item_path": item_path,
            "installed_characters": [
                {"id": c["id"], "name": c["name"]} for c in installed_chars
            ],
            "installed_groups": [
                {"id": g["id"], "name": g["name"]} for g in installed_groups
            ],
        }

    def list_installed(self) -> list[dict[str, Any]]:
        if not self.worlds_dir.is_dir():
            return []
        scanned = scan_worlds_root(self.worlds_dir)
        return scanned["worlds"]

    def rescan_local_worlds(self, db: Database) -> dict[str, Any]:
        if not self.worlds_dir.is_dir():
            return {"ok": True, "worlds": [], "characters_count": 0, "groups_count": 0}
        scanned = scan_worlds_root(self.worlds_dir)
        register_world_social_data(scanned["social"])
        chars_imported = 0
        groups_imported = 0
        for item in scanned["characters"]:
            db.upsert_character_from_pack(item["character"], item.get("lore", []))
            chars_imported += 1
        for gitem in scanned["groups"]:
            gdata = dict(gitem["group"])
            if db.upsert_group_from_pack(
                gdata, list(gdata.get("member_names") or []), gitem.get("lore", [])
            ):
                groups_imported += 1
        return {
            "ok": True,
            "worlds": scanned["worlds"],
            "characters_count": chars_imported,
            "groups_count": groups_imported,
        }
