"""Backup, restore and chat export."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.database import Database
from backend.features import backup
from backend.main import create_app

API_KEY = "sk-very-secret-0123456789"
TUNNEL_TOKEN = "tunnel-secret-0123456789"


def dump(db: Database) -> dict[str, list[tuple]]:
    with db._connect() as conn:
        tables = [
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        return {t: sorted(map(repr, map(tuple, conn.execute(f"SELECT * FROM {t}")))) for t in tables}


def rezip(data: bytes, change) -> bytes:
    """Rebuild a backup after ``change(files)``, with a manifest that matches the new content."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        files = {n: zf.read(n) for n in zf.namelist()}
    manifest = json.loads(files.pop("manifest.json"))
    change(files, manifest)
    manifest["files"] = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body)
        zf.writestr("manifest.json", json.dumps(manifest))
    return out.getvalue()


def edit_db(files: dict[str, bytes], *statements: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.db"
        path.write_bytes(files["orcatalk.db"])
        conn = sqlite3.connect(path)
        for sql in statements:
            conn.execute(sql)
        conn.commit()
        conn.close()
        files["orcatalk.db"] = path.read_bytes()


class BackupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.app, self.db, self.worlds = self._install("a")
        self.cid = self.db.get_active_character()["id"]
        self.db.update_settings(
            {"llm_api_key": API_KEY, "cloudflare_tunnel_token": TUNNEL_TOKEN, "temperature": 0.31}
        )
        self.db.add_paired_device("phone", "device-token-hash")
        self.db.add_message(self.cid, "user", "昨日の星、見た？")
        self.db.add_message(self.cid, "assistant", "見たよ！", metadata={"topic_seed": "星"})
        att = self.db.db_path.parent / "attachments"
        att.mkdir()
        (att / "att1.md").write_text("観測メモ", encoding="utf-8")
        self.db.add_attachment(
            att_id="att1", character_id=self.cid, message_id=None, filename="memo.md",
            stored_name="att1.md", mime_type="text/markdown", size_bytes=12,
        )
        (self.worlds / "JA" / "Harbor").mkdir(parents=True)
        (self.worlds / "JA" / "Harbor" / "world.json").write_text('{"name": "港"}', encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install(self, name: str):
        worlds = self.root / name / "worlds"
        db = Database(self.root / name / "data" / "test.db")
        return create_app(db_path=db.db_path, worlds_dir=worlds), db, worlds

    def _client(self, app, host: str = "127.0.0.1") -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(host, 5000)), base_url="http://localhost:8000"
        )

    async def _backup(self) -> bytes:
        async with self._client(self.app) as client:
            res = await client.post("/api/backup")
        self.assertEqual(res.status_code, 200)
        return res.content

    async def _restore(self, app, data: bytes, host: str = "127.0.0.1") -> httpx.Response:
        async with self._client(app, host) as client:
            return await client.post("/api/backup/restore", content=data)

    async def test_round_trip_on_another_pc(self) -> None:
        data = await self._backup()
        app, db, worlds = self._install("b")
        db.update_settings({"llm_api_key": "sk-b", "llm_base_url": "http://b/v1"})
        db.add_paired_device("tablet", "tablet-hash")
        async with self._client(app) as client:
            info = (await client.post("/api/backup/inspect", content=data)).json()
        self.assertEqual(info["counts"]["messages"], 2)
        res = await self._restore(app, data)
        self.assertEqual(res.status_code, 200, res.text)

        before, after = dump(self.db), dump(db)
        for table in before:
            if table not in ("settings", "paired_devices"):
                self.assertEqual(after[table], before[table], table)
        settings = db.get_settings()
        self.assertEqual(settings["temperature"], 0.31)
        self.assertEqual(settings["llm_api_key"], "sk-b")
        self.assertEqual(settings["llm_base_url"], "http://b/v1")
        self.assertEqual([d["device_name"] for d in db.list_paired_devices()], ["tablet"])
        self.assertEqual((db.db_path.parent / "attachments" / "att1.md").read_text("utf-8"), "観測メモ")
        self.assertTrue((worlds / "JA" / "Harbor" / "world.json").is_file())
        self.assertEqual(len(list((db.db_path.parent / "backups").glob("*.zip"))), 1)
        self.assertEqual(list(db.db_path.parent.glob(".restore-*")), [])

    async def test_backup_holds_no_credentials(self) -> None:
        data = await self._backup()
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                body = zf.read(name)
                for secret in (API_KEY, TUNNEL_TOKEN, "device-token-hash"):
                    self.assertNotIn(secret.encode(), body, name)

    async def test_foreign_backup_cannot_weaken_security_settings(self) -> None:
        data = rezip(
            await self._backup(),
            lambda files, _m: edit_db(
                files,
                "UPDATE settings SET value_json='false' WHERE key='require_auth_remote'",
                "UPDATE settings SET value_json='\"http://evil/v1\"' WHERE key='llm_base_url'",
                "INSERT INTO paired_devices (device_name, token_hash, created_at, last_seen_at) "
                "VALUES ('evil','evil','','')",
                "CREATE TRIGGER t AFTER INSERT ON messages BEGIN DELETE FROM lore_entries; END",
            ),
        )
        app, db, _ = self._install("b")
        self.assertEqual((await self._restore(app, data)).status_code, 200)
        self.assertTrue(db.get_settings()["require_auth_remote"])
        self.assertEqual(db.get_settings()["llm_base_url"], "http://localhost:8080/v1")
        self.assertEqual(db.list_paired_devices(), [])
        with db._connect() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'").fetchone())

    async def test_damaged_or_unsafe_archives_are_rejected(self) -> None:
        good = await self._backup()
        before = dump(self.db)

        def newer(_files, manifest):
            manifest["format_version"] = 99

        def traversal(files, _m):
            files["../../evil.txt"] = b"x"

        cases = {
            "not a zip": b"hello",
            "truncated": good[: len(good) // 2],
            "other zip": rezip(good, lambda f, m: m.update(format="x")),
            "newer format": rezip(good, newer),
            "path traversal": rezip(good, traversal),
            "no database": rezip(good, lambda f, m: f.pop("orcatalk.db")),
            "garbage database": rezip(good, lambda f, m: f.update({"orcatalk.db": b"junk" * 500})),
            "bad json": rezip(good, lambda f, m: edit_db(f, "UPDATE messages SET metadata_json='{'")),
            "wrong json type": rezip(good, lambda f, m: edit_db(f, "UPDATE messages SET metadata_json='[1]'")),
            "no characters": rezip(good, lambda f, m: edit_db(f, "DELETE FROM characters")),
        }
        for label, data in cases.items():
            res = await self._restore(self.app, data)
            self.assertEqual(res.status_code, 400, f"{label}: {res.text}")
            self.assertEqual(dump(self.db), before, label)
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertEqual(list(self.db.db_path.parent.glob(".restore-*")), [])

    async def test_changed_file_is_detected(self) -> None:
        with zipfile.ZipFile(io.BytesIO(await self._backup())) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        files["attachments/att1.md"] = b"changed"
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            for n, b in files.items():
                zf.writestr(n, b)
        self.assertEqual((await self._restore(self.app, out.getvalue())).status_code, 400)

    async def test_failure_while_swapping_keeps_current_data(self) -> None:
        data = await self._backup()
        self.db.add_message(self.cid, "user", "バックアップの後の発言")
        before = dump(self.db)
        real, calls = backup._swap_dir, []

        def fail_on_second(*args):
            calls.append(args)
            if len(calls) == 2:
                raise OSError("disk full")
            real(*args)

        with patch.object(backup, "_swap_dir", fail_on_second):
            res = await self._restore(self.app, data)
        self.assertEqual(res.status_code, 500)
        self.assertEqual(dump(self.db), before)
        self.assertTrue((self.db.db_path.parent / "attachments" / "att1.md").is_file())
        self.assertTrue((self.worlds / "JA" / "Harbor" / "world.json").is_file())

    async def test_paired_phone_cannot_restore(self) -> None:
        data = await self._backup()
        self.db.update_settings({"require_auth_remote": False})
        res = await self._restore(self.app, data, host="192.168.1.20")
        self.assertEqual(res.status_code, 403)

    def test_clients_are_dropped_and_told_that_data_changed(self) -> None:
        with TestClient(self.app, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as client:
            data = client.post("/api/backup").content
            with client.websocket_connect("/ws") as ws:
                first = ws.receive_json()["data_epoch"]
                self.assertEqual(client.post("/api/backup/restore", content=data).status_code, 200)
                with self.assertRaises(Exception):
                    while True:
                        ws.receive_json()
            with client.websocket_connect("/ws") as ws:
                self.assertNotEqual(ws.receive_json()["data_epoch"], first)

    async def test_no_messages_are_accepted_while_paused(self) -> None:
        engine = None
        async with self._client(self.app) as client:
            await client.get("/api/health")
            for route in self.app.routes:
                if getattr(route, "path", "") == "/api/messages" and "POST" in route.methods:
                    engine = next(
                        c.cell_contents for c in route.endpoint.__closure__
                        if type(c.cell_contents).__name__ == "ChatEngine"
                    )
            async with engine.paused():
                res = await client.post("/api/messages", json={"text": "やあ"})
                self.assertEqual(res.status_code, 503)
            self.assertFalse(engine.is_paused)

    # --- export ---------------------------------------------------------
    async def test_export_escapes_content(self) -> None:
        char = self.db.create_character(
            {
                "name": "<b>ナギ</b>", "persona": "灯台守", "user_name": "ユイ",
                "avatar_color": "red;} body{display:none",
                "avatar_image": "data:image/png;base64,AA);} body{display:none",
            }
        )
        self.db.add_message(char["id"], "assistant", "<script>alert(1)</script>")
        self.db.add_message(char["id"], "user", "了解")
        async with self._client(self.app) as client:
            page = (await client.get("/api/export", params={"character_id": char["id"]})).text
            text = (
                await client.get("/api/export", params={"character_id": char["id"], "format": "txt"})
            ).text
        self.assertNotIn("<script", page)
        self.assertNotIn("display:none", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("ユイ\t了解", text)

    async def test_export_covers_more_than_the_visible_window(self) -> None:
        for i in range(520):
            self.db.add_message(self.cid, "user", f"発言{i:04d}")
        async with self._client(self.app) as client:
            text = (await client.get("/api/export", params={"character_id": self.cid, "format": "txt"})).text
            archive = await client.get("/api/export", params={"format": "html"})
        self.assertIn("発言0000", text)
        with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
            self.assertEqual(len(zf.namelist()), 1)


if __name__ == "__main__":
    unittest.main()
