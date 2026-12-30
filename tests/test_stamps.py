"""Stamps and reactions: storage, API and how other features show them."""

from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi.testclient import TestClient

from backend.database import Database
from backend.main import create_app
from backend.stamps import REACTIONS, STAMPS, stamp_path


class StampTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Database(self.root / "data" / "s.db")
        app = create_app(db_path=self.db.db_path, worlds_dir=self.root / "worlds")
        client = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.db.update_settings({"llm_base_url": "http://127.0.0.1:9/v1"})
        chars = self.db.list_characters()
        self.cid = next(c["id"] for c in chars if not c["is_group"])
        self.group = next(c for c in chars if c["is_group"])

    def _json(self, method: str, path: str, status: int = 200, **kw):
        res = self.client.request(method, path, **kw)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def _say(self, text: str = "やあ", **kw) -> int:
        return self.db.add_message(self.cid, "assistant", text, **kw)["id"]

    def test_every_stamp_has_a_picture(self) -> None:
        listed = self._json("GET", "/api/stamps")
        self.assertEqual([s["id"] for s in listed["stamps"]], list(STAMPS))
        for stamp in STAMPS:
            ET.parse(stamp_path(stamp))
            self.assertEqual(self.client.get(f"/stamps/{stamp}.svg").status_code, 200)

    def test_a_stamp_is_a_message_with_readable_text(self) -> None:
        msg = self._json("POST", "/api/messages", json={"character_id": self.cid, "stamp": "laugh"})["message"]
        self.assertEqual((msg["content"], msg["metadata"]), ("[スタンプ] 笑", {"stamp": "laugh"}))
        self._json("POST", "/api/messages", 422, json={"character_id": self.cid, "stamp": "../laugh"})
        self._json("POST", "/api/messages", 422, json={"character_id": self.cid, "text": " "})
        self._json("POST", "/api/messages", 422, json={"character_id": self.cid})

    def test_one_reaction_per_message(self) -> None:
        mid = self._say()
        path = f"/api/messages/{mid}/reaction"
        with self.client.websocket_connect("/ws") as ws:
            ws.receive_json()
            self._json("PUT", path, json={"emoji": REACTIONS[0]})
            event = ws.receive_json()
            while event["type"] != "reaction_updated":
                event = ws.receive_json()
        self.assertEqual((event["message_id"], event["character_id"]), (mid, self.cid))
        self.assertEqual(event["reactions"], [{"reactor_id": 0, "name": "", "emoji": REACTIONS[0]}])
        self._json("PUT", path, json={"emoji": REACTIONS[1]})
        messages = self._json("GET", f"/api/messages?character_id={self.cid}")["messages"]
        self.assertEqual([r["emoji"] for r in messages[-1]["reactions"]], [REACTIONS[1]])
        self.assertEqual(self._json("DELETE", path), {"reactions": []})
        self.assertNotIn("reactions", self.db.get_messages(self.cid)[-1])

        self._json("PUT", path, 422, json={"emoji": "<b>"})
        own = self.db.add_message(self.cid, "user", "x")["id"]
        self._json("PUT", f"/api/messages/{own}/reaction", 422, json={"emoji": REACTIONS[0]})
        self._json("PUT", "/api/messages/999999/reaction", 404, json={"emoji": REACTIONS[0]})

    def test_reactions_disappear_with_their_message_or_character(self) -> None:
        member = self.group["member_ids"][0]
        mid = self.db.add_message(self.group["id"], "user", "見て")["id"]
        self.db.set_reaction(mid, member, REACTIONS[0])
        self.db.set_reaction(mid, self.group["member_ids"][1], REACTIONS[0])
        self.assertEqual(self.db.get_messages(self.group["id"])[-1]["reactions"][0]["name"], self.db.get_character(member)["name"])
        self.db.delete_character(member)
        self.assertEqual(len(self.db.get_messages(self.group["id"])[-1]["reactions"]), 1)
        self.db.clear_messages(self.group["id"])
        with self.db._connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM message_reactions").fetchone()[0], 0)

    def test_export_statistics_and_backup_know_stamps(self) -> None:
        mid = self._say("[スタンプ] 笑", metadata={"stamp": "laugh"})
        self._say("[スタンプ] と書いた文")
        self.db.set_reaction(mid, 0, "👍")
        self.db.set_reaction(mid, 0, "🎉")
        stats = self._json("GET", f"/api/stats?character_id={self.cid}")
        self.assertIn({"messages": 2, "chars": len("[スタンプ] と書いた文")}, stats["totals"].values())
        page = self.client.get(f"/api/export?format=html&character_id={self.cid}").text
        self.assertIn('<img src="data:image/svg+xml;base64,', page)
        self.assertIn("🎉 ", page)
        text = self.client.get(f"/api/export?format=txt&character_id={self.cid}").text
        self.assertIn("[スタンプ] 笑\n\t\t🎉 ", text)
        self.assertEqual(self._json("GET", "/api/search?q=笑")["results"][0]["id"], mid)

        archive = self.client.post("/api/backup").content
        self.db.clear_messages(self.cid)
        self.assertEqual(self.client.post("/api/backup/restore", content=archive).status_code, 200)
        restored = self.db.get_messages(self.cid)[0]
        self.assertEqual((restored["metadata"]["stamp"], restored["reactions"][0]["emoji"]), ("laugh", "🎉"))


if __name__ == "__main__":
    unittest.main()
