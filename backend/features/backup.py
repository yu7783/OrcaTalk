"""Full backup and restore, plus readable exports of single chats."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import io
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from backend.archive import ArchiveError, add_file, add_tree, extract_zip, receive_upload, remove_tree
from backend.attachments import AttachmentStore
from backend.config import DEFAULT_SETTINGS
from backend.database import Database, _coerce_setting
from backend.features import FeatureContext
from backend.social_network import register_world_social_data
from backend.stamps import USER_REACTOR, stamp_of, stamp_path, stamp_text
from backend.world_loader import scan_worlds_root

FORMAT = "orcatalk-backup"
FORMAT_VERSION = 1
MAX_UPLOAD_BYTES = 1 << 30
MAX_EXTRACTED_BYTES = 2 << 30
MAX_FILES = 50_000
KEPT_SAFETY_COPIES = 3

SECRET_SETTINGS = ("llm_api_key", "cloudflare_tunnel_token")
# Settings that belong to this PC. A foreign backup must not be able to turn off
# authentication, or to point the API key that stays here at another server.
LOCAL_SETTINGS = (*SECRET_SETTINGS, "llm_base_url", "require_auth_remote", "remote_public_url")
# Would restart the talkative boost of the day the backup was made
_TRANSIENT_SETTINGS = ("boost_until", "boost_character_id")
_LOCAL_TABLES = ("paired_devices",)

_restore_lock = threading.Lock()


# ----------------------------------------------------------------------
# Backup
# ----------------------------------------------------------------------
def _write_clean_copy(db: Database, dest: Path) -> dict[str, int]:
    """Copy the live database without credentials. Returns the row counts shown to the user."""
    src = sqlite3.connect(str(db.db_path))
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        with dst:
            dst.executemany("DELETE FROM settings WHERE key = ?", [(k,) for k in SECRET_SETTINGS])
            for table in _LOCAL_TABLES:
                dst.execute(f"DELETE FROM {table}")
        dst.execute("PRAGMA journal_mode=DELETE")
        # Deleted values stay readable in free pages until the file is rebuilt.
        dst.execute("VACUUM")
        return _counts(dst)
    finally:
        dst.close()
        src.close()


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    def one(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])

    return {
        "characters": one("SELECT COUNT(*) FROM characters WHERE is_group = 0"),
        "groups": one("SELECT COUNT(*) FROM characters WHERE is_group = 1"),
        "messages": one("SELECT COUNT(*) FROM messages"),
        "lore": one("SELECT COUNT(*) FROM lore_entries"),
        "attachments": one("SELECT COUNT(*) FROM attachments"),
    }


def create_backup(db: Database, worlds_dir: Path, dest: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="orcatalk-") as tmp:
        db_copy = Path(tmp) / "orcatalk.db"
        counts = _write_clean_copy(db, db_copy)
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
            sums = {"orcatalk.db": add_file(zf, db_copy, "orcatalk.db")}
            sums |= add_tree(zf, db.db_path.parent / "attachments", "attachments")
            sums |= add_tree(zf, worlds_dir, "worlds")
            manifest = {
                "format": FORMAT,
                "format_version": FORMAT_VERSION,
                "created_at": datetime.now().replace(microsecond=0).isoformat(),
                "counts": counts,
                "files": sums,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


# ----------------------------------------------------------------------
# Restore
# ----------------------------------------------------------------------
def read_manifest(zip_path: Path) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            info = zf.getinfo("manifest.json")
            if info.file_size > 32 << 20:
                raise ArchiveError("バックアップの情報が大きすぎます。")
            manifest = json.loads(zf.read(info))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        if isinstance(exc, ArchiveError):
            raise
        raise ArchiveError("OrcaTalkのバックアップファイルではありません。") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ArchiveError("OrcaTalkのバックアップファイルではありません。")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ArchiveError(
            "このバックアップは別の版のOrcaTalkで作られています。OrcaTalkを更新してから試してください。"
        )
    files = manifest.get("files")
    if not isinstance(files, dict) or "orcatalk.db" not in files:
        raise ArchiveError("バックアップにデータベースが含まれていません。")
    return manifest


def _extract_backup(zip_path: Path, dest: Path) -> dict[str, Any]:
    manifest = read_manifest(zip_path)
    # The manifest cannot list its own checksum, so it is checked by content above.
    with zipfile.ZipFile(zip_path) as zf:
        checksums = {**manifest["files"], "manifest.json": _sha256(zf.read("manifest.json"))}
    extract_zip(
        zip_path, dest, max_files=MAX_FILES, max_bytes=MAX_EXTRACTED_BYTES, checksums=checksums
    )
    return manifest


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# table -> column -> JSON type the app expects
_JSON_COLUMNS = {
    "characters": {"example_dialogues_json": "array", "topic_seeds_json": "array", "member_ids_json": "array"},
    "messages": {"metadata_json": "object"},
    "social_events": {"detail_json": "object"},
    "schedules": {"slots_json": "array"},
    "studio_projects": {"data_json": "object"},
}
_EMPTY_JSON = {"array": "[]", "object": "{}"}


def _build_staged_db(uploaded: Path, staged_path: Path, live: Database) -> Database:
    """Copy rows from an untrusted database file into a fresh one with the current schema.

    Only known tables and columns are taken over, so triggers, views or older schemas in
    the file cannot reach the live database.
    """
    staged = Database(staged_path)
    conn = sqlite3.connect(str(staged_path))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("ATTACH DATABASE ? AS up", (str(uploaded),))
        if conn.execute("PRAGMA up.quick_check").fetchone()[0] != "ok":
            raise ArchiveError("バックアップのデータベースが壊れています。")

        def tables(schema: str) -> set[str]:
            return {
                r["name"]
                for r in conn.execute(
                    f"SELECT name FROM {schema}.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                )
            }

        def columns(schema: str, table: str) -> list[str]:
            return [r["name"] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]

        uploaded_tables = tables("up")
        if not {"characters", "messages", "settings"} <= uploaded_tables:
            raise ArchiveError("バックアップのデータベースにOrcaTalkのデータがありません。")

        with conn:
            for table in sorted(tables("main")):
                conn.execute(f'DELETE FROM main."{table}"')
                if table in _LOCAL_TABLES or table not in uploaded_tables:
                    continue
                source_columns = set(columns("up", table))
                shared = ", ".join(f'"{c}"' for c in columns("main", table) if c in source_columns)
                conn.execute(f'INSERT INTO main."{table}" ({shared}) SELECT {shared} FROM up."{table}"')
                for col, kind in _JSON_COLUMNS.get(table, {}).items():
                    conn.execute(
                        f'UPDATE main."{table}" SET "{col}" = ? WHERE COALESCE("{col}", \'\') = \'\'',
                        (_EMPTY_JSON[kind],),
                    )
                    if conn.execute(
                        f'SELECT 1 FROM main."{table}" WHERE '
                        f'CASE WHEN json_valid("{col}") THEN json_type("{col}") != ? ELSE 1 END LIMIT 1',
                        (kind,),
                    ).fetchone():
                        raise ArchiveError("バックアップのデータベースに読めないデータがあります。")
            # A cache that is rebuilt on demand
            conn.execute(
                "UPDATE main.lore_entries SET embedding_json = NULL WHERE NOT json_valid(embedding_json)"
            )
            # Rows left behind by versions that did not enforce foreign keys yet
            for row in conn.execute("PRAGMA main.foreign_key_check").fetchall():
                conn.execute(f'DELETE FROM main."{row["table"]}" WHERE rowid = ?', (row["rowid"],))
            if not conn.execute("SELECT 1 FROM main.characters WHERE is_group = 0 LIMIT 1").fetchone():
                raise ArchiveError("バックアップにキャラクターが入っていません。")

            for row in conn.execute("SELECT key, value_json FROM main.settings").fetchall():
                key, value = row["key"], json.loads(row["value_json"])
                if key in LOCAL_SETTINGS or key in _TRANSIENT_SETTINGS or not _coerce_setting(key, value)[0]:
                    conn.execute("DELETE FROM main.settings WHERE key = ?", (key,))
            current = live.get_settings()
            conn.executemany(
                "INSERT INTO main.settings (key, value_json) VALUES (?, ?)",
                [(k, json.dumps(current[k], ensure_ascii=False)) for k in LOCAL_SETTINGS]
                + [(k, json.dumps(DEFAULT_SETTINGS[k])) for k in _TRANSIENT_SETTINGS],
            )
            with live._lock, live._connect() as live_conn:
                for table in _LOCAL_TABLES:
                    rows = [tuple(r) for r in live_conn.execute(f"SELECT * FROM {table}").fetchall()]
                    if rows:
                        marks = ", ".join("?" for _ in rows[0])
                        conn.executemany(f'INSERT INTO main."{table}" VALUES ({marks})', rows)
        conn.execute("DETACH DATABASE up")
    except sqlite3.DatabaseError as exc:
        raise ArchiveError("バックアップのデータベースを読み込めませんでした。") from exc
    finally:
        conn.close()

    staged.init_db()  # fills in settings and schedules the backup did not have yet
    try:
        # Everything the app reads at startup has to work before it may go live.
        staged.get_schedules()
        for char in staged.list_character_summaries({}):
            staged.get_messages(int(char["id"]), limit=1)
        staged.get_active_character()
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ArchiveError("バックアップのデータベースに読めないデータがあります。") from exc
    return staged


def _swap_dir(target: Path, replacement: Path, parked: Path) -> None:
    """Put ``replacement`` at ``target``, keeping the previous folder at ``parked``."""
    if target.exists():
        target.rename(parked)
    try:
        replacement.rename(target)
    except OSError:
        if parked.exists():
            parked.rename(target)
        raise


def restore_backup(db: Database, worlds_dir: Path, zip_path: Path) -> dict[str, Any]:
    """Replace all data with the backup's. On any failure the current data stays as it was."""
    data_dir = db.db_path.parent
    attachments_dir = data_dir / "attachments"
    # Work next to the final location: renaming only works within one file system.
    work = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir))
    worlds_dir.parent.mkdir(parents=True, exist_ok=True)
    worlds_work = Path(tempfile.mkdtemp(prefix=".restore-", dir=worlds_dir.parent))
    try:
        unpacked = work / "unpacked"
        unpacked.mkdir()
        manifest = _extract_backup(zip_path, unpacked)
        staged = _build_staged_db(unpacked / "orcatalk.db", work / "staged.db", db)

        new_attachments = unpacked / "attachments"
        new_attachments.mkdir(exist_ok=True)
        swaps = [(attachments_dir, new_attachments, work / "old-attachments")]
        if (unpacked / "worlds").is_dir():
            # World files are added to the installed ones; a pack that is only here is kept.
            new_worlds = worlds_work / "new"
            if worlds_dir.is_dir():
                shutil.copytree(worlds_dir, new_worlds)
            shutil.copytree(unpacked / "worlds", new_worlds, dirs_exist_ok=True)
            swaps.append((worlds_dir, new_worlds, worlds_work / "old"))

        safety_copy = _save_safety_copy(db, worlds_dir)

        with db._lock:
            swapped: list[tuple[Path, Path]] = []
            try:
                for target, new, old in swaps:
                    _swap_dir(target, new, old)
                    swapped.append((target, old))
                source = sqlite3.connect(str(staged.db_path))
                live = sqlite3.connect(str(db.db_path), timeout=30)
                try:
                    source.backup(live)  # one transaction: all or nothing
                finally:
                    live.close()
                    source.close()
            except BaseException:
                for target, old in reversed(swapped):
                    remove_tree(target)
                    if old.exists():
                        old.rename(target)
                raise
        return {"counts": manifest["counts"], "safety_copy": safety_copy.name}
    finally:
        remove_tree(work)
        remove_tree(worlds_work)


