"""Talk statistics over a hand-made set of messages."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.database import Database
from backend.features.stats import build_series, current_streak, longest_streak
from backend.main import create_app


class StatsTests(unittest.TestCase):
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

    def _get(self, path: str = "/api/stats", **params):
        res = self.client.get(path, params=params)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def _add(self, talk, role: str, text: str, at: str, speaker=None) -> None:
        self.db.add_message(talk["id"], role, text, sender_character_id=speaker, created_at=at)

    def test_counts_speakers_and_conversation_starts(self) -> None:
        a, b = self.group["member_ids"][:2]
        self._add(self.solo, "user", "おはよう", "2025-03-03T08:00:00")  # Monday
        self._add(self.solo, "assistant", "おはよ！", "2025-03-03T08:01:00")
        self._add(self.solo, "assistant", "起きてる？", "2025-03-03T12:30:00")  # starts a conversation
        self._add(self.solo, "user", "うん", "2025-03-03T15:29:00")  # 2h59m later: still the same one
        self._add(self.group, "user", "集合", "2025-03-04T20:00:00")
        self._add(self.group, "assistant", "はーい", "2025-03-04T20:00:10", a)
        self._add(self.group, "assistant", "いるよ", "2025-03-04T20:00:20", b)
        self._add(self.group, "assistant", "なに？", "2025-03-04T20:00:30", b)

        s = self._get(**{"to": "2025-03-04"})
        self.assertEqual(s["totals"]["user"], {"messages": 3, "chars": 8})
        self.assertEqual(s["totals"]["assistant"], {"messages": 5, "chars": 18})
        self.assertEqual((s["conversations"]["user"], s["conversations"]["assistant"]), (2, 1))
        self.assertEqual(s["heat"][0][8], 2)
        self.assertEqual(s["heat"][1][20], 4)
        self.assertEqual(sum(map(sum, s["heat"])), 8)
        ranking = {r["character_id"]: r["messages"] for r in s["ranking"]}
        self.assertEqual(ranking[b], 2)
        self.assertNotIn(self.group["id"], ranking)
        self.assertEqual(s["days_talked"], 2)
        self.assertEqual(s["years"], [2025])
        self.assertEqual(
            s["series"],
            {
                "unit": "day",
                "points": [
                    {"start": "2025-03-03", "user": 2, "assistant": 2},
                    {"start": "2025-03-04", "user": 1, "assistant": 3},
                ],
            },
        )

        only_group = self._get(character_id=self.group["id"])
        self.assertEqual(only_group["totals"]["user"]["messages"], 1)

    def test_the_first_message_of_a_range_is_not_a_new_conversation(self) -> None:
        self._add(self.solo, "user", "まだ起きてる", "2025-03-03T23:59:00")
        self._add(self.solo, "assistant", "寝なよ", "2025-03-04T00:01:00")
        s = self._get(**{"from": "2025-03-04", "to": "2025-03-04"})
        self.assertEqual(s["totals"]["assistant"]["messages"], 1)
        self.assertEqual(s["totals"]["user"]["messages"], 0)
        self.assertEqual((s["conversations"]["user"], s["conversations"]["assistant"]), (0, 0))

    def test_streaks(self) -> None:
        today = date(2025, 3, 10)
        days = {today - timedelta(days=n) for n in (1, 2, 3, 6, 7, 8, 9)}
        self.assertEqual(longest_streak(days), 4)
        self.assertEqual(current_streak(days, today), 3)  # nothing said yet today
        self.assertEqual(current_streak(days | {today}, today), 4)
        self.assertEqual(current_streak(days, today + timedelta(days=1)), 0)
        self.assertEqual(longest_streak(set()), 0)

    def test_a_proactive_message_alone_is_not_a_day_talked(self) -> None:
        self._add(self.solo, "assistant", "ねえねえ", datetime.now().replace(microsecond=0).isoformat())
        s = self._get()
        self.assertEqual((s["days_talked"], s["streak"]["current"]), (0, 0))
        self.assertEqual(s["conversations"]["assistant"], 1)

    def test_long_ranges_are_grouped_without_losing_anything(self) -> None:
        self._add(self.solo, "user", "はじめ", "2023-12-31T10:00:00")
        self._add(self.solo, "user", "おわり", "2024-03-01T10:00:00")
        for unit, count in (("week", 10), ("month", 4)):
            per_day = {date(2023, 12, 31): {"user": 1}, date(2024, 3, 1): {"user": 1}}
            points = build_series(per_day, date(2023, 12, 31), date(2024, 3, 1), unit)
            self.assertEqual(len(points), count)
            self.assertEqual(sum(p["user"] for p in points), 2)
        s = self._get()
        self.assertEqual(s["series"]["unit"], "month")
        self.assertEqual(sum(p["user"] for p in s["series"]["points"]), 2)

    def test_year_in_review(self) -> None:
        self._add(self.solo, "user", "年越し", "2024-12-31T23:59:59")
        self._add(self.solo, "user", "あけおめ", "2025-01-01T00:00:00")
        self._add(self.solo, "assistant", "ことよろ！", "2025-01-01T00:00:05")
        self._add(self.solo, "user", "ただいま", "2025-08-05T21:00:00")
        y = self._get("/api/stats/year/2025")
        self.assertEqual(y["totals"]["user"]["messages"], 2)
        self.assertEqual(len(y["months"]), 12)
        self.assertEqual(y["months"][0]["user"], 1)
        self.assertEqual(y["busiest_day"], {"date": "2025-01-01", "messages": 2})
        self.assertEqual(y["busiest_hour"], 0)
        self.assertEqual(y["ranking"][0]["name"], self.solo["name"])
        self.assertEqual(self._get()["years"], [2025, 2024])

    def test_empty_and_invalid(self) -> None:
        s = self._get()
        self.assertEqual((s["series"]["points"], s["ranking"], s["years"]), ([], [], []))
        y = self._get("/api/stats/year/2025")
        self.assertIsNone(y["busiest_day"])
        self.assertIsNone(y["busiest_hour"])
        self.assertEqual(self.client.get("/api/stats", params={"from": "x"}).status_code, 422)
        self.assertEqual(self.client.get("/api/stats", params={"character_id": 9999}).status_code, 404)
        self.assertEqual(self.client.get("/api/stats/year/0").status_code, 422)


if __name__ == "__main__":
    unittest.main()
