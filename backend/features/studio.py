"""Character studio: drafts, test chats, and World Packs as ZIP files in both directions."""

from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.archive import ArchiveError, add_tree, extract_zip, receive_upload
from backend.chat_engine import _ThoughtFilter, _parse_group_speaker_line, _sanitize_bubble
from backend.database import Database, utc_or_local_iso
from backend.features import FeatureContext
from backend.features.backup import _attachment_headers, _file_stem
from backend.generation_queue import PRIORITY_MANUAL, GenerationQueueCancelled
from backend.llm_client import format_llm_error
from backend.prompt_builder import build_chat_messages
from backend.schedule import evaluate_schedule, resolve_now
from backend.social_network import (
    CLOSE_RELATIONS,
    CROSS_CHAR_CONSULT_SEEDS,
    SPEAKER_SPECIFIC_ALIASES,
    register_world_social_data,
)
from backend.studio import (
    DEFAULT_USER_NAME,
    MEMORY_CATEGORY,
    SCHEMA,
    clean_project,
    count_memories,
    find_problems,
    folder_name,
    project_from_pack,
    write_pack,
)
from backend.world_loader import _read_json_dict, scan_worlds_root

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_EXTRACTED_BYTES = 300 * 1024 * 1024
MAX_FILES = 3000
MAX_PROJECT_BYTES = 60 * 1024 * 1024
_PACK_SUFFIXES = {".json", ".md", ".txt", ".png", ".jpg", ".jpeg", ".webp"}
_PREVIEW_HISTORY = 30


class NewProject(BaseModel):
    character_ids: list[int] = Field(default_factory=list, max_length=300)


class SaveProject(BaseModel):
    revision: int
    data: dict[str, Any]


class PreviewTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)
    speaker: str = Field(default="", max_length=200)


class PreviewRequest(BaseModel):
    data: dict[str, Any]
    target: str
    history: list[PreviewTurn] = Field(max_length=200)