def _save_safety_copy(db: Database, worlds_dir: Path) -> Path:
    folder = db.db_path.parent / "backups"
    folder.mkdir(exist_ok=True)
    dest = folder / f"before-restore-{datetime.now():%Y%m%d-%H%M%S-%f}.zip"
    try:
        create_backup(db, worlds_dir, dest)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    for old in sorted(folder.glob("before-restore-*.zip"))[:-KEPT_SAFETY_COPIES]:
        old.unlink(missing_ok=True)
    return dest


# ----------------------------------------------------------------------
# Readable export
# ----------------------------------------------------------------------
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}")
_IMAGE_RE = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+")
_EXPORT_CSS = """
*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#1e293b;
font-family:-apple-system,"Hiragino Sans","Yu Gothic UI",Meiryo,sans-serif;line-height:1.6}
header{background:#17748a;color:#fff;padding:18px 20px}h1{font-size:19px;margin:0}
header p{margin:4px 0 0;font-size:12px}main{max-width:760px;margin:auto;padding:16px}
.day{text-align:center;color:#475569;font-size:12px;font-weight:700;margin:22px 0 10px}
.m{display:flex;gap:9px;margin:7px 0}.m.u{justify-content:flex-end}
.a{flex:none;width:36px;height:36px;border-radius:50%;background-size:cover;color:#fff;
text-align:center;line-height:36px;font-weight:700}.c{max-width:76%}.n{font-size:12px;color:#475569}
.b{padding:9px 13px;border-radius:15px;background:#fff;white-space:pre-wrap;overflow-wrap:anywhere}
.u .b{background:#1d4567;color:#fff}time{font-size:11px;color:#475569}.u time{display:block;text-align:right}
.b.s{padding:0;background:none}.s img{display:block;width:132px;height:132px}.r{font-size:12px;color:#475569}
.u .r{text-align:right}details{margin-top:6px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12.5px}
"""


