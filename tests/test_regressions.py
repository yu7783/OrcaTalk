"""Regression tests: each one reproduces a bug that shipped in an earlier version."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.auth import PairingManager
from backend.chat_engine import ChatEngine, ConnectionManager, _parse_group_speaker_line, _sanitize_bubble
from backend.database import Database
from backend.generation_queue import GenerationQueue, GenerationQueueCancelled
from backend.llm_client import LLMClient, extract_user_input_hint, reserve_output_tokens
from backend.main import create_app, is_local_trusted_request, is_private_lan_request
from backend.world_loader import scan_worlds_root
from backend.world_store import WorldStore, _derive_repo_base


class SilentLLM:
    async def stream_chat_completions(self, messages, settings):
        yield "はい。"

    async def get_embedding(self, text, settings):
        return None


class RegressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = Database(self.root / "test.db")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _client(self) -> httpx.AsyncClient:
        app = create_app(db_path=self.db.db_path)
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
        )

    # --- data loss -----------------------------------------------------
    async def test_partial_character_save_keeps_unsent_fields(self) -> None:
        created = self.db.create_character(
            {
                "name": "ナギ",
                "persona": "灯台守",
                "speech_style": "静かな敬語",
                "ng_rules": "ト書き禁止",
                "author_note": "短く返す",
                "group_tag": "港",
                "is_favorite": True,
                "is_muted": True,
                "proactive_enabled": False,
            }
        )
        async with self._client() as client:
            res = await client.put(
                f"/api/characters/{created['id']}", json={"name": "ナギサ", "persona": "灯台守"}
            )
        saved = res.json()["character"]
        self.assertEqual(saved["name"], "ナギサ")
        for key in (
            "speech_style", "ng_rules", "author_note", "group_tag",
            "is_favorite", "is_muted", "proactive_enabled",
        ):
            self.assertEqual(saved[key], created[key], key)

    def test_deleting_character_removes_attachment_files(self) -> None:
        char = self.db.create_character({"name": "ナギ", "persona": "灯台守"})
        self.db.add_attachment(
            att_id="att1", character_id=char["id"], message_id=None, filename="a.md", stored_name="att1.md",
            mime_type="text/markdown", size_bytes=1,
        )
        app = create_app(db_path=self.db.db_path)
        with patch.dict("os.environ", {"ORCATALK_DISABLE_DISCOVERY": "1"}):
            with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as client:
                with patch.object(app.state.engine.attachment_store, "delete_file") as delete_file:
                    res = client.delete(f"/api/characters/{char['id']}")
        self.assertEqual(res.status_code, 200)
        delete_file.assert_called_once_with("att1.md")

    # --- settings ------------------------------------------------------
    def test_minutes_interval_drives_the_seconds_value_used_by_the_loop(self) -> None:
        self.assertEqual(
            self.db.update_settings({"proactive_check_interval_minutes": 5})[
                "proactive_check_interval_seconds"
            ],
            300,
        )
        self.assertEqual(
            self.db.update_settings({"proactive_check_interval_seconds": 90})[
                "proactive_check_interval_minutes"
            ],
            1.5,
        )

    def test_invalid_settings_are_ignored(self) -> None:
        before = self.db.get_settings()
        after = self.db.update_settings(
            {
                "max_tokens": None,
                "temperature": "abc",
                "top_p": float("nan"),
                "history_limit": -3,
                "llm_base_url": 5,
                "rag_enabled": "maybe",
            }
        )
        self.assertEqual(after, before)
        ok = self.db.update_settings({"max_tokens": "300", "presence_penalty": -0.5, "rag_enabled": 0})
        self.assertEqual((ok["max_tokens"], ok["presence_penalty"], ok["rag_enabled"]), (300, -0.5, False))

    async def test_invalid_schedule_is_rejected(self) -> None:
        slot = {"start": "09:00", "end": "08:00", "level": "High"}
        async with self._client() as client:
            self.assertEqual((await client.put("/api/schedules", json={"weekday": [slot]})).status_code, 400)
            slot["end"] = "25時"
            self.assertEqual((await client.put("/api/schedules", json={"weekday": [slot]})).status_code, 400)
            slot["end"] = "29:00"
            self.assertEqual((await client.put("/api/schedules", json={"weekday": [slot]})).status_code, 200)

    # --- status --------------------------------------------------------
    async def test_status_for_missing_character_falls_back_to_active(self) -> None:
        async with self._client() as client:
            res = await client.get("/api/schedule/status", params={"character_id": 99999})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"]["character_id"], self.db.get_active_character()["id"])

    # --- security ------------------------------------------------------
    def test_foreign_web_pages_are_not_trusted_as_local(self) -> None:
        ok = [
            {},
            {"host": "localhost:8000"},
            {"host": "localhost:8000", "origin": "http://localhost:8000"},
            {"host": "192.168.1.10:8000", "origin": "http://192.168.1.10:8000"},
            {"host": "[::1]:8000", "origin": "http://[::1]:8000"},
            {"host": "my-pc.local:8000"},
        ]
        bad = [
            {"host": "localhost:8000", "origin": "https://evil.example"},
            {"host": "localhost:8000", "origin": "null"},
            {"host": "localhost:8000", "origin": "http://localhost:3000"},
            {"host": "rebind.evil.example:8000", "origin": "http://rebind.evil.example:8000"},
        ]
        for check in (is_local_trusted_request, is_private_lan_request):
            for headers in ok:
                self.assertTrue(check("127.0.0.1", headers), headers)
            for headers in bad:
                self.assertFalse(check("127.0.0.1", headers), headers)

    async def test_cross_origin_browser_request_needs_auth(self) -> None:
        async with self._client() as client:
            evil = {"Origin": "https://evil.example"}
            self.assertEqual((await client.get("/api/bootstrap", headers=evil)).status_code, 401)
            self.assertEqual((await client.post("/api/pair/create", headers=evil)).status_code, 403)
            self.assertEqual((await client.get("/api/bootstrap")).status_code, 200)

    def test_pin_guessing_is_locked_but_qr_still_works(self) -> None:
        mgr = PairingManager(self.db)
        sess = mgr.create_session()
        wrong = f"{(int(sess['code']) + 1) % 1_000_000:06d}"
        for _ in range(PairingManager.MAX_FAILED_CLAIMS):
            with self.assertRaises(ValueError):
                mgr.claim_session(code=wrong, device_name="x")
        with self.assertRaisesRegex(ValueError, "上限"):
            mgr.claim_session(code=sess["code"], device_name="x")
        self.assertTrue(
            mgr.claim_session(code=sess["code"], secret=sess["secret"], device_name="x")["device_token"]
        )
        fresh = mgr.create_session()
        self.assertTrue(mgr.claim_session(code=fresh["code"], device_name="x")["device_token"])

    # --- websocket -----------------------------------------------------
    def test_websocket_survives_bad_messages(self) -> None:
        app = create_app(db_path=self.db.db_path)
        with patch.dict("os.environ", {"ORCATALK_DISABLE_DISCOVERY": "1"}):
            with TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000)) as client:
                with client.websocket_connect("/ws") as ws:
                    self.assertEqual(ws.receive_json()["type"], "init_state")
                    ws.send_text("{not json")
                    self.assertEqual(ws.receive_json()["type"], "error")
                    ws.send_json([1, 2])
                    for bad in (99999, "abc"):
                        ws.send_json({"type": "send_message", "character_id": bad, "text": "やあ"})
                        self.assertEqual(ws.receive_json()["type"], "error")
                    ws.send_json({"type": "send_message", "text": "あ" * 4001})
                    self.assertIn("4000", ws.receive_json()["message"])
                    ws.send_json({"type": "ping"})
                    self.assertEqual(ws.receive_json()["type"], "pong")
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
                        ws.receive_json()

    # --- generation ----------------------------------------------------
    async def test_two_quick_messages_share_one_reply_task(self) -> None:
        class SlowWS(ConnectionManager):
            async def broadcast(self, payload):
                await asyncio.sleep(0.01)

        engine = ChatEngine(db=self.db, llm_client=SilentLLM(), ws_manager=SlowWS())
        started = []

        async def fake_reply(cid, delay, was_delayed):
            started.append(cid)
            await asyncio.sleep(1)

        engine._delayed_read_and_reply = fake_reply
        cid = self.db.get_active_character()["id"]
        first = asyncio.create_task(engine.handle_user_message(cid, "ひとつめ"))
        await asyncio.sleep(0.015)  # first call is now inside its debug-log broadcast
        await engine.handle_user_message(cid, "ふたつめ")
        await first
        await asyncio.sleep(0.02)
        self.assertEqual(started, [cid])
        await engine.cancel_pending_tasks()

    async def test_cancel_all_never_grants_a_cancelled_waiter(self) -> None:
        for event in (None, asyncio.Event()):
            queue = GenerationQueue()
            release = asyncio.Event()

            async def holder(q=queue, r=release):
                async with q.slot(character_id=1, kind="hold"):
                    await r.wait()

            async def waiter(q=queue, ev=event):
                async with q.slot(character_id=2, kind="wait", interrupt_event=ev):
                    return "ran"

            hold = asyncio.create_task(holder())
            await asyncio.sleep(0)
            wait = asyncio.create_task(waiter())
            await asyncio.sleep(0.01)
            queue.cancel_all()
            with self.assertRaises(GenerationQueueCancelled):
                await wait
            release.set()
            await hold
            self.assertFalse(queue.is_busy())

    def test_thinking_budget_follows_user_text_only(self) -> None:
        suffix = "\n\n<context>\n" + "背景" * 500 + "\n</context>\n<reminder>\nx\n</reminder>"
        short = [{"role": "user", "content": "おはよう" + suffix}]
        self.assertEqual(extract_user_input_hint(short), "おはよう")
        self.assertEqual(extract_user_input_hint([{"role": "user", "content": suffix.strip()}]), "")
        settings = self.db.get_settings()
        self.assertLess(reserve_output_tokens(short, settings, 256), 256 + 60)
        long = [{"role": "user", "content": "あ" * 300 + suffix}]
        self.assertEqual(reserve_output_tokens(long, settings, 256), 756)
        settings["micro_thinking_enabled"] = False
        self.assertEqual(reserve_output_tokens(long, settings, 256), 256)

    async def test_backends_without_health_endpoint_are_ready(self) -> None:
        real = httpx.AsyncClient
        for status, expected in ((200, True), (404, True), (503, False), (500, False)):
            transport = httpx.MockTransport(lambda _req, s=status: httpx.Response(s))
            with patch(
                "backend.llm_client.httpx.AsyncClient",
                lambda *a, t=transport, **k: real(*a, transport=t, **k),
            ):
                ready, _ = await LLMClient().check_ready({"llm_base_url": "http://localhost:11434/v1"})
            self.assertEqual(ready, expected, status)

    def test_bold_text_is_kept_and_narration_removed(self) -> None:
        self.assertEqual(_sanitize_bubble("それは**絶対**だめ！"), "それは絶対だめ！")
        self.assertEqual(_sanitize_bubble("*笑う* おはよう"), "おはよう")

    def test_member_whose_name_matches_user_label_can_speak(self) -> None:
        members = [{"id": 1, "name": "先生"}, {"id": 2, "name": "ユーザー"}]
        for m in members:
            got, text = _parse_group_speaker_line(f"{m['name']}: やあ", members, members[0], user_name="あなた")
            self.assertEqual((got["id"], text), (m["id"], "やあ"))
        self.assertEqual(
            _parse_group_speaker_line("あなた: やあ", members, members[0], user_name="あなた")[1], ""
        )

    # --- world packs ---------------------------------------------------
    def _write(self, rel: str, data) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_malformed_pack_does_not_break_the_others(self) -> None:
        self._write("w/bad/world.json", {"name": "bad", "social": {"close_relations": ["x"]}})
        self._write("w/good/world.json", {"name": "good", "tags": "x"})
        self._write("w/good/Nagi/profile.json", {"name": "ナギ", "persona": "p"})
        self._write("w/good/data_rag/a.json", [{"title": "t", "content": "c", "priority": "高"}])
        res = scan_worlds_root(self.root / "w")
        self.assertEqual([c["character"]["name"] for c in res["characters"]], ["ナギ"])
        self.assertEqual(res["characters"][0]["lore"][0]["priority"], 6)

    def test_repo_base_for_any_manifest_name(self) -> None:
        base = "https://example.com/packs"
        for url in (f"{base}/manifest.json", f"{base}/my.json", f"{base}/manifest.json?v=2", f"{base}/"):
            self.assertEqual(_derive_repo_base(url), base)
        self.assertEqual(_derive_repo_base("C:\\packs\\manifest.json"), "C:\\packs")

    async def test_install_never_writes_outside_worlds_dir(self) -> None:
        self._write("repo/w/world.json", {"name": "w"})
        self._write("repo/w/Nagi/profile.json", {"name": "ナギ", "persona": "p"})
        (self.root / "evil.txt").write_text("x")
        self._write(
            "repo/custom.json",
            {"worlds": [{"name": "w", "path": "w", "all_files": [
                "w/world.json", "w/Nagi/profile.json", "../evil.txt", "C:evil.txt", "..\\evil.txt",
            ]}]},
        )
        dest = self.root / "deep" / "installed"
        res = await WorldStore(worlds_dir=dest).install_item(
            repo_url=str(self.root / "repo" / "custom.json"), item_type="world", item_path="w", db=self.db
        )
        self.assertEqual([c["name"] for c in res["installed_characters"]], ["ナギ"])
        self.assertEqual(
            sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()),
            ["w/Nagi/profile.json", "w/world.json"],
        )
        self.assertFalse((self.root / "deep" / "evil.txt").exists())


if __name__ == "__main__":
    unittest.main()