# ----------------------------------------------------------------------
# Drafts
# ----------------------------------------------------------------------
class ProjectStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list(self) -> list[dict[str, Any]]:
        with self.db._lock, self.db._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, updated_at, json_array_length(data_json, '$.characters') AS people "
                "FROM studio_projects ORDER BY updated_at DESC, id DESC"
            ).fetchall()
        return [
            {"id": r["id"], "name": r["name"], "updated_at": r["updated_at"], "characters": r["people"] or 0}
            for r in rows
        ]

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_or_local_iso()
        with self.db._lock, self.db._connect() as conn:
            cur = conn.execute(
                "INSERT INTO studio_projects (name, data_json, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (data["world"]["name"], json.dumps(data, ensure_ascii=False), now, now),
            )
            pid = int(cur.lastrowid)
        return self.get(pid)

    def get(self, project_id: int) -> dict[str, Any]:
        with self.db._lock, self.db._connect() as conn:
            row = conn.execute("SELECT * FROM studio_projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="この下書きは削除されています。")
        return {
            "id": row["id"],
            "revision": row["revision"],
            "updated_at": row["updated_at"],
            "data": clean_project(json.loads(row["data_json"])),
        }

    def save(self, project_id: int, revision: int, data: dict[str, Any]) -> int:
        body = json.dumps(data, ensure_ascii=False)
        if len(body) > MAX_PROJECT_BYTES:
            raise HTTPException(status_code=413, detail="下書きが大きすぎます。画像を小さくしてください。")
        with self.db._lock, self.db._connect() as conn:
            cur = conn.execute(
                "UPDATE studio_projects SET name = ?, data_json = ?, updated_at = ?, revision = revision + 1 "
                "WHERE id = ? AND revision = ?",
                (data["world"]["name"], body, utc_or_local_iso(), project_id, revision),
            )
        if not cur.rowcount:
            self.get(project_id)  # 404 if it is gone
            raise HTTPException(
                status_code=409, detail="別の画面でこの下書きが変更されました。開き直してください。"
            )
        return revision + 1

    def delete(self, project_id: int) -> None:
        with self.db._lock, self.db._connect() as conn:
            conn.execute("DELETE FROM studio_projects WHERE id = ?", (project_id,))


def project_from_installed(db: Database, character_ids: list[int]) -> dict[str, Any]:
    everyone = {c["id"]: c for c in db.list_characters()}
    chosen = [everyone[i] for i in dict.fromkeys(character_ids) if i in everyone]
    groups = [c for c in chosen if c["is_group"]]
    wanted = [c["id"] for c in chosen if not c["is_group"]] + [m for g in groups for m in g["member_ids"]]
    people = [everyone[i] for i in dict.fromkeys(wanted) if i in everyone]
    names = {i: c["name"] for i, c in everyone.items()}
    user_name = next((c["user_name"] for c in people if c["user_name"] != DEFAULT_USER_NAME), "")
    return project_from_pack(
        {"name": next((c["source_world"] for c in chosen if c["source_world"]), ""), "default_user_name": user_name},
        [{"character": c, "lore": db.list_lore(c["id"])} for c in people],
        [
            {
                "group": {**g, "member_names": [names[m] for m in g["member_ids"] if m in names]},
                "lore": db.list_lore(g["id"]),
            }
            for g in groups
        ],
        {
            "close_relations": CLOSE_RELATIONS,
            "speaker_aliases": SPEAKER_SPECIFIC_ALIASES,
            "consult_seeds": CROSS_CHAR_CONSULT_SEEDS,
        },
    )


# ----------------------------------------------------------------------
# Adding a pack folder to the chats
# ----------------------------------------------------------------------
def _named(path: Path, key: str) -> str:
    data = _read_json_dict(path)
    inner = data.get(key) if isinstance(data.get(key), dict) else {}
    return str(data.get("name") or inner.get("name") or "")


def describe_pack(db: Database, scanned: dict[str, Any]) -> dict[str, Any]:
    existing = {(c["is_group"], c["name"]) for c in db.list_characters()}
    return {
        "worlds": [w["name"] for w in scanned["worlds"]],
        "characters": [
            {"name": i["character"]["name"], "exists": (False, i["character"]["name"]) in existing}
            for i in scanned["characters"]
        ],
        "groups": [
            {"name": i["group"]["name"], "exists": (True, i["group"]["name"]) in existing}
            for i in scanned["groups"]
        ],
    }


def _copy_world(source: Path, worlds_dir: Path) -> None:
    """Keep the pack below ``worlds/``: relations are read from there at every start."""
    meta = _read_json_dict(source / "world.json")
    name = str(meta.get("name") or source.name).strip()
    dest = next(
        (p.parent for p in sorted(worlds_dir.rglob("world.json")) if _named(p, "world") == name), None
    )
    if dest is None:
        language = str(meta.get("language") or "").upper()
        parent = worlds_dir / (language if re.fullmatch(r"[A-Z]{2,3}", language) else "JA")
        used = {p.name.lower() for p in parent.iterdir()} if parent.is_dir() else set()
        dest = parent / folder_name(name, used)
    files = [p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in _PACK_SUFFIXES]
    # The same character in another folder is its older version; a rescan would bring it back.
    for filename, key in (("profile.json", "character"), ("group.json", "group")):
        incoming = {_named(p, key): p.relative_to(source) for p in files if p.name == filename}
        for old in list(dest.rglob(filename)):
            if incoming.get(_named(old, key), old.relative_to(dest)) != old.relative_to(dest):
                old.unlink()
    for path in files:
        target = dest / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def _update_lore(db: Database, character_id: int, entries: list[dict[str, Any]]) -> None:
    """Bring entries with the same title up to date and add new ones. Nothing is removed."""
    current = {(e["title"], e["rag_type"]): e for e in db.list_lore(character_id)}
    for entry in entries:
        old = current.get((entry["title"].strip(), entry["rag_type"]))
        if old is None:
            db.create_lore({**entry, "character_id": character_id})
        elif any(old[k] != entry[k] for k in ("category", "keywords", "content", "priority", "always_include")):
            db.update_lore(old["id"], {k: v for k, v in entry.items() if k != "enabled"})


def install_pack(db: Database, worlds_dir: Path, root: Path, *, exact_members: bool = False) -> dict[str, Any]:
    """Add or update everything below ``root``. What the user set for a chat stays as it is.

    Groups that exist keep the members they have, unless ``exact_members`` is set.
    """
    scanned = scan_worlds_root(root)
    known = {(c["is_group"], c["name"]): c for c in db.list_characters()}
    installed: dict[str, list[str]] = {"characters": [], "groups": [], "skipped_groups": []}
    ids: dict[str, int] = {}

    def prepare(item: dict[str, Any], key: str) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
        data = dict(item[key])
        if not str(data.get("avatar_image") or "").startswith("data:image/"):
            data["avatar_image"] = ""  # a web address would tell its owner when the app is opened
        old = known.get((key == "group", str(data["name"]).strip()))
        if old:
            data["user_name"] = data.get("user_name") or old["user_name"]
            for flag in ("is_favorite", "is_muted", "proactive_enabled"):
                data[flag] = old[flag]
        return data, old

    for item in scanned["characters"]:
        data, old = prepare(item, "character")
        saved = db.upsert_character_from_pack(data, [] if old else item["lore"])
        if old:
            _update_lore(db, saved["id"], item["lore"])
        ids[saved["name"]] = saved["id"]
        installed["characters"].append(saved["name"])
    for item in scanned["groups"]:
        data, old = prepare(item, "group")
        saved = db.upsert_group_from_pack(data, list(data.get("member_names") or []), item["lore"])
        if saved is None:
            installed["skipped_groups"].append(data["name"])
            continue
        if old:
            fields = ("avatar_text", "avatar_color", "relationship_stage", "current_mood", "current_scenario")
            lists = ("example_dialogues", "topic_seeds")
            changes = {k: data[k] for k in (*fields, *lists) if data.get(k)}
            if exact_members:
                changes["member_ids"] = [ids[n] for n in data["member_names"]]
            db.update_character(saved["id"], changes)
            _update_lore(db, saved["id"], item["lore"])
        installed["groups"].append(saved["name"])
    worlds_dir.mkdir(parents=True, exist_ok=True)
    for world in scanned["worlds"]:
        _copy_world(root / world["path"], worlds_dir)
    register_world_social_data(scanned["social"])
    return installed


# ----------------------------------------------------------------------
# Test chat
# ----------------------------------------------------------------------
class PreviewYielded(Exception):
    """A real conversation needs the model."""


async def preview_reply(ctx: FeatureContext, req: PreviewRequest) -> list[dict[str, str]]:
    """Answer as the draft would. Nothing is stored and no other talk is read."""
    project = clean_project(req.data)
    people = {p["id"]: p for p in project["characters"] + project["groups"]}
    target = people.get(req.target)
    if target is None or not target["name"].strip():
        raise HTTPException(status_code=422, detail="名前の入ったキャラかグループを選んでください。")

    next_id = iter(range(1, 1_000_000))

    def lore(entries: list[dict[str, Any]], kind: str, owner: str = "") -> list[dict[str, Any]]:
        extra = {"_owner_name": owner} if owner else {}
        return [
            {**e, "id": next(next_id), "enabled": True, "rag_type": kind, "embedding": None, **extra}
            for e in entries
            if e["title"].strip() and e["content"].strip()
        ]

    user_name = project["world"]["default_user_name"].strip() or DEFAULT_USER_NAME
    entries = lore(target["lore"], "character_rag") + lore(project["data_rag"], "data_rag")
    members: list[dict[str, Any]] = []
    if "members" in target:
        members = [people[m] for m in target["members"] if people[m]["name"].strip()]
        if len(members) < 2:
            raise HTTPException(status_code=422, detail="グループのメンバーを2人以上選んでください。")
        for m in members:
            entries += lore(m["lore"], "character_rag", m["name"])
    now = utc_or_local_iso()
    history = [
        {
            "id": n,
            "role": t.role,
            "content": t.text,
            "sender_name": t.speaker,
            "created_at": now,
            "metadata": {},
        }
        for n, t in enumerate(req.history[-_PREVIEW_HISTORY:], 1)
    ]
    engine = ctx.engine
    settings = {**ctx.db.get_settings(), "attachments_enabled": False, "stamps_enabled": False, "rag_use_embeddings": False}
    if members:
        settings["max_tokens"] = max(int(settings.get("max_tokens", 256)), 512)
    await engine.llm_client.detect_n_ctx(settings)
    messages, _, _ = await build_chat_messages(
        character={**target, "user_name": user_name, "is_group": bool(members)},
        history=history,
        lore_entries=entries,
        schedule_ctx=evaluate_schedule(resolve_now(settings.get("debug_time_override", "")), ctx.db.get_schedules()),
        settings=settings,
        group_members=members or None,
    )

    text = ""
    async with engine.generation_queue.slot(character_id=0, kind="studio_preview", priority=PRIORITY_MANUAL):
        thoughts = _ThoughtFilter()
        async for chunk in engine.llm_client.stream_chat_completions(messages, settings):
            if engine.is_paused or engine.generation_queue.has_user_work():
                raise PreviewYielded
            text += thoughts.feed(chunk)
        text += thoughts.flush()

    lines = []
    speaker = members[0] if members else target
    for raw in text.replace("\\n", "\n").split("\n"):
        line = _sanitize_bubble(raw)
        if line and members:
            speaker, line = _parse_group_speaker_line(line, members, speaker, user_name=user_name)
        if line:
            lines.append({"speaker": speaker["name"], "text": line})
    return lines


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
def build_router(ctx: FeatureContext) -> APIRouter:
    router = APIRouter()
    db = ctx.db
    store = ProjectStore(db)
    worlds_dir = ctx.world_store.worlds_dir

    def ready_project(project_id: int) -> dict[str, Any]:
        project = store.get(project_id)["data"]
        problems = find_problems(project)
        if problems:
            raise HTTPException(status_code=422, detail="\n".join(problems))
        return project

    async def with_pack(request: Request, action: Callable[[Path], Any]) -> Any:
        """Run ``action`` on the folder of an uploaded World Pack ZIP."""
        path = await receive_upload(request, MAX_UPLOAD_BYTES)

        def work() -> Any:
            with tempfile.TemporaryDirectory(prefix="orcatalk-pack-") as tmp:
                root = Path(tmp)
                extract_zip(path, root, max_files=MAX_FILES, max_bytes=MAX_EXTRACTED_BYTES)
                if not next(root.rglob("world.json"), None):
                    raise ArchiveError("ワールドのZIPではありません（world.json がありません）。")
                return action(root)

        try:
            return await asyncio.to_thread(work)
        except ArchiveError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            path.unlink(missing_ok=True)

    async def announce(installed: dict[str, Any]) -> dict[str, Any]:
        await ctx.ws_manager.broadcast({"type": "characters_updated"})
        return installed

    @router.get("/api/studio/schema")
    def get_schema() -> dict[str, Any]:
        return {"fields": SCHEMA, "memory_category": MEMORY_CATEGORY}

    @router.get("/api/studio/projects")
    def list_projects() -> dict[str, Any]:
        return {"projects": store.list()}

    @router.post("/api/studio/projects")
    def create_project(req: NewProject) -> dict[str, Any]:
        if req.character_ids:
            return store.create(project_from_installed(db, req.character_ids))
        return store.create(clean_project({"characters": [{}]}))

    @router.get("/api/studio/projects/{project_id}")
    def get_project(project_id: int) -> dict[str, Any]:
        return store.get(project_id)

    @router.put("/api/studio/projects/{project_id}")
    def save_project(project_id: int, req: SaveProject) -> dict[str, Any]:
        return {"revision": store.save(project_id, req.revision, clean_project(req.data))}

    @router.delete("/api/studio/projects/{project_id}")
    def delete_project(project_id: int) -> dict[str, Any]:
        store.delete(project_id)
        return {"ok": True}

    @router.get("/api/studio/projects/{project_id}/check")
    def check_project(project_id: int) -> dict[str, Any]:
        project = store.get(project_id)["data"]
        existing = {(c["is_group"], c["name"]) for c in db.list_characters()}
        people = [(False, c) for c in project["characters"]] + [(True, g) for g in project["groups"]]
        return {
            "problems": find_problems(project),
            "memories": count_memories(project),
            "user_name": project["world"]["default_user_name"].strip(),
            "overwrites": [p["name"].strip() for kind, p in people if (kind, p["name"].strip()) in existing],
        }

    @router.get("/api/studio/projects/{project_id}/export")
    def export_project(
        project_id: int, memories: bool = Query(default=False), user_name: bool = Query(default=False)
    ) -> Response:
        project = ready_project(project_id)
        buf = io.BytesIO()
        with tempfile.TemporaryDirectory(prefix="orcatalk-pack-") as tmp:
            write_pack(project, Path(tmp), memories=memories, user_name=user_name)
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                add_tree(zf, Path(tmp), "")
        name = f"{_file_stem(project['world']['name'])}-{datetime.now():%Y%m%d}.zip"
        return Response(buf.getvalue(), media_type="application/zip", headers=_attachment_headers(name))

    @router.post("/api/studio/projects/{project_id}/install")
    async def install_project(project_id: int) -> dict[str, Any]:
        def work() -> dict[str, Any]:
            project = ready_project(project_id)
            with tempfile.TemporaryDirectory(prefix="orcatalk-pack-") as tmp:
                write_pack(project, Path(tmp), memories=True, user_name=True)
                return install_pack(db, worlds_dir, Path(tmp), exact_members=True)

        return await announce(await asyncio.to_thread(work))

    @router.post("/api/studio/preview")
    async def preview(req: PreviewRequest) -> dict[str, Any]:
        busy = HTTPException(
            status_code=409, detail="いまは本物の会話の返信を優先しています。少し待ってからもう一度送ってください。"
        )
        try:
            return {"lines": await preview_reply(ctx, req)}
        except HTTPException:
            raise
        except (PreviewYielded, GenerationQueueCancelled) as exc:
            raise busy from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AIにつながりませんでした: {format_llm_error(exc)}") from exc

    @router.post("/api/studio/import/inspect")
    async def inspect_pack(request: Request) -> dict[str, Any]:
        return await with_pack(request, lambda root: describe_pack(db, scan_worlds_root(root)))

    @router.post("/api/studio/import/install")
    async def import_pack(request: Request) -> dict[str, Any]:
        return await announce(await with_pack(request, lambda root: install_pack(db, worlds_dir, root)))

    @router.post("/api/studio/import/draft")
    async def import_draft(request: Request) -> dict[str, Any]:
        def work(root: Path) -> dict[str, Any]:
            scanned = scan_worlds_root(root)
            meta = _read_json_dict(root / scanned["worlds"][0]["path"] / "world.json")
            return store.create(
                project_from_pack(meta, scanned["characters"], scanned["groups"], scanned["social"])
            )

        return await with_pack(request, work)

    return router