def _speaker(msg: dict[str, Any], char: dict[str, Any]) -> str:
    if msg["role"] == "user":
        return str(char.get("user_name") or "あなた")
    return str(msg.get("sender_name") or char["name"])


def _reaction_texts(msg: dict[str, Any], char: dict[str, Any]) -> list[str]:
    user = str(char.get("user_name") or "あなた")
    return [
        f"{r['emoji']} {user if r['reactor_id'] == USER_REACTOR else r['name'] or '？'}"
        for r in msg.get("reactions") or []
    ]


def _attachment_text(msg: dict[str, Any], db: Database, store: AttachmentStore) -> Optional[tuple[str, str]]:
    att = (msg.get("metadata") or {}).get("attachment")
    if not isinstance(att, dict) or not att.get("id"):
        return None
    rec = db.get_attachment(str(att["id"]))
    text = store.read_text(rec["stored_name"]) if rec else None
    return str(att.get("filename") or "file"), text or ""


def export_chat(db: Database, store: AttachmentStore, char: dict[str, Any], fmt: str) -> str:
    messages = db.get_messages(int(char["id"]), limit=-1)
    exported_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    if fmt == "txt":
        lines = [f"{char['name']} とのトーク", f"書き出し日時: {exported_at}"]
        day = ""
        for m in messages:
            if m["created_at"][:10] != day:
                day = m["created_at"][:10]
                lines += ["", f"--- {day} ---"]
            lines.append(f"{m['created_at'][11:16]}\t{_speaker(m, char)}\t{m['content']}")
            att = _attachment_text(m, db, store)
            if att:
                lines += [f"[添付] {att[0]}", att[1]]
            lines += [f"\t\t{text}" for text in _reaction_texts(m, char)]
        return "\n".join(lines) + "\n"

    esc = html.escape
    avatars: dict[str, str] = {}  # one CSS class per speaker, so each picture is stored once
    rules: list[str] = []

    def avatar(m: dict[str, Any]) -> str:
        key = _speaker(m, char)
        source = (
            {k: m.get(f"sender_{k}") for k in ("avatar_image", "avatar_color", "avatar_text")}
            if m.get("sender_name")
            else char
        )
        if key not in avatars:
            cls = f"a{len(avatars)}"
            color = str(source.get("avatar_color") or "")
            image = str(source.get("avatar_image") or "")
            rule = f"background-color:{color if _COLOR_RE.fullmatch(color) else '#2391a6'}"
            if _IMAGE_RE.fullmatch(image):
                rule += f";background-image:url({image});font-size:0"
            rules.append(f".{cls}{{{rule}}}")
            avatars[key] = cls
        return f'<div class="a {avatars[key]}">{esc(str(source.get("avatar_text") or key[:1]))}</div>'

    @cache
    def stamp_image(stamp_id: str) -> str:
        data = base64.b64encode(stamp_path(stamp_id).read_bytes()).decode("ascii")
        return f'<img src="data:image/svg+xml;base64,{data}" alt="{esc(stamp_text(stamp_id))}">'

    out: list[str] = []
    day = ""
    for m in messages:
        if m["created_at"][:10] != day:
            day = m["created_at"][:10]
            out.append(f'<div class="day">{esc(day)}</div>')
        user = m["role"] == "user"
        stamp = stamp_of(m)
        body = stamp_image(stamp) if stamp else esc(m["content"])
        att = _attachment_text(m, db, store)
        if att:
            body += f"<details><summary>{esc(att[0])}</summary><pre>{esc(att[1])}</pre></details>"
        name = "" if user else f'<div class="n">{esc(_speaker(m, char))}</div>'
        out.append(
            f'<div class="m{" u" if user else ""}">{"" if user else avatar(m)}<div class="c">{name}'
            f'<div class="b{" s" if stamp else ""}">{body}</div>'
            + "".join(f'<div class="r">{esc(text)}</div>' for text in _reaction_texts(m, char))
            + f'<time>{esc(m["created_at"][11:16])}</time></div></div>'
        )
    title = esc(f"{char['name']} とのトーク")
    return (
        '<!DOCTYPE html>\n<html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
        "style-src 'unsafe-inline'; img-src data:\">"
        f"<title>{title}</title><style>{_EXPORT_CSS}{''.join(rules)}</style></head><body>"
        f"<header><h1>{title}</h1><p>書き出し日時: {exported_at} / {len(messages)}件</p></header>"
        f"<main>{''.join(out)}</main></body></html>\n"
    )


