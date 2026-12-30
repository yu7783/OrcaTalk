"""Message search and paging through older messages."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.database import Database
from backend.features.search import make_snippet
from backend.main import create_app


class SearchTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "data" / "s.db")
        self.client = TestClient(
            create_app(db_path=self.db.db_path, worlds_dir=Path(tmp.name) / "worlds"),
            base_url="http://localhost:8000",
            client=("127.0.0.1", 5000),
        )
        chars = self.db.list_characters()
        self.solo = next(c for c in chars if not c["is_group"])
        self.group = next(c for c in chars if c["is_group"])

    def _search(self, q: str, **params):
        res = self.client.get("/api/search", params={"q": q, **params})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def test_two_character_words_and_all_chats(self) -> None:
        self.db.add_message(self.solo["id"], "user", "新作のラテ飲みたい")
        speaker = self.group["member_ids"][1]
        self.db.add_message(self.group["id"], "assistant", "ラテ淹れるね", sender_character_id=speaker)
        results = self._search("ラテ")["results"]
        self.assertEqual([r["character_id"] for r in results], [self.group["id"], self.solo["id"]])
        self.assertEqual(results[0]["sender_name"], self.db.get_character(speaker)["name"])
        self.assertEqual(len(self._search("ラテ", character_id=self.solo["id"])["results"]), 1)

    def test_every_word_must_match(self) -> None:
        self.db.add_message(self.solo["id"], "user", "新作のタルト")
        self.db.add_message(self.solo["id"], "user", "新作のラテ")
        self.assertEqual(len(self._search("ラテ　新作")["results"]), 1)

    def test_wildcards_are_literal(self) -> None:
        for text in ("今日は100%晴れ", "100点", "a_b", "axb", "C:\\temp"):
            self.db.add_message(self.solo["id"], "user", text)
        self.assertEqual([r["snippet"] for r in self._search("100%")["results"]], ["今日は100%晴れ"])
        self.assertEqual([r["snippet"] for r in self._search("a_b")["results"]], ["a_b"])
        self.assertEqual(len(self._search("C:\\")["results"]), 1)
        self.assertEqual(self._search("   ")["results"], [])

    def test_paging_has_no_gaps(self) -> None:
        for i in range(25):
            self.db.add_message(self.solo["id"], "user", f"星 {i}")
        seen, before = [], None
        while True:
            page = self._search("星", limit=10, **({"before_id": before} if before else {}))
            seen += [r["snippet"] for r in page["results"]]
            if not page["has_more"]:
                break
            before = page["results"][-1]["id"]
        self.assertEqual(seen, [f"星 {i}" for i in reversed(range(25))])

    def test_snippet_shows_a_late_match(self) -> None:
        snippet = make_snippet("あ" * 500 + "深海ソーダ" + "い" * 500, ["深海"])
        self.assertIn("深海ソーダ", snippet)
        self.assertLess(len(snippet), 120)

    def test_window_around_an_old_message(self) -> None:
        ids = [self.db.add_message(self.solo["id"], "user", str(i))["id"] for i in range(400)]
        self.db.add_message(self.group["id"], "user", "別のトーク")
        res = self.client.get("/api/messages/around", params={"message_id": ids[100], "size": 20}).json()
        got = [m["id"] for m in res["messages"]]
        self.assertEqual(got, ids[81:121])
        self.assertTrue(res["has_older"] and res["has_newer"])

        newer = self.client.get(
            "/api/messages",
            params={"character_id": self.solo["id"], "after_id": got[-1], "limit": 5},
        ).json()["messages"]
        self.assertEqual([m["id"] for m in newer], ids[121:126])
        older = self.client.get(
            "/api/messages",
            params={"character_id": self.solo["id"], "before_id": got[0], "limit": 5},
        ).json()["messages"]
        self.assertEqual([m["id"] for m in older], ids[76:81])

        end = self.client.get("/api/messages/around", params={"message_id": ids[-1]}).json()
        self.assertFalse(end["has_newer"])
        self.assertEqual(end["messages"][-1]["id"], ids[-1])
        self.assertEqual(
            self.client.get("/api/messages/around", params={"message_id": 10**9}).status_code, 404
        )


if __name__ == "__main__":
    unittest.main()
