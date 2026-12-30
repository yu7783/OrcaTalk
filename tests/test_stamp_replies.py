"""Characters that send stamps and react, and replies that know the user's reactions."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.chat_engine import ChatEngine
from backend.database import Database
from backend.stamps import REACTIONS, extract_directives, stamp_text


class DirectiveTests(unittest.TestCase):
    def test_directives_are_understood(self) -> None:
        for line, expected in {
            "やったね！[STAMP:yay]": ("やったね！", "yay", None),
            "【スタンプ：笑】": ("", "laugh", None),
            "[stamp: Laugh ]": ("", "laugh", None),
            "[スタンプ] ありがとう": ("", "thanks", None),
            "[REACT:❤]うれしい": ("うれしい", None, "❤️"),
            "[REACT:👍][STAMP:ok]": ("", "ok", "👍"),
            "[STAMP:dance]": ("", None, None),
            "[REACT:💣]": ("", None, None),
            "普通の[大事]な話": ("普通の[大事]な話", None, None),
        }.items():
            self.assertEqual(extract_directives(line), expected, line)

    def test_a_directive_cut_off_anywhere_never_shows(self) -> None:
        for tag in ("[STAMP:laugh]", "[REACT:👍]", "【スタンプ：笑】", "[リアクション:👍]"):
            for end in range(1, len(tag)):
                self.assertEqual(extract_directives("うん！" + tag[:end])[0], "うん！", tag[:end])


class FakeWS:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def broadcast(self, payload) -> None:
        self.events.append(payload)


class FakeLLM:
    def __init__(self) -> None:
        self.reply = "うん！"
        self.calls: list[list[dict]] = []

    async def stream_chat_completions(self, messages, _settings):
        self.calls.append(messages)
        for ch in self.reply:
            yield ch

    async def get_embedding(self, _text, _settings):
        return None


class StampReplyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "s.db")
        self.db.update_settings(
            {"cross_char_interaction_enabled": False, "group_aftertalk_enabled": False, "debug_fast_mode": True}
        )
        self.ws, self.llm = FakeWS(), FakeLLM()
        self.engine = ChatEngine(
            db=self.db,
            ws_manager=self.ws,
            llm_client=self.llm,
            typing_delay_fn=lambda _t: 0.001,
            inter_bubble_gap_fn=lambda: 0.001,
        )
        # Reading takes no time here
        for target, value in (("random.uniform", 0.01), ("calculate_read_lag", (0.01, False))):
            patcher = patch(f"backend.chat_engine.{target}", lambda *_a, value=value, **_k: value)
            patcher.start()
            self.addCleanup(patcher.stop)
        chars = self.db.list_characters()
        self.cid = next(c["id"] for c in chars if not c["is_group"])
        self.group = next(c for c in chars if c["is_group"])

    async def _talk(self, reply: str, text: str = "やあ", *, cid: int = 0, stamp: str | None = None) -> list[dict]:
        """Say something and return what came back."""
        cid = cid or self.cid
        self.llm.reply = reply
        msg = await self.engine.handle_user_message(cid, text, stamp=stamp)
        await self.engine._pending_read_tasks[cid]
        return self.db.get_messages(cid, after_id=msg["id"])

    def _prompt(self) -> str:
        return json.dumps(self.llm.calls[-1], ensure_ascii=False)

    async def test_text_stamp_and_reaction_in_one_reply(self) -> None:
        got = await self._talk("[REACT:🎉]\nやったー！[STAMP:yay]\nおめでとう\n[STAMP:laugh]\n[STA")
        self.assertEqual([m["content"] for m in got], ["やったー！", stamp_text("yay"), "おめでとう"])
        self.assertEqual(got[1]["metadata"]["stamp"], "yay")
        said = [m for m in self.db.get_messages(self.cid) if m["role"] == "user"][-1]
        self.assertEqual([(r["reactor_id"], r["emoji"]) for r in said["reactions"]], [(self.cid, "🎉")])
        self.assertIn("reaction_updated", [e["type"] for e in self.ws.events])

    async def test_stamps_and_reactions_are_not_repeated(self) -> None:
        await self._talk("[REACT:👍]\nうん\n[STAMP:ok]")
        got = await self._talk("[REACT:👍]\nそうだね\n[STAMP:ok]")
        self.assertEqual([m["content"] for m in got], ["そうだね"])
        self.assertNotIn("reactions", self.db.get_messages(self.cid)[-2])
        # Unless it is the whole answer
        self.assertEqual(await self._talk("[REACT:😂]"), [])
        self.assertEqual(self.db.get_messages(self.cid)[-1]["reactions"][0]["emoji"], "😂")
        # Answering a stamp with a stamp is natural, and so is having nothing else to say.
        self.assertEqual([m["metadata"].get("stamp") for m in await self._talk("[STAMP:love]", stamp="love")], ["love"])
        self.assertEqual([m["metadata"].get("stamp") for m in await self._talk("[STAMP:laugh]")], ["laugh"])

    async def test_group_members_react_and_send_stamps_themselves(self) -> None:
        a, b = (self.db.get_character(i) for i in self.group["member_ids"][:2])
        user = self.group["user_name"]
        got = await self._talk(
            f"{a['name']}: [REACT:👍]\n{b['name']}: [REACT:😂]\n{b['name']}: いいね！\n"
            f"{user}: [STAMP:cry]\n{a['name']}: [STAMP:yay]",
            cid=self.group["id"],
        )
        self.assertEqual(
            [(m["sender_name"], m["content"]) for m in got], [(b["name"], "いいね！"), (a["name"], stamp_text("yay"))]
        )
        said = [m for m in self.db.get_messages(self.group["id"]) if m["role"] == "user"][-1]
        self.assertEqual({(r["name"], r["emoji"]) for r in said["reactions"]}, {(a["name"], "👍"), (b["name"], "😂")})

    async def test_switched_off(self) -> None:
        self.db.update_settings({"stamps_enabled": False})
        got = await self._talk("[REACT:👍]\nうん\n[STAMP:ok]", stamp="love")
        self.assertEqual([m["content"] for m in got], ["うん"])
        self.assertNotIn("STAMP", self._prompt())
        self.assertIn("（スタンプ「だいすき」を送信）", self._prompt())

    async def test_a_reaction_is_told_once_and_leaves_the_past_unchanged(self) -> None:
        got = await self._talk("新作できたよ")
        first = self.llm.calls[-1]
        self.assertNotIn("リアクション）", self._prompt())
        await self.engine.react(got[0], 0, REACTIONS[2])
        self.assertEqual(len(self.llm.calls), 1)  # a reaction alone does not make anyone answer
        await self._talk("でしょ？", "すごい")
        second = self.llm.calls[-1]
        self.assertIn("「新作できたよ」に " + REACTIONS[2], second[-1]["content"])
        # Everything before the last turn is the same text as before, so the KV cache still fits.
        self.assertNotIn(REACTIONS[2], json.dumps(second[1:-1], ensure_ascii=False))
        self.assertEqual(second[: len(first) - 1], first[:-1])
        await self._talk("うん", "ね")
        self.assertNotIn("「新作できたよ」に ", self._prompt())
        await self.engine.react(got[0], 0, REACTIONS[3])  # a changed mind is news again
        await self._talk("うん", "ね")
        self.assertIn("「新作できたよ」に " + REACTIONS[3], self._prompt())

    async def test_own_stamps_are_remembered_the_way_they_are_written(self) -> None:
        await self._talk("うん\n[STAMP:ok]")
        await self._talk("そう", "次")
        self.assertIn({"role": "assistant", "content": "うん\n[STAMP:ok]"}, self.llm.calls[-1])


if __name__ == "__main__":
    unittest.main()