def _file_stem(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")[:60] or "talk"


def _attachment_headers(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"}


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------
def build_router(ctx: FeatureContext) -> APIRouter:
    router = APIRouter()
    db, engine = ctx.db, ctx.engine
    worlds_dir = ctx.world_store.worlds_dir

    @router.post("/api/backup")
    async def post_backup() -> FileResponse:
        fd = tempfile.NamedTemporaryFile(prefix="orcatalk-", suffix=".zip", delete=False)
        fd.close()
        path = Path(fd.name)
        try:
            await asyncio.to_thread(create_backup, db, worlds_dir, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        name = f"OrcaTalk-backup-{datetime.now():%Y%m%d-%H%M}.zip"
        return FileResponse(
            path,
            media_type="application/zip",
            # "identity" stops GZipMiddleware from compressing the archive a second time
            headers={**_attachment_headers(name), "Content-Encoding": "identity"},
            background=BackgroundTask(path.unlink, missing_ok=True),
        )

    @router.post("/api/backup/inspect")
    async def inspect_backup(request: Request) -> dict[str, Any]:
        path = await receive_upload(request, MAX_UPLOAD_BYTES)
        try:
            manifest = await asyncio.to_thread(read_manifest, path)
        except ArchiveError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        finally:
            path.unlink(missing_ok=True)
        return {"created_at": manifest.get("created_at"), "counts": manifest.get("counts")}

    @router.post("/api/backup/restore")
    async def post_restore(request: Request) -> dict[str, Any]:
        path = await receive_upload(request, MAX_UPLOAD_BYTES)
        if not _restore_lock.acquire(blocking=False):
            path.unlink(missing_ok=True)
            raise HTTPException(status_code=409, detail="別の復元が進行中です。")
        try:
            async with engine.paused():
                result = await asyncio.to_thread(restore_backup, db, worlds_dir, path)
                register_world_social_data(scan_worlds_root(worlds_dir)["social"])
        except ArchiveError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(
                status_code=500, detail=f"復元できませんでした。データは元のままです。({exc})"
            )
        finally:
            _restore_lock.release()
            path.unlink(missing_ok=True)
        await ctx.ws_manager.close_all()  # clients reconnect and see the new data_epoch
        return {"ok": True, **result}

    @router.get("/api/export")
    async def get_export(
        character_id: Optional[int] = Query(default=None),
        format: str = Query(default="html", pattern="^(html|txt)$"),
    ) -> Response:
        store = engine.attachment_store
        media = "text/html; charset=utf-8" if format == "html" else "text/plain; charset=utf-8"
        if character_id is not None:
            char = db.get_character(character_id)
            if not char:
                raise HTTPException(status_code=404, detail="Character not found")
            text = await asyncio.to_thread(export_chat, db, store, char, format)
            return Response(
                text.encode("utf-8"),
                media_type=media,
                headers=_attachment_headers(f"{_file_stem(char['name'])}.{format}"),
            )

        def build() -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for char in db.list_characters():
                    if db.get_messages(int(char["id"]), limit=1):
                        name = f"{_file_stem(char['name'])}-{char['id']}.{format}"
                        zf.writestr(name, export_chat(db, store, char, format))
            return buf.getvalue()

        return Response(
            await asyncio.to_thread(build),
            media_type="application/zip",
            headers=_attachment_headers(f"OrcaTalk-talks-{datetime.now():%Y%m%d}.zip"),
        )

    return router
