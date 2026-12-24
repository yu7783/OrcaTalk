"""Automated verification tests for OrcaTalk core behavior."""

from __future__ import annotations

import asyncio
import inspect
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

import httpx
import uvicorn
import websockets

from backend.chat_engine import ChatEngine, ConnectionManager
from backend.database import Database
from backend.main import create_app
from backend.rag import retrieve_lore
from backend.schedule import calculate_read_lag, evaluate_schedule, resolve_now

# websockets >= 14 renamed extra_headers to additional_headers
WS_HEADERS_KW = (
    "extra_headers"
    if "extra_headers" in inspect.signature(websockets.connect).parameters
    else "additional_headers"
)


class DummyWSManager(ConnectionManager):
    """In-memory WebSocket event recorder for tests."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict] = []

    async def broadcast(self, payload: dict) -> None:
        self.events.append(payload)


class FakeLLMClient:
    """Mock streaming LLM client."""

    def __init__(self, chunks: list[str], delay_per_chunk: float = 0.0) -> None:
        self.chunks = chunks
        self.delay_per_chunk = delay_per_chunk
        self.calls: list[list[dict[str, str]]] = []
        self.stream_finished = False

    async def stream_chat_completions(self, messages, settings):
        self.calls.append(messages)
        self.stream_finished = False
        for ch in self.chunks:
            if self.delay_per_chunk > 0:
                await asyncio.sleep(self.delay_per_chunk)
            yield ch
        self.stream_finished = True

    async def get_embedding(self, text, settings):
        return None


class OrcaTalkCoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        from backend.config import DEFAULT_WORLD_SOCIAL
        from backend.social_network import register_world_social_data

        register_world_social_data(DEFAULT_WORLD_SOCIAL)
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp_dir.name) / "test.db"
        self.db = Database(self.db_path)

    def tearDown(self) -> None:
        self._tmp_dir.cleanup()

    def test_schedule_all_days_and_logical_midnight(self) -> None:
        schedules = self.db.get_schedules()
        # Weekday (Mon-Fri)
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 23, 6, 0), schedules).level, "High")   # Mon 06:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 23, 10, 0), schedules).level, "Low")   # Mon 10:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 23, 18, 0), schedules).level, "High")  # Mon 18:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 23, 23, 30), schedules).level, "Medium")  # Mon 23:30
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 24, 2, 0), schedules).level, "Medium")   # Tue 02:00 (Mon night)

        # Saturday
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 28, 6, 0), schedules).level, "High")   # Sat 06:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 28, 10, 0), schedules).level, "Low")   # Sat 10:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 28, 15, 0), schedules).level, "High")  # Sat 15:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 28, 23, 30), schedules).level, "High") # Sat 23:30
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 29, 2, 0), schedules).level, "High")   # Sun 02:00 (Sat night)

        # Sunday
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 29, 6, 0), schedules).level, "Medium") # Sun 06:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 29, 15, 0), schedules).level, "High")  # Sun 15:00
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 29, 23, 30), schedules).level, "High") # Sun 23:30
        # Sunday late night = Monday 00:00-05:00 -> Low
        self.assertEqual(evaluate_schedule(datetime(2026, 11, 30, 2, 0), schedules).level, "Low")

        # Debug override strings
        self.assertEqual(evaluate_schedule(resolve_now("Sun 02:00"), schedules).level, "High")
        self.assertEqual(evaluate_schedule(resolve_now("Mon 02:00"), schedules).level, "Low")

    def test_read_lag_and_debug_fast_mode(self) -> None:
        delay_rally, delayed = calculate_read_lag("Low", is_rally=True, debug_fast_mode=False)
        self.assertTrue(1.0 <= delay_rally <= 4.0)
        self.assertFalse(delayed)

        for _ in range(20):
            delay_fast, _ = calculate_read_lag("Low", is_rally=False, debug_fast_mode=True)
            self.assertLessEqual(delay_fast, 3.0)

    async def test_unread_batching_and_producer_consumer_streaming(self) -> None:
        ws = DummyWSManager()
        # First bubble arrives quickly, second arrives after stream delay to confirm concurrent consumer!
        fake_llm = FakeLLMClient(
            chunks=["マスターお疲れ", "様です！\n", "\n", "今日はゆっくり", "休めましたか？"],
            delay_per_chunk=0.05,
        )
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.03,
            inter_bubble_gap_fn=lambda: 0.02,
        )
        char = self.db.get_active_character()

        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.12, False)):
            await engine.handle_user_message(char["id"], "ただいま！")
            await asyncio.sleep(0.03)
            await engine.handle_user_message(char["id"], "今日は疲れたよ")
            await engine.handle_user_message(char["id"], "カフェ寄ろうかな")
            task = engine._pending_read_tasks[char["id"]]
            await asyncio.wait_for(task, timeout=5.0)

        # Must batch all 3 unread messages into exactly 1 LLM request
        self.assertEqual(len(fake_llm.calls), 1)
        sent_user_prompt = [m for m in fake_llm.calls[0] if m["role"] == "user"][-1]["content"]
        self.assertIn("ただいま！", sent_user_prompt)
        self.assertIn("今日は疲れたよ", sent_user_prompt)
        self.assertIn("カフェ寄ろうかな", sent_user_prompt)

        # All 3 user messages marked read
        unread_after = self.db.get_unread_user_messages(char["id"])
        self.assertEqual(unread_after, [])

        # Blank line skipped -> exactly 2 assistant bubbles persisted
        msgs = self.db.get_messages(char["id"])
        assistant_msgs = [m for m in msgs if m["role"] == "assistant"]
        self.assertEqual(
            [m["content"] for m in assistant_msgs],
            ["マスターお疲れ様です！", "今日はゆっくり休めましたか？"],
        )

        # Verify typing true -> false -> message sequence and read event
        event_types = [e["type"] for e in ws.events]
        self.assertIn("read", event_types)
        typing_events = [e["status"] for e in ws.events if e["type"] == "typing"]
        self.assertEqual(typing_events, [True, False, True, False])

    async def _timed_reply(self, delay_per_chunk: float, delay: float) -> list[tuple[float, dict]]:
        """Run one two-bubble reply and return every event with its arrival time."""
        events: list[tuple[float, dict]] = []

        class TimedWS(DummyWSManager):
            async def broadcast(self, event):
                events.append((asyncio.get_running_loop().time(), event))
                await super().broadcast(event)

        engine = ChatEngine(
            db=self.db,
            llm_client=FakeLLMClient(
                chunks=["いい", "です", "ね！\n", "また", "明日", "ね"],
                delay_per_chunk=delay_per_chunk,
            ),
            ws_manager=TimedWS(),
            typing_delay_fn=lambda _: delay,
            inter_bubble_gap_fn=lambda: 0.1,
        )
        char = self.db.get_active_character()
        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.01, False)):
            await engine.handle_user_message(char["id"], "またね")
            await asyncio.wait_for(engine._pending_read_tasks[char["id"]], timeout=8.0)
        return events

    async def test_typing_time_counts_the_time_spent_writing(self) -> None:
        with patch("backend.chat_engine._TYPING_INDICATOR_AFTER_SECONDS", 0.05):
            events = await self._timed_reply(delay_per_chunk=0.3, delay=0.5)
        bubbles = [t for t, e in events if e["type"] == "message" and e["message"]["role"] == "assistant"]
        self.assertEqual(len(bubbles), 2)
        # Three chunks (0.9 s) already cover the 0.6 s pause, so nothing is added on top
        self.assertLess(bubbles[1] - bubbles[0], 1.1)
        typing_on = [t for t, e in events if e["type"] == "typing" and e["status"] and t > bubbles[0]]
        self.assertGreater(bubbles[1] - typing_on[0], 0.3)

    async def test_fast_models_keep_the_natural_pause(self) -> None:
        events = await self._timed_reply(delay_per_chunk=0.0, delay=0.5)
        bubbles = [t for t, e in events if e["type"] == "message" and e["message"]["role"] == "assistant"]
        self.assertGreaterEqual(bubbles[1] - bubbles[0], 0.55)

    async def test_hybrid_rag_retrieval(self) -> None:
        chars = self.db.list_characters()
        char = next(c for c in chars if c["name"] == "ハル")
        entries = self.db.list_lore(char["id"])
        settings = self.db.get_settings()

        hits = await retrieve_lore("季節限定のほうじ茶プラネタリウムラテ飲みたい", entries, settings)
        titles = [h["title"] for h in hits]
        self.assertIn("ハルのラテアート挑戦記録", titles)  # always_include
        self.assertIn("季節限定・ほうじ茶プラネタリウムラテ", titles)

        hits_tasting = await retrieve_lore("レンのタルト試食バトルってなに？", entries, settings)
        self.assertIn("レンとの試食バトル", [h["title"] for h in hits_tasting])

    async def test_proactive_cooldown_and_antispam(self) -> None:
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["マスター、今ひまですか？"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()
        base_time = datetime(2026, 11, 28, 20, 0)  # Saturday High

        # Recent interaction 30 min ago -> blocked by 90m cooldown
        self.db.update_runtime_state(
            char["id"],
            last_interaction_at=(base_time - timedelta(minutes=30)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_cool = await engine.evaluate_proactive_once(
            char["id"], now=base_time, rng=lambda: 0.0
        )
        self.assertFalse(res_cool["triggered"])
        self.assertEqual(res_cool["reason"], "cooldown")

        # 100 min ago -> allowed & triggers initial proactive
        self.db.update_runtime_state(
            char["id"],
            last_interaction_at=(base_time - timedelta(minutes=100)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_init = await engine.evaluate_proactive_once(
            char["id"], now=base_time, rng=lambda: 0.01
        )
        self.assertTrue(res_init["triggered"])
        self.assertEqual(res_init["mode"], "initial")

        # 2h (120m) or 5h (300m) after proactive -> blocked before 360m (6h) long-silence window
        for mins in (120, 300):
            res_early_follow = await engine.evaluate_proactive_once(
                char["id"], now=base_time + timedelta(minutes=mins), rng=lambda: 0.01
            )
            self.assertFalse(res_early_follow["triggered"])
            self.assertEqual(res_early_follow["reason"], "followup_window_missed")

        # 6.5h (390m) after proactive -> triggers 1 nudge/worry followup with silence_hours context
        res_follow = await engine.evaluate_proactive_once(
            char["id"], now=base_time + timedelta(minutes=390), rng=lambda: 0.01
        )
        self.assertTrue(res_follow["triggered"])
        self.assertEqual(res_follow["mode"], "followup")
        followup_user_turn = [m for m in fake_llm.calls[-1] if m["role"] == "user"][-1]["content"]
        self.assertIn("催促・心配", followup_user_turn)
        self.assertIn("約6時間", followup_user_turn)

        # unanswered == 2 -> blocked until user replies
        res_limit = await engine.evaluate_proactive_once(
            char["id"], now=base_time + timedelta(minutes=1000), rng=lambda: 0.01
        )
        self.assertFalse(res_limit["triggered"])
        self.assertEqual(res_limit["reason"], "unanswered_limit")

    async def test_fastapi_endpoints_and_websocket(self) -> None:
        app = create_app(db_path=self.db_path)

        # Test REST API via httpx ASGITransport
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            boot = await client.get("/api/bootstrap")
            self.assertEqual(boot.status_code, 200)
            data = boot.json()
            self.assertIn("active_character", data)
            self.assertIn("schedules", data)

            cid = data["active_character"]["id"]
            rag_res = await client.post(
                "/api/lore/search",
                json={"character_id": cid, "query": "ラテアート プラネタリウム ネビュラブレンド"},
            )
            self.assertEqual(rag_res.status_code, 200)
            self.assertTrue(len(rag_res.json()["hits"]) >= 1)

            index_res = await client.get("/")
            self.assertEqual(index_res.status_code, 200)
            self.assertIn("OrcaTalk", index_res.text)

            # Multi-character endpoints: 4 StarlightCafe solo chars + 1 group room = 5 rooms seeded
            char_names = [c["name"] for c in data["characters"]]
            self.assertEqual(len(data["characters"]), 5)
            for required in ("ミナト", "ソラ", "レン", "ハル", "星見カフェ夜番チーム"):
                self.assertIn(required, char_names)

            second_char = data["characters"][1]
            flag_res = await client.patch(
                f"/api/characters/{second_char['id']}/flags",
                json={"is_favorite": True, "is_muted": True},
            )
            self.assertEqual(flag_res.status_code, 200)
            self.assertTrue(flag_res.json()["character"]["is_favorite"])
            self.assertTrue(flag_res.json()["character"]["is_muted"])

            presets_res = await client.get("/api/presets")
            self.assertEqual(presets_res.status_code, 200)
            self.assertEqual(len(presets_res.json()["presets"]), 4)

            imp_res = await client.post("/api/presets/2")
            self.assertEqual(imp_res.status_code, 200)
            chars_after = (await client.get("/api/characters")).json()["characters"]
            self.assertEqual(len(chars_after), 6)

        # Test live WebSocket /ws via uvicorn on ephemeral port
        import json
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        srv_task = asyncio.create_task(server.serve())
        try:
            for _ in range(40):
                if server.started:
                    break
                await asyncio.sleep(0.05)

            async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
                init_raw = await asyncio.wait_for(ws.recv(), timeout=3.0)
                init_msg = json.loads(init_raw)
                self.assertEqual(init_msg["type"], "init_state")
                self.assertIn("active_character", init_msg)
                self.assertGreaterEqual(len(init_msg.get("characters") or []), 4)
                await ws.send(json.dumps({"type": "ping"}))
                pong_raw = await asyncio.wait_for(ws.recv(), timeout=3.0)
                pong = json.loads(pong_raw)
                self.assertEqual(pong["type"], "pong")
        finally:
            server.should_exit = True
            await asyncio.wait_for(srv_task, timeout=5.0)

    async def test_multi_character_unread_and_staggered_proactive(self) -> None:
        chars = self.db.list_characters()
        self.assertGreaterEqual(len(chars), 3)
        c2 = chars[1]

        # Simulate assistant messages for c2 while c1 is active
        self.db.add_message(c2["id"], "assistant", "締切の確認です！", is_read=True, user_seen=False)
        self.db.add_message(c2["id"], "assistant", "忘れないでくださいね。", is_read=True, user_seen=False)

        summaries = self.db.list_character_summaries()
        s2 = next(s for s in summaries if s["id"] == c2["id"])
        self.assertEqual(s2["unread_count"], 2)
        self.assertEqual(s2["last_message"]["content"], "忘れないでくださいね。")
        # c2 has newest message so it sorts first
        self.assertEqual(summaries[0]["id"], c2["id"])

        # Mark seen clears unread count
        self.db.mark_character_seen(c2["id"])
        self.assertEqual(self.db.get_character_unread_count(c2["id"]), 0)

        # Staggered multi-character proactive triggers only 1 character per cycle
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["こんにちは！"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        res = await engine.evaluate_proactive_all(
            now=datetime(2026, 11, 28, 20, 0),
            rng=lambda: 0.01,
        )
        self.assertTrue(res["triggered"])
        self.assertEqual(len(fake_llm.calls), 1)

    async def test_gemma4_thought_tag_stripping_in_stream(self) -> None:
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(
            chunks=[
                "<|chan",
                "nel>thought\nGemma4推論ブロック<channel|>",
                "<think>Qwen推論ブロック</think>",
                "<tho",
                "ught>内部推論：マスターに豆の話をする\n改行あり</thought>",
                "マスター、お疲れ様です。\\",
                "n<|thought|>ここは消す<|/thought|>",
                "コーヒー豆の注文は済んでいますか？",
            ]
        )
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()
        delivered = await engine._stream_and_deliver(
            character_id=char["id"],
            openai_messages=[{"role": "user", "content": "ただいま"}],
            settings=self.db.get_settings(),
        )
        self.assertEqual(
            [m["content"] for m in delivered],
            ["マスター、お疲れ様です。", "コーヒー豆の注文は済んでいますか？"],
        )

    async def test_prompt_static_kv_prefix_and_user_first_alternation(self) -> None:
        from backend.prompt_builder import build_chat_messages

        char = dict(next(c for c in self.db.list_characters() if c["name"] == "ハル"))
        lore = self.db.list_lore(char["id"])
        settings = self.db.get_settings()
        schedules = self.db.get_schedules()

        hist1 = [{"role": "user", "content": "おはようハル"}]
        hist2 = [
            {"role": "user", "content": "おはようハル"},
            {"role": "assistant", "content": "おはようマスター！"},
            {"role": "user", "content": "季節限定のほうじ茶プラネタリウムラテある？"},
        ]

        msgs1, _, _ = await build_chat_messages(
            character=char,
            history=hist1,
            lore_entries=lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 8, 0), schedules),
            settings=settings,
        )
        msgs2, hits2, _ = await build_chat_messages(
            character=char,
            history=hist2,
            lore_entries=lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 20, 15), schedules),
            settings=settings,
        )

        # System prompt + few-shot examples must stay byte-identical across turns/timestamps/RAG queries
        self.assertEqual(msgs1[0]["content"], msgs2[0]["content"])
        self.assertIn("【口調・話し方ルール（厳守）】", msgs1[0]["content"])
        self.assertIn("【厳守事項・キャラ崩壊防止】", msgs1[0]["content"])
        fewshot_len = len(char.get("example_dialogues") or []) * 2
        self.assertEqual(msgs1[1 : 1 + fewshot_len], msgs2[1 : 1 + fewshot_len])
        # Dynamic RAG hit (always_include=False) is appended inside <context> + <reminder> at last user turn
        self.assertTrue(any(not h["always_include"] for h in hits2))
        self.assertIn("季節限定・ほうじ茶プラネタリウムラテ", msgs2[-1]["content"])
        self.assertIn("<context>", msgs2[-1]["content"])
        self.assertIn("想起されたキャラクター記憶", msgs2[-1]["content"])
        self.assertIn("<reminder>", msgs2[-1]["content"])
        self.assertNotIn("季節限定・ほうじ茶プラネタリウムラテ", msgs2[0]["content"])

        # Turn 3 on an unrelated topic must NOT drag Turn 2's lore into RAG hits
        hist3 = hist2 + [
            {"role": "assistant", "content": "あるよ！今ちょうど作ってたところ！"},
            {"role": "user", "content": "レンとタルト試食バトルしたの？"},
            {"role": "assistant", "content": "えへへ、毎回味見させてもらってるんだ〜"},
            {"role": "user", "content": "金曜夜のレコード観望会はいつ？"},
        ]
        _, hits3, _ = await build_chat_messages(
            character=char,
            history=hist3,
            lore_entries=lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 20, 18), schedules),
            settings=settings,
        )
        hit3_titles = [h["title"] for h in hits3]
        self.assertIn("金曜夜のレコード＆観望会", hit3_titles)
        self.assertNotIn("季節限定・ほうじ茶プラネタリウムラテ", hit3_titles)

        # Strict user-first alternation when example_dialogues is empty & history starts with assistant
        char_no_ex = {**char, "example_dialogues": []}
        msgs_alt, _, _ = await build_chat_messages(
            character=char_no_ex,
            history=[
                {"role": "assistant", "content": "店長、書類の提出期限ですよ。"},
                {"role": "user", "content": "ごめん今出す！"},
            ],
            lore_entries=lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 20, 20), schedules),
            settings=settings,
        )
        roles = [m["role"] for m in msgs_alt]
        self.assertEqual(roles[0], "system")
        self.assertEqual(roles[1], "user")
        for a, b in zip(roles[1:], roles[2:]):
            self.assertNotEqual(a, b)

    async def test_talkative_boost_mode_lifecycle(self) -> None:
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["マスター、ちょっと聞いてください！"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()

        # Start 30-min boost targeting active character (fire_immediately=False for deterministic test)
        start_res = await engine.start_boost(
            duration_minutes=30,
            character_id=char["id"],
            interval_minutes=2.0,
            fire_immediately=False,
        )
        self.assertTrue(start_res["status"]["boost_active"])
        self.assertEqual(start_res["status"]["boost_character_id"], char["id"])

        # Recent interaction 3 min ago (<75 min normal cooldown) STILL triggers under boost!
        now = datetime.now()
        self.db.update_runtime_state(
            char["id"],
            last_interaction_at=(now - timedelta(minutes=3)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_all = await engine.evaluate_proactive_all(now=now, rng=lambda: 0.1)
        self.assertTrue(res_all["triggered"])
        self.assertTrue(res_all.get("boost"))
        self.assertEqual(res_all["character_id"], char["id"])

        # After boost_max_unanswered (4), further boost triggers stop
        self.db.update_runtime_state(
            char["id"],
            last_interaction_at=(now - timedelta(minutes=10)).isoformat(),
            proactive_unanswered_count=4,
        )
        res_lim = await engine.evaluate_proactive_once(char["id"], now=now, rng=lambda: 0.1)
        self.assertFalse(res_lim["triggered"])
        self.assertEqual(res_lim["reason"], "boost_unanswered_limit")

        # After boost expires (+60 min), normal 75-min cooldown applies again
        self.db.update_runtime_state(
            char["id"],
            last_interaction_at=(now + timedelta(minutes=40)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_exp = await engine.evaluate_proactive_once(
            char["id"], now=now + timedelta(minutes=60), rng=lambda: 0.01
        )
        self.assertFalse(res_exp["triggered"])
        self.assertEqual(res_exp["reason"], "cooldown")

        # Manual stop + HTTP endpoint check
        stop_res = await engine.stop_boost()
        self.assertFalse(stop_res["status"]["boost_active"])

        app = create_app(db_path=self.db_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r1 = await client.post(
                "/api/boost/start",
                json={"duration_minutes": 15, "character_id": char["id"], "interval_minutes": 3.0, "fire_immediately": False},
            )
            self.assertEqual(r1.status_code, 200)
            self.assertTrue(r1.json()["status"]["boost_active"])

            r2 = await client.post("/api/boost/stop")
            self.assertEqual(r2.status_code, 200)
            self.assertFalse(r2.json()["status"]["boost_active"])

    async def test_qr_generator_and_remote_pairing_auth(self) -> None:
        from backend.qr_gen import encode_qr_matrix, render_qr_png_bytes

        sample_url = "orcatalk://pair?lan=http%3A%2F%2F192.168.1.10%3A8000&remote=https%3A%2F%2Fdemo-abc.trycloudflare.com&code=123456&secret=testsecret123"
        mat = encode_qr_matrix(sample_url)
        self.assertGreaterEqual(len(mat), 21)
        png = render_qr_png_bytes(sample_url)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

        app = create_app(db_path=self.db_path)
        transport = httpx.ASGITransport(app=app)
        remote_headers = {"X-Forwarded-For": "203.0.113.42"}

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Local PC creates pairing session
            pair_res = await client.post("/api/pair/create")
            self.assertEqual(pair_res.status_code, 200)
            pdata = pair_res.json()
            self.assertEqual(len(pdata["code"]), 6)
            self.assertTrue(pdata["qr_png_base64"])

            # Remote access without token is blocked (401), management endpoints blocked (403)
            unauth = await client.get("/api/bootstrap", headers=remote_headers)
            self.assertEqual(unauth.status_code, 401)
            forbidden = await client.post("/api/pair/create", headers=remote_headers)
            self.assertEqual(forbidden.status_code, 403)

            # Wrong secret fails claim
            bad_claim = await client.post(
                "/api/pair/claim",
                json={"code": pdata["code"], "secret": "wrong", "device_name": "TestPhone"},
                headers=remote_headers,
            )
            self.assertEqual(bad_claim.status_code, 400)

            # Valid claim succeeds & issues device_token
            ok_claim = await client.post(
                "/api/pair/claim",
                json={"code": pdata["code"], "secret": pdata["secret"], "device_name": "Pixel 9"},
                headers=remote_headers,
            )
            self.assertEqual(ok_claim.status_code, 200)
            token = ok_claim.json()["device_token"]
            dev_id = ok_claim.json()["device_id"]

            # Remote API works with Bearer token
            authed = await client.get(
                "/api/bootstrap",
                headers={**remote_headers, "Authorization": f"Bearer {token}"},
            )
            self.assertEqual(authed.status_code, 200)

            # Revoking device from local PC immediately blocks future remote requests
            rev = await client.delete(f"/api/pair/devices/{dev_id}")
            self.assertEqual(rev.status_code, 200)
            after_rev = await client.get(
                "/api/bootstrap",
                headers={**remote_headers, "Authorization": f"Bearer {token}"},
            )
            self.assertEqual(after_rev.status_code, 401)

            # Quick-pair (1-tap LAN) without active PC session returns 400
            quick_no_sess = await client.post("/api/pair/quick-claim", json={"device_name": "Pixel"})
            self.assertEqual(quick_no_sess.status_code, 400)

            # Quick-pair is blocked over proxied remote traffic (403)
            p2 = (await client.post("/api/pair/create")).json()
            self.assertTrue(p2["code"])
            quick_remote_blocked = await client.post(
                "/api/pair/quick-claim",
                json={"device_name": "RemoteAttacker"},
                headers=remote_headers,
            )
            self.assertEqual(quick_remote_blocked.status_code, 403)

            # Quick-pair succeeds over direct LAN/localhost when PC pairing dialog session is active
            quick_ok = await client.post(
                "/api/pair/quick-claim",
                json={"device_name": "HomePhone"},
            )
            self.assertEqual(quick_ok.status_code, 200)
            q_data = quick_ok.json()
            self.assertTrue(q_data["device_token"])
            self.assertTrue(q_data["lan_url"])
            # Consumed session cannot be reused
            quick_reused = await client.post("/api/pair/quick-claim", json={"device_name": "Dup"})
            self.assertEqual(quick_reused.status_code, 400)

        # Verify UDP LAN discovery responder on ephemeral port
        import json as _json
        import socket as _sock
        from backend.discovery import DISCOVERY_MAGIC, LanDiscoveryServer, build_discovery_payload

        udp_sock = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
        udp_sock.bind(("127.0.0.1", 0))
        udp_port = udp_sock.getsockname()[1]
        udp_sock.close()

        disc = LanDiscoveryServer(
            payload_builder=lambda: build_discovery_payload(
                remote_status={"lan_url": "http://192.168.1.22:8000", "effective_remote_url": ""},
                pairing_open=True,
            ),
            port=udp_port,
        )
        started = await disc.start()
        self.assertTrue(started)
        try:
            def _udp_roundtrip() -> bytes:
                with _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM) as probe:
                    probe.settimeout(2.0)
                    probe.sendto(DISCOVERY_MAGIC, ("127.0.0.1", udp_port))
                    data, _ = probe.recvfrom(2048)
                    return data

            raw = await asyncio.to_thread(_udp_roundtrip)
            info = _json.loads(raw.decode("utf-8"))
            self.assertEqual(info["app"], "OrcaTalk")
            self.assertEqual(info["lan_url"], "http://192.168.1.22:8000")
            self.assertTrue(info["pairing_open"])
        finally:
            disc.stop()

        # Remote WebSocket auth check on live uvicorn
        import json
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        srv_task = asyncio.create_task(server.serve())
        try:
            for _ in range(40):
                if server.started:
                    break
                await asyncio.sleep(0.05)

            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as c:
                p = (await c.post("/api/pair/create")).json()
                tok = (
                    await c.post(
                        "/api/pair/claim",
                        json={"code": p["code"], "secret": p["secret"], "device_name": "WSPhone"},
                    )
                ).json()["device_token"]

            # Proxied WS without token must fail/close with 4401
            with self.assertRaises(Exception):
                async with websockets.connect(
                    f"ws://127.0.0.1:{port}/ws",
                    **{WS_HEADERS_KW: {"X-Forwarded-For": "203.0.113.42"}},
                ) as ws_bad:
                    await asyncio.wait_for(ws_bad.recv(), timeout=2.0)

            # Proxied WS with Bearer token connects cleanly
            async with websockets.connect(
                f"ws://127.0.0.1:{port}/ws",
                **{WS_HEADERS_KW: {
                    "X-Forwarded-For": "203.0.113.42",
                    "Authorization": f"Bearer {tok}",
                }},
            ) as ws_ok:
                init_msg = json.loads(await asyncio.wait_for(ws_ok.recv(), timeout=2.0))
                self.assertEqual(init_msg["type"], "init_state")
        finally:
            server.should_exit = True
            await asyncio.wait_for(srv_task, timeout=5.0)

    async def test_legacy_db_migration_and_rp_sanitizer(self) -> None:
        import sqlite3
        from backend.chat_engine import _sanitize_bubble

        legacy_path = Path(self._tmp_dir.name) / "legacy.db"
        conn = sqlite3.connect(str(legacy_path))
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE characters (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        subtitle TEXT DEFAULT '',
                        avatar_text TEXT DEFAULT '',
                        avatar_color TEXT DEFAULT '#2391A6',
                        avatar_image TEXT DEFAULT '',
                        user_name TEXT DEFAULT 'あなた',
                        persona TEXT NOT NULL,
                        relationship_stage TEXT DEFAULT '',
                        current_mood TEXT DEFAULT '',
                        current_scenario TEXT DEFAULT '',
                        example_dialogues_json TEXT DEFAULT '[]',
                        topic_seeds_json TEXT DEFAULT '[]',
                        is_active INTEGER DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO characters (name, persona, is_active, created_at)
                    VALUES ('旧キャラ', 'テスト人格', 1, '2026-01-01T00:00:00')
                    """
                )
        finally:
            conn.close()

        migrated_db = Database(legacy_path)
        active = migrated_db.get_active_character()
        self.assertEqual(active["speech_style"], "")
        self.assertEqual(active["ng_rules"], "")
        self.assertEqual(active["author_note"], "")

        updated = migrated_db.update_character(
            active["id"],
            {
                "speech_style": "敬語維持",
                "ng_rules": "タメ口禁止",
                "author_note": "[リマインダー]",
            },
        )
        self.assertIsNotNone(updated)
        self.assertEqual(updated["speech_style"], "敬語維持")
        self.assertEqual(updated["ng_rules"], "タメ口禁止")
        self.assertEqual(updated["author_note"], "[リマインダー]")

        # Sanitizer strips stage directions and leaked tags without hurting normal speech
        self.assertEqual(_sanitize_bubble("（ため息をつく）"), "")
        self.assertEqual(_sanitize_bubble("*赤面する*"), "")
        self.assertEqual(_sanitize_bubble("「マスター、お疲れ様です。」"), "マスター、お疲れ様です。")
        self.assertEqual(
            _sanitize_bubble("*少し照れながら* そ、そんなことありませんよ！"),
            "そ、そんなことありませんよ！",
        )
        self.assertEqual(
            _sanitize_bubble("カフェ（屋上テラス）の在庫ですからね。"),
            "カフェ（屋上テラス）の在庫ですからね。",
        )

        # Prompt tag stripping in stream
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(
            chunks=[
                "<context>不要コンテキスト</context>",
                "（深くため息をついて）\n",
                "*電卓を叩きながら* ",
                "マスター、それは裏メニューですよ！\n",
                "<reminder>プロンプト漏れ</reminder>",
                "ちゃんと温度計を見てくださいね。",
            ]
        )
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()
        delivered = await engine._stream_and_deliver(
            character_id=char["id"],
            openai_messages=[{"role": "user", "content": "裏メニュー頼みたい"}],
            settings=self.db.get_settings(),
        )
        self.assertEqual(
            [m["content"] for m in delivered],
            ["マスター、それは裏メニューですよ！", "ちゃんと温度計を見てくださいね。"],
        )

    async def test_group_chat_multichar_prompt_streaming_and_api(self) -> None:
        from backend.prompt_builder import build_chat_messages

        chars = self.db.list_characters()
        gdd = next((c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group")), None)
        self.assertIsNotNone(gdd)
        self.assertEqual(len(gdd["member_ids"]), 4)

        members = self.db.get_group_members(gdd["id"])
        self.assertEqual(
            [m["name"] for m in members],
            ["ミナト", "ソラ", "レン", "ハル"],
        )

        # Build group chat prompt -> static system prompt contains all 4 member cards & format rules
        lore = self.db.list_lore(gdd["id"])
        for gm in members:
            for le in self.db.list_lore(int(gm["id"])):
                lore.append({**le, "_owner_name": gm["name"]})

        msgs, _, _ = await build_chat_messages(
            character=gdd,
            history=[{"role": "user", "content": "今夜の営業準備どう？"}],
            lore_entries=lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 20, 0), self.db.get_schedules()),
            settings=self.db.get_settings(),
            group_members=members,
        )
        sys_txt = msgs[0]["content"]
        self.assertIn("ミナト", sys_txt)
        self.assertIn("ソラ", sys_txt)
        self.assertIn("メンバー名: 台詞", sys_txt)

        # Stream group multi-speaker reply through ChatEngine and confirm distinct sender IDs & avatars
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(
            chunks=[
                "ハル: マスター聞いてよ！新作ラテアート決まったんだ！\n",
                "レン: ハル、泡立てる前にキッチン片付けてくれ。\n",
                "ソラ: 屋上の望遠鏡もピント合わせ完了です！\n",
                "ミナト: よし、じゃあそろそろ開店にしようか。",
            ]
        )
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        delivered = await engine._stream_and_deliver(
            character_id=gdd["id"],
            openai_messages=msgs,
            settings=self.db.get_settings(),
            group_members=members,
        )
        self.assertEqual(len(delivered), 4)
        self.assertEqual(
            [m["sender_name"] for m in delivered],
            ["ハル", "レン", "ソラ", "ミナト"],
        )
        self.assertEqual(
            [m["content"] for m in delivered],
            [
                "マスター聞いてよ！新作ラテアート決まったんだ！",
                "ハル、泡立てる前にキッチン片付けてくれ。",
                "屋上の望遠鏡もピント合わせ完了です！",
                "よし、じゃあそろそろ開店にしようか。",
            ],
        )
        typing_senders = [e.get("sender_name") for e in ws.events if e["type"] == "typing" and e["status"]]
        self.assertEqual(typing_senders, ["ハル", "レン", "ソラ", "ミナト"])

        # Custom group creation & update API test
        minato = next(c for c in chars if c["name"] == "ミナト")
        sora = next(c for c in chars if c["name"] == "ソラ")
        ren = next(c for c in chars if c["name"] == "レン")
        app = create_app(db_path=self.db_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            grp_res = await client.post(
                "/api/groups",
                json={"name": "屋上観測ミーティング", "member_ids": [minato["id"], sora["id"]], "activate": False},
            )
            self.assertEqual(grp_res.status_code, 200)
            grp = grp_res.json()["character"]
            self.assertTrue(grp["is_group"])
            self.assertEqual(grp["member_ids"], [minato["id"], sora["id"]])

            upd_res = await client.put(
                f"/api/groups/{grp['id']}/members",
                json={"member_ids": [minato["id"], sora["id"], ren["id"]]},
            )
            self.assertEqual(upd_res.status_code, 200)
            self.assertEqual(len(upd_res.json()["character"]["member_ids"]), 3)

    async def test_all_characters_rag_kana_and_fewshots(self) -> None:
        from backend.prompt_builder import build_chat_messages

        chars = self.db.list_characters()
        settings = self.db.get_settings()
        schedules = self.db.get_schedules()
        solo_names = ("ミナト", "ソラ", "レン", "ハル")

        import base64 as _b64

        for name in solo_names:
            c = next((x for x in chars if x["name"] == name), None)
            self.assertIsNotNone(c, f"Missing solo character {name}")
            self.assertGreaterEqual(len(c.get("example_dialogues") or []), 1)
            self.assertGreaterEqual(len(self.db.list_lore(c["id"])), 3)
            av = c.get("avatar_image") or ""
            self.assertTrue(av.startswith("data:image/png;base64,"), f"{name} missing PNG avatar_image")
            raw = _b64.b64decode(av.split(",", 1)[1])
            self.assertTrue(raw.startswith(b"\x89PNG"), f"{name} invalid PNG bytes")

        expected_hits = [
            ("ミナト", "雨の日限定のケニア飲みたいな", "雨の日限定の深煎りケニア"),
            ("ミナト", "ねびゅらぶれんどってどんなコーヒー？", "看板メニュー・ネビュラブレンド"),
            ("ソラ", "金曜夜のレコード観望会楽しみ", "金曜夜のレコード＆観望会"),
            ("レン", "夜空のレアチーズタルトまだある？", "季節限定・夜空のレアチーズタルト"),
            ("ハル", "ほうじ茶プラネタリウムラテ作って！", "季節限定・ほうじ茶プラネタリウムラテ"),
        ]
        for cname, query, expected_title in expected_hits:
            target = next(c for c in chars if c["name"] == cname)
            hits = await retrieve_lore(query, self.db.list_lore(target["id"]), settings)
            titles = [h["title"] for h in hits]
            self.assertIn(expected_title, titles, f"[{cname}] Q={query!r} -> got {titles}")

        grp = next((c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group")), None)
        self.assertIsNotNone(grp)
        gav = grp.get("avatar_image") or ""
        self.assertTrue(gav.startswith("data:image/png;base64,"))
        members = self.db.get_group_members(grp["id"])
        self.assertEqual(len(members), 4)
        g_lore = self.db.list_lore(grp["id"])
        for gm in members:
            for le in self.db.list_lore(int(gm["id"])):
                g_lore.append({**le, "_owner_name": gm["name"]})
        msgs, _, _ = await build_chat_messages(
            character=grp,
            history=[{"role": "user", "content": "今夜の観測会とネビュラブレンド楽しみ！"}],
            lore_entries=g_lore,
            schedule_ctx=evaluate_schedule(datetime(2026, 11, 29, 20, 0), schedules),
            settings=settings,
            group_members=members,
        )
        self.assertIn("星見カフェ夜番チーム", msgs[0]["content"])

    async def test_haru_speech_user_interrupt_stops_stale_bubbles_and_replies(self) -> None:
        ws = DummyWSManager()
        bubble1_sent = asyncio.Event()

        class MidSpeechFakeLLM:
            def __init__(self) -> None:
                self.calls: list[list[dict[str, str]]] = []
                self.turn = 0

            async def stream_chat_completions(self, messages, settings):
                self.calls.append(messages)
                self.turn += 1
                if self.turn == 1:
                    yield "まず1つ目です。\n"
                    yield "2つ目の話題です。\n"
                    yield "3つ目の話題です。"
                else:
                    yield "あっ、すみません！すぐ確認しますね！"

            async def get_embedding(self, text, settings):
                return None

        # Fire event as soon as bubble 1 is broadcast
        orig_broadcast = ws.broadcast

        async def _watch_broadcast(payload: dict) -> None:
            await orig_broadcast(payload)
            if (
                payload.get("type") == "message"
                and payload["message"].get("content") == "まず1つ目です。"
            ):
                bubble1_sent.set()

        ws.broadcast = _watch_broadcast  # type: ignore[method-assign]
        fake_llm = MidSpeechFakeLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda text: 0.02 if "まず1つ目" in text else 0.45,
            inter_bubble_gap_fn=lambda: 0.05,
        )
        char = self.db.get_active_character()

        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.05, False)):
            await engine.handle_user_message(char["id"], "さっきの件なんだけど")
            await asyncio.wait_for(bubble1_sent.wait(), timeout=3.0)
            # Send follow-up right while character is typing bubble 2
            await engine.handle_user_message(char["id"], "ごめん、急ぎの用事ができた！")
            task = engine._pending_read_tasks.get(char["id"])
            if task is not None:
                await asyncio.wait_for(task, timeout=5.0)

        self.assertEqual(len(fake_llm.calls), 2)
        msgs = self.db.get_messages(char["id"])
        contents = [m["content"] for m in msgs]
        self.assertIn("まず1つ目です。", contents)
        self.assertNotIn("2つ目の話題です。", contents)
        self.assertNotIn("3つ目の話題です。", contents)
        self.assertIn("ごめん、急ぎの用事ができた！", contents)
        self.assertIn("あっ、すみません！すぐ確認しますね！", contents)
        self.assertEqual(self.db.get_unread_user_messages(char["id"]), [])
        self.assertFalse(engine.typing_state.get(char["id"], False))

        last_user_in_call2 = [m for m in fake_llm.calls[1] if m["role"] == "user"][-1]["content"]
        self.assertIn("割り込み状況", last_user_in_call2)
        self.assertIn("ごめん、急ぎの用事ができた！", last_user_in_call2)

        typing_events = [e["status"] for e in ws.events if e["type"] == "typing"]
        self.assertFalse(typing_events[-1])

    async def test_pre_first_bubble_interrupt_merges_without_stale_output(self) -> None:
        ws = DummyWSManager()
        call1_started = asyncio.Event()

        class SlowPrefillLLM:
            def __init__(self) -> None:
                self.calls: list[list[dict[str, str]]] = []
                self.turn = 0

            async def stream_chat_completions(self, messages, settings):
                self.calls.append(messages)
                self.turn += 1
                if self.turn == 1:
                    call1_started.set()
                    await asyncio.sleep(1.0)
                    yield "古い返信です"
                else:
                    yield "M1もM2も両方まとめて読みました！"

            async def get_embedding(self, text, settings):
                return None

        fake_llm = SlowPrefillLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()

        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.05, False)):
            await engine.handle_user_message(char["id"], "M1: 最初の用事")
            await asyncio.wait_for(call1_started.wait(), timeout=3.0)
            await engine.handle_user_message(char["id"], "M2: 追加の用事！")
            task = engine._pending_read_tasks.get(char["id"])
            if task is not None:
                await asyncio.wait_for(task, timeout=5.0)

        self.assertEqual(len(fake_llm.calls), 2)
        msgs = self.db.get_messages(char["id"])
        contents = [m["content"] for m in msgs]
        self.assertNotIn("古い返信です", contents)
        self.assertEqual(
            [m["content"] for m in msgs if m["role"] == "assistant"],
            ["M1もM2も両方まとめて読みました！"],
        )
        self.assertEqual(self.db.get_unread_user_messages(char["id"]), [])
        call2_user = [m for m in fake_llm.calls[1] if m["role"] == "user"][-1]["content"]
        self.assertIn("M1: 最初の用事", call2_user)
        self.assertIn("M2: 追加の用事！", call2_user)
        self.assertNotIn("割り込み状況", call2_user)

    async def test_interrupt_during_proactive_delivery_replies_and_does_not_count_unanswered(self) -> None:
        ws = DummyWSManager()
        pro_bubble1_sent = asyncio.Event()

        class ProactiveInterruptLLM:
            def __init__(self) -> None:
                self.calls: list[list[dict[str, str]]] = []
                self.turn = 0

            async def stream_chat_completions(self, messages, settings):
                self.calls.append(messages)
                self.turn += 1
                if self.turn == 1:
                    yield "マスター、お時間ありますか？\n"
                    yield "実は相談したいことが…"
                else:
                    yield "わっ、ちょうどよかった！今話せますか？"

            async def get_embedding(self, text, settings):
                return None

        orig_broadcast = ws.broadcast

        async def _watch(payload: dict) -> None:
            await orig_broadcast(payload)
            if (
                payload.get("type") == "message"
                and payload["message"].get("content") == "マスター、お時間ありますか？"
            ):
                pro_bubble1_sent.set()

        ws.broadcast = _watch  # type: ignore[method-assign]
        fake_llm = ProactiveInterruptLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda text: 0.02 if "お時間" in text else 0.45,
            inter_bubble_gap_fn=lambda: 0.04,
        )
        char = self.db.get_active_character()

        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.05, False)):
            pro_task = asyncio.create_task(engine.trigger_proactive_now(char["id"], mode="initial"))
            await asyncio.wait_for(pro_bubble1_sent.wait(), timeout=3.0)
            await engine.handle_user_message(char["id"], "今ちょうど空いてるよ！")
            await asyncio.wait_for(pro_task, timeout=5.0)
            read_task = engine._pending_read_tasks.get(char["id"])
            if read_task is not None:
                await asyncio.wait_for(read_task, timeout=5.0)

        self.assertEqual(len(fake_llm.calls), 2)
        contents = [m["content"] for m in self.db.get_messages(char["id"])]
        self.assertIn("マスター、お時間ありますか？", contents)
        self.assertNotIn("実は相談したいことが…", contents)
        self.assertIn("今ちょうど空いてるよ！", contents)
        self.assertIn("わっ、ちょうどよかった！今話せますか？", contents)
        self.assertEqual(self.db.get_unread_user_messages(char["id"]), [])
        self.assertEqual(self.db.get_runtime_state(char["id"])["proactive_unanswered_count"], 0)

    async def test_followup_debounce_and_realistic_timing_and_time_gap_context(self) -> None:
        from backend.prompt_builder import build_chat_messages
        from backend.schedule import (
            calculate_inter_bubble_gap,
            calculate_reading_pause,
            calculate_typing_delay,
        )

        # Timing helpers sanity
        short_t = calculate_typing_delay("えっ！？")
        hesitant_t = calculate_typing_delay("えっと……その件については少し考えさせてください……")
        self.assertTrue(0.55 <= short_t <= 4.2)
        self.assertGreater(hesitant_t, short_t)
        self.assertTrue(0.35 <= calculate_reading_pause(["こんにちは", "元気？"], False) <= 2.1)
        self.assertTrue(0.08 <= calculate_reading_pause(["あ"], True) <= 0.2)
        self.assertTrue(0.2 <= calculate_inter_bubble_gap("うん！", "了解！") <= 1.2)
        self.assertTrue(0.45 <= calculate_inter_bubble_gap("あ", "い", speaker_changed=True) <= 1.05)

        # Follow-up debounce extends read timer & batches rapid burst into 1 call with count note
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["全部読みましたよ！"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
        )
        char = self.db.get_active_character()
        with (
            patch("backend.chat_engine.calculate_read_lag", return_value=(0.14, False)),
            patch("backend.chat_engine.calculate_followup_debounce", return_value=0.18),
        ):
            await engine.handle_user_message(char["id"], "1通目")
            await asyncio.sleep(0.07)
            await engine.handle_user_message(char["id"], "2通目")
            await asyncio.sleep(0.07)
            # Still waiting because debounce extended deadline!
            self.assertEqual(len(self.db.get_unread_user_messages(char["id"])), 2)
            await engine.handle_user_message(char["id"], "3通目")
            task = engine._pending_read_tasks[char["id"]]
            await asyncio.wait_for(task, timeout=5.0)

        self.assertEqual(len(fake_llm.calls), 1)
        user_turn = [m for m in fake_llm.calls[0] if m["role"] == "user"][-1]["content"]
        self.assertIn("3件メッセージ", user_turn)

        # Time-gap context injection preserves static prefix
        lore = self.db.list_lore(char["id"])
        settings = self.db.get_settings()
        schedules = self.db.get_schedules()
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 14, 0), schedules)

        msgs_4h, _, _ = await build_chat_messages(
            character=char,
            history=[
                {"role": "user", "content": "おつかれ", "created_at": "2026-11-30T09:59:00"},
                {"role": "assistant", "content": "また後でね", "created_at": "2026-11-30T10:00:00"},
                {"role": "user", "content": "ただいま", "created_at": "2026-11-30T14:00:00"},
            ],
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            was_interrupted=True,
            batched_user_count=2,
        )
        self.assertIn("約4時間ぶり", msgs_4h[-1]["content"])
        self.assertIn("割り込み状況", msgs_4h[-1]["content"])
        self.assertIn("2件メッセージ", msgs_4h[-1]["content"])

        msgs_2d, _, _ = await build_chat_messages(
            character=char,
            history=[
                {"role": "user", "content": "またね", "created_at": "2026-11-28T09:59:00"},
                {"role": "assistant", "content": "おやすみ", "created_at": "2026-11-28T10:00:00"},
                {"role": "user", "content": "久しぶり！", "created_at": "2026-11-30T14:00:00"},
            ],
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
        )
        self.assertIn("約2日ぶり", msgs_2d[-1]["content"])
        self.assertEqual(msgs_4h[0]["content"], msgs_2d[0]["content"])
        fs_len = len(char.get('example_dialogues') or []) * 2
        self.assertEqual(msgs_4h[1 : 1 + fs_len], msgs_2d[1 : 1 + fs_len])

    async def test_remote_status_bootstrap_sync_and_ws_broadcast(self) -> None:
        from backend.remote_access import RemoteAccessManager

        mgr = RemoteAccessManager(port=8000)
        st_default = mgr.get_status(self.db.get_settings())
        self.assertIsInstance(st_default["cloudflared_available"], bool)
        self.assertEqual(st_default["tunnel_mode"], "none")
        self.assertFalse(st_default["keep_awake_active"])
        self.assertTrue(st_default["auto_start_tunnel"])
        self.assertTrue(st_default["keep_pc_awake_remote"])
        self.assertFalse(st_default["has_tunnel_token"])

        st_token = mgr.get_status(
            {
                **self.db.get_settings(),
                "remote_public_url": "https://orca.example.com",
                "cloudflare_tunnel_token": "secret-token-never-exposed",
            }
        )
        self.assertTrue(st_token["has_tunnel_token"])
        self.assertNotIn("secret-token-never-exposed", str(st_token))
        self.assertEqual(st_token["tunnel_mode"], "custom")
        self.assertEqual(st_token["effective_remote_url"], "https://orca.example.com")

        # Verify /api/bootstrap and WS init_state & remote_updated broadcast
        app = create_app(db_path=self.db_path)
        import json
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        srv_task = asyncio.create_task(server.serve())
        try:
            for _ in range(40):
                if server.started:
                    break
                await asyncio.sleep(0.05)

            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
                boot0 = (await client.get("/api/bootstrap")).json()
                self.assertIn("remote_url", boot0)
                self.assertIn("remote", boot0)

            async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
                init_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                self.assertEqual(init_msg["type"], "init_state")
                self.assertIn("remote_url", init_msg)
                self.assertIn("remote", init_msg)

                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
                    await client.put(
                        "/api/settings",
                        json={"remote_public_url": "https://outdoor.example.org"},
                    )
                    boot1 = (await client.get("/api/bootstrap")).json()
                    self.assertEqual(boot1["remote_url"], "https://outdoor.example.org")

                events = []
                for _ in range(3):
                    raw = await asyncio.wait_for(ws.recv(), timeout=3.0)
                    ev = json.loads(raw)
                    events.append(ev)
                    if ev.get("type") == "remote_updated":
                        break
                rem_ev = next((e for e in events if e.get("type") == "remote_updated"), None)
                self.assertIsNotNone(rem_ev)
                self.assertEqual(rem_ev["remote_url"], "https://outdoor.example.org")
        finally:
            server.should_exit = True
            await asyncio.wait_for(srv_task, timeout=5.0)

    async def test_proactive_global_cooldown_unanswered_cap_and_reason_seeds(self) -> None:
        from backend.prompt_builder import _pick_topic_seed, build_chat_messages

        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["マスター、豆の在庫確認をお願いできますか？"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        chars = self.db.list_characters()
        base_time = datetime(2026, 11, 28, 20, 0)  # Saturday High

        settings = self.db.get_settings()
        self.assertEqual(settings["proactive_check_interval_seconds"], 30)
        self.assertNotIn("proactive_global_cooldown_minutes", settings)
        self.assertNotIn("proactive_max_concurrent_unanswered_rooms", settings)

        # 1. No cross-character restriction: even if chars[0..2] sent proactive 20m ago (unanswered=1),
        #    every remaining eligible character can trigger without any global cooldown or cap!
        for c in chars[:3]:
            self.db.update_runtime_state(
                c["id"],
                last_proactive_at=(base_time - timedelta(minutes=20)).isoformat(),
                last_interaction_at=(base_time - timedelta(minutes=20)).isoformat(),
                proactive_unanswered_count=1,
            )
        res_no_cap = await engine.evaluate_proactive_all(now=base_time, rng=lambda: 0.0)
        self.assertTrue(res_no_cap["triggered"])
        self.assertEqual(res_no_cap["mode"], "initial")
        self.assertNotIn(res_no_cap["character_id"], [c["id"] for c in chars[:3]])

        # 2. 6h+ silence self-fire: when chars[0] reaches 7h (420m), evaluate_proactive_all prioritizes & self-fires it
        self.db.update_runtime_state(
            chars[0]["id"],
            last_proactive_at=(base_time - timedelta(minutes=420)).isoformat(),
            last_interaction_at=(base_time - timedelta(minutes=420)).isoformat(),
            proactive_unanswered_count=1,
        )
        res_selffire = await engine.evaluate_proactive_all(now=base_time, rng=lambda: 0.01)
        self.assertTrue(res_selffire["triggered"])
        self.assertEqual(res_selffire["mode"], "followup")
        self.assertEqual(res_selffire["character_id"], chars[0]["id"])

        # 3. _pick_topic_seed uses character-specific errand seeds exclusively when present
        sched_ctx = evaluate_schedule(base_time, self.db.get_schedules())
        target_char = next(c for c in self.db.list_characters() if c["name"] == "ハル")
        char_seeds = set(target_char.get("topic_seeds") or [])
        for _ in range(15):
            picked = _pick_topic_seed(target_char, sched_ctx)
            self.assertIn(picked, char_seeds)

        # 5. build_chat_messages supports errand-first, casual "just wanted to talk", & 6h+ followup
        msgs_errand, _, _ = await build_chat_messages(
            character=target_char,
            history=[],
            lore_entries=self.db.list_lore(target_char["id"]),
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="initial",
            proactive_casual=False,
        )
        self.assertIn("具体的な用件・相談・報告", msgs_errand[-1]["content"])

        msgs_casual, _, _ = await build_chat_messages(
            character=target_char,
            history=[],
            lore_entries=self.db.list_lore(target_char["id"]),
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="initial",
            proactive_casual=True,
        )
        self.assertIn("特に用事があるわけじゃないけど、ちょっと話したくて", msgs_casual[-1]["content"])

        msgs_follow, _, _ = await build_chat_messages(
            character=target_char,
            history=[{"role": "assistant", "content": "領収書の確認をお願いします。"}],
            lore_entries=self.db.list_lore(target_char["id"]),
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="followup",
            silence_hours=7,
        )
        self.assertIn("約7時間", msgs_follow[-1]["content"])
        self.assertIn("催促・心配", msgs_follow[-1]["content"])

    async def test_group_memory_injected_into_solo_prompt_and_preserves_kv_prefix(self) -> None:
        from backend.prompt_builder import build_chat_messages

        chars = self.db.list_characters()
        target_char = next(c for c in chars if c["name"] == "ミナト")
        sora_char = next(c for c in chars if c["name"] == "ソラ")
        grp = self.db.create_group(
            {
                "name": "カフェ夜番ミーティング",
                "member_ids": [target_char["id"], sora_char["id"]],
                "activate": False,
            }
        )
        self.db.add_message(
            grp["id"], "user", "今夜の屋上観望会の準備どうなった？", created_at="2026-11-30T14:10:00"
        )
        self.db.add_message(
            grp["id"],
            "assistant",
            "望遠鏡のチェックは終わっていますよ。",
            sender_character_id=target_char["id"],
            created_at="2026-11-30T14:11:00",
        )
        self.db.add_message(
            grp["id"],
            "assistant",
            "ミナトさん、コーヒー豆の在庫表も用意しましょうか？",
            sender_character_id=sora_char["id"],
            created_at="2026-11-30T14:12:00",
        )

        # Ensure Minato belongs to the newly created group
        groups = self.db.get_groups_for_character(target_char["id"])
        self.assertIn(grp["id"], [g["id"] for g in groups])
        memories = self.db.get_group_memories_for_character(target_char["id"], limit_per_group=20)
        self.assertEqual(len(memories), 1)
        self.assertEqual(len(memories[0]["messages"]), 3)

        settings = self.db.get_settings()
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 19, 0), self.db.get_schedules())
        lore = self.db.list_lore(target_char["id"])

        msgs_without, _, _ = await build_chat_messages(
            character=target_char,
            history=[{"role": "user", "content": "屋上観望会の件どうなった？"}],
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings={**settings, "share_group_memory_to_solo": False},
            group_memories=memories,
        )
        msgs_with, _, _ = await build_chat_messages(
            character=target_char,
            history=[{"role": "user", "content": "屋上観望会の件どうなった？"}],
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            group_memories=memories,
        )

        # KV-cache static system prompt must stay 100% byte-identical
        self.assertEqual(msgs_without[0]["content"], msgs_with[0]["content"])
        self.assertNotIn("カフェ夜番ミーティング", msgs_without[-1]["content"])

        ctx_block = msgs_with[-1]["content"]
        self.assertIn("カフェ夜番ミーティング", ctx_block)
        self.assertIn("あなた: 望遠鏡のチェックは終わっていますよ。", ctx_block)
        self.assertIn("ソラ:", ctx_block)
        self.assertIn("名前: 台詞」形式は使わず", ctx_block)

    async def test_attachment_directive_parsing_and_leak_sanitization(self) -> None:
        from backend.attachments import (
            clean_generated_file_content,
            detect_attachment_intent,
            extract_file_directive,
            sanitize_filename,
        )
        from backend.chat_engine import _sanitize_bubble

        fname, ext = sanitize_filename("../../evil_script.exe", default_ext=".txt")
        self.assertEqual(ext, ".txt")
        self.assertEqual(fname, "evil_script.txt")
        self.assertNotIn("..", fname)
        self.assertNotIn("/", fname)

        clean, d1 = extract_file_directive(
            "チェックリストを作りましたよ！ [FILE: 予算_確認.md | 今月の領収書まとめ]"
        )
        self.assertEqual(clean, "チェックリストを作りましたよ！")
        self.assertIsNotNone(d1)
        self.assertEqual(d1["filename"], "予算_確認.md")
        self.assertEqual(d1["ext"], ".md")
        self.assertEqual(d1["purpose"], "今月の領収書まとめ")

        # Truncated/leaked directive must never survive sanitization
        clean_leak, d_none = extract_file_directive("まとめますね [FILE: 未完のタグ")
        self.assertIsNone(d_none)
        self.assertEqual(clean_leak, "まとめますね")
        self.assertEqual(_sanitize_bubble("[FILE: 漏れ"), "")

        doc = clean_generated_file_content(
            "<thought>secret</thought>\nはい、作成しました。\n```markdown\n# 見出し\n- 項目1\n```",
            ext=".md",
        )
        self.assertEqual(doc, "# 見出し\n- 項目1")

        is_hint, is_exp, pref = detect_attachment_intent("買い物メモをtxtファイルで送って")
        self.assertTrue(is_hint)
        self.assertTrue(is_exp)
        self.assertEqual(pref, ".txt")

    async def test_two_stage_attachment_delivery_and_history_stub(self) -> None:
        from backend.prompt_builder import build_chat_messages

        class TwoStageLLM:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            async def stream_chat_completions(self, messages: list[dict[str, str]], settings: dict[str, Any]):
                self.calls.append({"messages": messages, "settings": settings})
                if len(self.calls) == 1:
                    yield "マスター、備品のチェックリストをまとめました！\n"
                    yield "[FILE: 備品チェック.md | 今月の備品購入チェックリスト]"
                else:
                    yield "```markdown\n# 備品チェック\n- [ ] 電卓用電池\n- [ ] コピー用紙\n```"

        ws = DummyWSManager()
        llm = TwoStageLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        target_char = next(c for c in self.db.list_characters() if c["name"] == "ハル")
        settings = {**self.db.get_settings(), "debug_fast_mode": True}
        self.db.update_settings(settings)

        await engine.handle_user_message(target_char["id"], "備品チェックリストをmdファイルで送って")
        task = engine._pending_read_tasks.get(target_char["id"])
        if task:
            await asyncio.wait_for(task, timeout=10.0)

        self.assertEqual(len(llm.calls), 2)
        stage2_sys = llm.calls[1]["messages"][0]["content"]
        self.assertIn("備品チェック.md", stage2_sys)

        msgs = self.db.get_messages(target_char["id"], limit=20)
        att_msgs = [m for m in msgs if (m.get("metadata") or {}).get("attachment")]
        self.assertEqual(len(att_msgs), 1)
        att_meta = att_msgs[0]["metadata"]["attachment"]
        self.assertEqual(att_meta["filename"], "備品チェック.md")
        self.assertIn("備品チェック", att_meta["summary"])

        # API JSON + download + auth guard verification
        app = create_app(db_path=self.db_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Remote traffic without bearer must be 401
            r_unauth = await client.get(
                f"/api/attachments/{att_meta['id']}",
                headers={"X-Forwarded-For": "203.0.113.50"},
            )
            self.assertEqual(r_unauth.status_code, 401)

            r_json = await client.get(f"/api/attachments/{att_meta['id']}")
            self.assertEqual(r_json.status_code, 200)
            self.assertEqual(r_json.json()["content"], "# 備品チェック\n- [ ] 電卓用電池\n- [ ] コピー用紙")

            r_dl = await client.get(f"/api/attachments/{att_meta['id']}?download=1")
            self.assertEqual(r_dl.status_code, 200)
            self.assertIn("attachment; filename*=UTF-8''", r_dl.headers.get("content-disposition", ""))

            # Next turn uses compact stub in history, and recalls excerpt only when asked about the file
            sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 20, 0), self.db.get_schedules())
            next_hist = self.db.get_messages(target_char["id"], limit=20) + [
                {"role": "user", "content": "ありがとう！ちなみに今日の晩ご飯なににする？"}
            ]
            casual_prompt, _, _ = await build_chat_messages(
                character=target_char,
                history=next_hist,
                lore_entries=self.db.list_lore(target_char["id"]),
                schedule_ctx=sched_ctx,
                settings=settings,
                attachment_excerpt_fn=engine._read_attachment_excerpt,
            )
            joined_casual = "\n".join(m["content"] for m in casual_prompt[1:])
            self.assertIn("添付ファイル「備品チェック.md」を送信済み", joined_casual)
            self.assertNotIn("電卓用電池", joined_casual)

            recall_hist = self.db.get_messages(target_char["id"], limit=20) + [
                {"role": "user", "content": "さっきの備品チェックの中身を教えて"}
            ]
            recall_prompt, _, _ = await build_chat_messages(
                character=target_char,
                history=recall_hist,
                lore_entries=self.db.list_lore(target_char["id"]),
                schedule_ctx=sched_ctx,
                settings=settings,
                attachment_excerpt_fn=engine._read_attachment_excerpt,
            )
            self.assertIn("電卓用電池", recall_prompt[-1]["content"])

            # DELETE /api/messages cleans up DB attachments and disk files
            del_res = await client.delete(f"/api/messages?character_id={target_char['id']}")
            self.assertEqual(del_res.status_code, 200)
            r_gone = await client.get(f"/api/attachments/{att_meta['id']}")
            self.assertEqual(r_gone.status_code, 404)

    async def test_explicit_file_request_fallback_safety_net(self) -> None:
        class ForgetfulStage1LLM:
            def __init__(self) -> None:
                self.calls = 0

            async def stream_chat_completions(self, messages: list[dict[str, str]], settings: dict[str, Any]):
                self.calls += 1
                if self.calls == 1:
                    yield "はい、今すぐメモにまとめて送りますね。"
                else:
                    yield "買い物リスト\n- 牛乳\n- 卵"

        ws = DummyWSManager()
        llm = ForgetfulStage1LLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        ren_char = next(c for c in self.db.list_characters() if c["name"] == "レン")
        settings = {**self.db.get_settings(), "debug_fast_mode": True}
        self.db.update_settings(settings)

        await engine.handle_user_message(ren_char["id"], "買い物リストをtxtファイルで送って")
        task = engine._pending_read_tasks.get(ren_char["id"])
        if task:
            await asyncio.wait_for(task, timeout=5.0)

        self.assertEqual(llm.calls, 2)
        msgs = self.db.get_messages(ren_char["id"], limit=10)
        att_msgs = [m for m in msgs if (m.get("metadata") or {}).get("attachment")]
        self.assertEqual(len(att_msgs), 1)
        self.assertTrue(att_msgs[0]["metadata"]["attachment"]["filename"].endswith(".txt"))

    async def test_cross_character_request_action_and_thankyou_relay(self) -> None:
        from backend.prompt_builder import build_chat_messages

        class RelayScenarioLLM:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            async def stream_chat_completions(self, messages: list[dict[str, str]], settings: dict[str, Any]):
                self.calls.append({"messages": messages, "settings": settings})
                sys_txt = messages[0]["content"]
                if "ハル" in sys_txt and "お礼・感謝" in messages[-1]["content"]:
                    yield "マスター、さっきレンから「マスターに気遣われた」って聞きました！\n"
                    yield "注意してくれて本当にありがとうございます！"
                elif "ハル" in sys_txt:
                    yield "マスター、パティシエのレンが深夜まで新作タルトの試作を続けて休んでないんです。\n"
                    yield "あたしから言っても聞かないので、マスターから少し休むよう伝えてもらえませんか？"
                else:
                    yield "ああ……マスターが言うなら、少し休憩して休むことにするよ。"

        ws = DummyWSManager()
        llm = RelayScenarioLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        self.db.update_settings({"debug_fast_mode": True})

        chars = self.db.list_characters()
        haru_char = next(c for c in chars if c["name"] == "ハル")
        ren_target = next(c for c in chars if c["name"] == "レン")

        # 1. Haru asks user to remind パティシエ (alias -> レン)
        await engine.handle_user_message(haru_char["id"], "カフェのみんなは元気？")
        t_haru = engine._pending_read_tasks.get(haru_char["id"])
        if t_haru:
            await asyncio.wait_for(t_haru, timeout=10.0)

        open_reqs = self.db.get_open_requests_for_target(ren_target["id"])
        self.assertEqual(len(open_reqs), 1)
        self.assertEqual(open_reqs[0]["from_character_id"], haru_char["id"])
        self.assertEqual(open_reqs[0]["status"], "open")

        # Privacy & KV-cache prefix check: Ren's prompt must NOT leak Haru's open request,
        # and static system prompt must remain byte-identical with/without social events.
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 19, 30), self.db.get_schedules())
        ren_ctx = self.db.get_social_context_for_character(ren_target["id"])
        self.assertFalse(any(e["event_type"] == "request" for e in ren_ctx))
        p_no_soc, _, _ = await build_chat_messages(
            character=ren_target,
            history=[{"role": "user", "content": "今日もお疲れ様！"}],
            lore_entries=self.db.list_lore(ren_target["id"]),
            schedule_ctx=sched_ctx,
            settings={**self.db.get_settings(), "cross_char_interaction_enabled": False},
            social_events=ren_ctx,
        )
        p_with_soc, _, _ = await build_chat_messages(
            character=ren_target,
            history=[{"role": "user", "content": "今日もお疲れ様！"}],
            lore_entries=self.db.list_lore(ren_target["id"]),
            schedule_ctx=sched_ctx,
            settings=self.db.get_settings(),
            social_events=ren_ctx,
        )
        self.assertEqual(p_no_soc[0]["content"], p_with_soc[0]["content"])

        # 2. User checks in on Ren -> triggers report_back + delayed callback from Haru
        await engine.handle_user_message(
            ren_target["id"], "深夜まで無理しないでちゃんと休憩して休んでね"
        )
        t_ren = engine._pending_read_tasks.get(ren_target["id"])
        if t_ren:
            await asyncio.wait_for(t_ren, timeout=10.0)

        # Wait briefly for fast-mode (0.35s) social callback task to deliver Haru's thank-you
        cb_task = engine._social_callback_tasks.get(haru_char["id"])
        if cb_task:
            await asyncio.wait_for(cb_task, timeout=5.0)

        haru_msgs = self.db.get_messages(haru_char["id"], limit=20)
        thank_you = [m for m in haru_msgs if m.get("is_proactive") and "ありがとう" in m["content"]]
        self.assertEqual(len(thank_you), 1)

        # Lifecycle completed: request -> resolved, report_back -> notified, no extra loop!
        req_after = self.db.get_social_event(open_reqs[0]["id"])
        self.assertEqual(req_after["status"], "resolved")
        self.assertEqual(self.db.get_pending_report_backs_for_character(haru_char["id"]), [])
        self.assertEqual(len(llm.calls), 3)

    async def test_cross_character_data_and_conversation_sharing(self) -> None:
        from backend.prompt_builder import build_chat_messages

        class MinatoDocLLM:
            def __init__(self) -> None:
                self.calls = 0

            async def stream_chat_completions(self, messages: list[dict[str, str]], settings: dict[str, Any]):
                self.calls += 1
                if self.calls == 1:
                    yield "ソラにも共有しておけるよう観測メモをまとめました。\n"
                    yield "[FILE: カフェ観測メモ.md | ソラ共有用の観測チェック]"
                else:
                    yield "# カフェ観測メモ\n- 今月の備品枠: 120,000クレジット"

        ws = DummyWSManager()
        engine = ChatEngine(
            db=self.db,
            llm_client=MinatoDocLLM(),
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        self.db.update_settings({"debug_fast_mode": True})

        chars = self.db.list_characters()
        target_char = next(c for c in chars if c["name"] == "ミナト")
        sora_char = next(c for c in chars if c["name"] == "ソラ")

        await engine.handle_user_message(target_char["id"], "ソラにも渡す観測メモをmdファイルで送って")
        t_y = engine._pending_read_tasks.get(target_char["id"])
        if t_y:
            await asyncio.wait_for(t_y, timeout=5.0)

        sora_events = self.db.get_social_context_for_character(sora_char["id"])
        data_shares = [e for e in sora_events if e["event_type"] == "data_share"]
        self.assertEqual(len(data_shares), 1)
        self.assertEqual(data_shares[0]["detail"]["filename"], "カフェ観測メモ.md")

        # When chatting with Sora about カフェ観測メモ, she sees both share metadata & bounded excerpt
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 20, 0), self.db.get_schedules())
        sora_prompt, _, _ = await build_chat_messages(
            character=sora_char,
            history=[{"role": "user", "content": "ミナトが作ったカフェ観測メモのデータ見た？"}],
            lore_entries=self.db.list_lore(sora_char["id"]),
            schedule_ctx=sched_ctx,
            settings=self.db.get_settings(),
            attachment_excerpt_fn=engine._read_attachment_excerpt,
            social_events=sora_events,
        )
        self.assertIn("カフェ観測メモ.md", sora_prompt[-1]["content"])
        self.assertIn("120,000クレジット", sora_prompt[-1]["content"])

        # Setting cross_char_interaction_enabled=False hides cross-character social context
        sora_disabled, _, _ = await build_chat_messages(
            character=sora_char,
            history=[{"role": "user", "content": "ミナトが作ったカフェ観測メモのデータ見た？"}],
            lore_entries=self.db.list_lore(sora_char["id"]),
            schedule_ctx=sched_ctx,
            settings={**self.db.get_settings(), "cross_char_interaction_enabled": False},
            attachment_excerpt_fn=engine._read_attachment_excerpt,
            social_events=sora_events,
        )
        self.assertNotIn("他キャラとのつながり", sora_disabled[-1]["content"])

        # /api/social/events exposes enriched events
        app = create_app(db_path=self.db_path)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.get("/api/social/events")
            self.assertEqual(res.status_code, 200)
            evs = res.json()["events"]
            self.assertTrue(any(e["event_type"] == "data_share" and e["target_name"] == "ソラ" for e in evs))

    async def test_boost_all_characters_rotates_diverse_cast(self) -> None:
        ws = DummyWSManager()
        fake_llm = FakeLLMClient(chunks=["マスター、今ちょっと時間ありますか？"])
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        self.db.update_settings({"debug_fast_mode": True})

        # 1. Start All-Characters boost without kickoff and confirm 5 consecutive rolls hit 5 distinct characters
        await engine.start_boost(
            duration_minutes=30,
            character_id=None,
            interval_minutes=1.0,
            fire_immediately=False,
        )
        picked_ids: list[int] = []
        base_now = datetime.now()
        for step in range(5):
            res = await engine.evaluate_proactive_all(
                now=base_now + timedelta(minutes=step * 3),
                rng=lambda: 0.05,
            )
            self.assertTrue(res.get("triggered"), f"Step {step} failed: {res}")
            picked_ids.append(int(res["character_id"]))

        self.assertEqual(len(picked_ids), 5)
        self.assertEqual(len(set(picked_ids)), 5, f"Expected 5 distinct characters, got {picked_ids}")
        await engine.stop_boost()

        # 2. With fire_immediately=True on All-Characters boost, 2 distinct characters kick off right away
        await engine.start_boost(
            duration_minutes=30,
            character_id=None,
            interval_minutes=0.5,
            fire_immediately=True,
        )
        if engine._boost_kickoff_task:
            await asyncio.wait_for(engine._boost_kickoff_task, timeout=5.0)
        self.assertEqual(len(engine._boost_spoken_order), 2)
        self.assertEqual(len(set(engine._boost_spoken_order)), 2)
        await engine.stop_boost()

    async def test_proactive_prompt_never_replies_passively(self) -> None:
        from backend.prompt_builder import build_chat_messages

        target_char = next(c for c in self.db.list_characters() if c["name"] == "ハル")
        lore = self.db.list_lore(target_char["id"])
        settings = self.db.get_settings()
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 20, 0), self.db.get_schedules())

        # Edge case: history ends with an old user message (which used to cause passive reply)
        history = [
            {"role": "user", "content": "昨日のテストありがとう", "created_at": "2026-11-30T10:00:00"},
            {"role": "assistant", "content": "いえ、当然ですから。", "created_at": "2026-11-30T10:01:00"},
            {"role": "user", "content": "またあとでね", "created_at": "2026-11-30T10:02:00"},
        ]

        passive_msgs, _, _ = await build_chat_messages(
            character=target_char,
            history=history,
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode=None,
        )
        pro_msgs, _, _ = await build_chat_messages(
            character=target_char,
            history=history,
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="initial",
            proactive_casual=False,
        )

        # Static KV-cache system prefix must remain 100% identical
        self.assertEqual(passive_msgs[0]["content"], pro_msgs[0]["content"])

        # Strict user/assistant alternation after system message & ends on clear proactive user trigger
        roles = [m["role"] for m in pro_msgs[1:]]
        for idx in range(1, len(roles)):
            self.assertNotEqual(roles[idx], roles[idx - 1], f"Broken role alternation: {roles}")
        self.assertEqual(roles[0], "user")
        self.assertEqual(roles[-1], "user")

        last_turn = pro_msgs[-1]["content"]
        self.assertIn("システム通知：相手（マスター）からは現在メッセージは届いていません", last_turn)
        self.assertIn("【重要・自発発信ルール】", last_turn)
        self.assertNotIn("ハルとして返信", last_turn)
        self.assertIn("自分から先に話しかける初回メッセージとして送ること", last_turn)

    async def test_group_chat_inter_character_banter_and_speaker_guard(self) -> None:
        from backend.chat_engine import _parse_group_speaker_line
        from backend.prompt_builder import build_chat_messages

        chars = self.db.list_characters()
        gdd = next(c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group"))
        members = self.db.get_group_members(gdd["id"])
        lore = self.db.list_lore(gdd["id"])
        for gm in members:
            for le in self.db.list_lore(int(gm["id"])):
                lore.append({**le, "_owner_name": gm["name"]})

        settings = {**self.db.get_settings(), "debug_fast_mode": True}
        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 20, 0), self.db.get_schedules())

        # 1. Passive group prompt emphasizes inter-character banter & forbids user roleplay
        passive_msgs, _, _ = await build_chat_messages(
            character=gdd,
            history=[{"role": "user", "content": "新作の進捗どう？"}],
            lore_entries=lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            group_members=members,
        )
        self.assertIn("メンバー同士でも盛んに会話・掛け合いを行う", passive_msgs[0]["content"])
        self.assertIn("グループ会話方針", passive_msgs[-1]["content"])
        self.assertIn("4〜6吹き出し", passive_msgs[-1]["content"])
        self.assertIn("マスター役の発言禁止", passive_msgs[-1]["content"])

        # 2. Proactive group prompts (casual, topic, followup) focus on group banter
        for p_mode, p_casual, expect_sub, expect_range in (
            ("initial", True, "自発グループ会話指示", "4〜6吹き出し"),
            ("initial", False, "自発グループ会話指示", "4〜6吹き出し"),
            ("followup", False, "長期未返信へのグループ会話指示", "3〜5吹き出し"),
        ):
            p_msgs, _, _ = await build_chat_messages(
                character=gdd,
                history=[{"role": "user", "content": "またね"}],
                lore_entries=lore,
                schedule_ctx=sched_ctx,
                settings=settings,
                proactive_mode=p_mode,
                proactive_casual=p_casual,
                silence_hours=8 if p_mode == "followup" else None,
                group_members=members,
            )
            last = p_msgs[-1]["content"]
            self.assertIn("グループ内でメンバーたちが自分たちから会話を始めるターンです", last)
            self.assertIn(expect_sub, last)
            self.assertIn(expect_range, last)
            self.assertIn("マスター役の発言禁止", last)
            self.assertNotIn("1〜2吹き出しで", last)

        # 3. _parse_group_speaker_line drops spoofed user lines and bare member name lines
        default_m = members[0]
        sp0, txt0 = _parse_group_speaker_line("マスター: こんにちは", members, default_m, user_name="マスター")
        self.assertEqual(txt0, "")
        sp1, txt1 = _parse_group_speaker_line("ユーザー: それで？", members, default_m, user_name="マスター")
        self.assertEqual(txt1, "")
        sp2, txt2 = _parse_group_speaker_line("ハル", members, default_m, user_name="マスター")
        self.assertEqual(sp2["name"], "ハル")
        self.assertEqual(txt2, "")
        sp3, txt3 = _parse_group_speaker_line("ハル: ねぇレン、これ見てよ！", members, default_m, user_name="マスター")
        self.assertEqual(sp3["name"], "ハル")
        self.assertEqual(txt3, "ねぇレン、これ見てよ！")
        sp4, txt4 = _parse_group_speaker_line("レン: ハル、今は仕込み中だぞ", members, sp3, user_name="マスター")
        self.assertEqual(sp4["name"], "レン")
        self.assertEqual(txt4, "ハル、今は仕込み中だぞ")

        # 4. ChatEngine passes max_tokens >= 512 for both passive & proactive group generation
        class CapturingLLMClient(FakeLLMClient):
            def __init__(self, chunks: list[str]) -> None:
                super().__init__(chunks=chunks)
                self.seen_settings: list[dict] = []

            async def stream_chat_completions(self, messages, s):
                self.seen_settings.append(dict(s))
                async for ch in super().stream_chat_completions(messages, s):
                    yield ch

        self.db.update_settings({"max_tokens": 256, "debug_fast_mode": True})
        cap_llm = CapturingLLMClient(
            chunks=[
                "マスター: 偽のユーザー発言\n",
                "ハル\n",
                "ハル: レン、新作タルト焼けた！？\n",
                "レン: ちょうど焼き上がったところだ\n",
                "ソラ: わあ、いい香りですね！\n",
                "ミナト: じゃあコーヒーも合わせて淹れようか。",
            ]
        )
        engine = ChatEngine(
            db=self.db,
            llm_client=cap_llm,
            ws_manager=DummyWSManager(),
            typing_delay_fn=lambda _: 0.005,
            inter_bubble_gap_fn=lambda: 0.005,
        )
        await engine.handle_user_message(gdd["id"], "みんなおはよう")
        task = engine._pending_read_tasks.get(gdd["id"])
        self.assertIsNotNone(task)
        await task
        pro_res = await engine.trigger_proactive_now(gdd["id"], mode="initial")
        self.assertEqual(pro_res["count"], 4)
        self.assertEqual(len(cap_llm.seen_settings), 2)
        for recorded in cap_llm.seen_settings:
            self.assertGreaterEqual(int(recorded["max_tokens"]), 512)
        saved_msgs = self.db.get_messages(gdd["id"], limit=10)
        self.assertFalse(any("偽のユーザー発言" in m["content"] for m in saved_msgs))
        self.assertFalse(any(m["content"] == "ハル" for m in saved_msgs))

    async def test_ai_free_topic_generation_and_antirepetition(self) -> None:
        from backend.prompt_builder import (
            GROUP_OPEN_TOPIC_ANGLES,
            OPEN_TOPIC_ANGLES,
            _pick_topic_seed,
            build_chat_messages,
        )
        from backend.social_network import CLOSE_RELATIONS, pick_cross_char_consult_seed

        chars = self.db.list_characters()
        target_char = next(c for c in chars if c["name"] == "ミナト")
        gdd = next(c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group"))
        gdd_members = self.db.get_group_members(gdd["id"])
        settings = self.db.get_settings()
        self.assertEqual(settings["temperature"], 0.85)
        self.assertEqual(settings["presence_penalty"], 0.35)
        self.assertEqual(settings["proactive_free_topic_prob"], 0.70)

        sched_ctx = evaluate_schedule(datetime(2026, 11, 30, 20, 0), self.db.get_schedules())

        # 1. Static system prompt separates few-shots from topics and unlocks fixed mood/scenario while keeping KV cache intact
        history = [
            {"role": "user", "content": "今日お疲れ様"},
            {
                "role": "assistant",
                "content": "マスター、今日も焙煎の温度調整が大変でしたよ。",
                "metadata": {"topic_seed": OPEN_TOPIC_ANGLES[0]},
            },
        ]
        passive_msgs, _, _ = await build_chat_messages(
            character=target_char,
            history=history,
            lore_entries=self.db.list_lore(target_char["id"]),
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode=None,
        )
        free_solo_msgs, _, solo_seed = await build_chat_messages(
            character=target_char,
            history=history,
            lore_entries=self.db.list_lore(target_char["id"]),
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="initial",
            proactive_casual=False,
            proactive_free_topic=True,
        )
        self.assertEqual(passive_msgs[0]["content"], free_solo_msgs[0]["content"])
        self.assertIn("見本専用", passive_msgs[0]["content"])
        self.assertIn("毎回この状況に固定せず", passive_msgs[0]["content"])
        self.assertIn("話題の広げ方", passive_msgs[-1]["content"])

        self.assertIn(solo_seed, OPEN_TOPIC_ANGLES)
        self.assertNotEqual(solo_seed, OPEN_TOPIC_ANGLES[0])
        self.assertIn("自発メッセージ指示（AI自由話題）", free_solo_msgs[-1]["content"])
        self.assertIn("直近で既に出た話題", free_solo_msgs[-1]["content"])
        self.assertIn("マスター、今日も焙煎の温度調整が大変でしたよ。", free_solo_msgs[-1]["content"])

        # 2. Group free-topic prompt avoids recent GROUP_OPEN_TOPIC_ANGLES
        g_history = [
            {
                "role": "assistant",
                "content": "ハル: おやつ買いに行こうよ！",
                "metadata": {"topic_seed": GROUP_OPEN_TOPIC_ANGLES[0]},
            }
        ]
        g_lore = self.db.list_lore(gdd["id"])
        for gm in gdd_members:
            for le in self.db.list_lore(int(gm["id"])):
                g_lore.append({**le, "_owner_name": gm["name"]})
        free_grp_msgs, _, grp_seed = await build_chat_messages(
            character=gdd,
            history=g_history,
            lore_entries=g_lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="initial",
            proactive_casual=False,
            proactive_free_topic=True,
            group_members=gdd_members,
        )
        self.assertIn(grp_seed, GROUP_OPEN_TOPIC_ANGLES)
        self.assertNotEqual(grp_seed, GROUP_OPEN_TOPIC_ANGLES[0])
        self.assertIn("自発グループ会話指示（AI自由話題）", free_grp_msgs[-1]["content"])

        # 3. _pick_topic_seed avoids recently used character seeds
        all_char_seeds = [s.strip() for s in (target_char.get("topic_seeds") or []) if s and s.strip()]
        self.assertGreaterEqual(len(all_char_seeds), 2)
        for _ in range(10):
            picked = _pick_topic_seed(target_char, sched_ctx, recent_used=set(all_char_seeds[:-1]))
            self.assertEqual(picked, all_char_seeds[-1])

        # 4. pick_cross_char_consult_seed respects recent_topics & open_angle_prob
        all_solo = [c for c in chars if not c.get("is_group")]
        haru_char = next(c for c in all_solo if c["name"] == "ミナト")
        from backend.social_network import CROSS_CHAR_CONSULT_SEEDS

        minato_fixed = CROSS_CHAR_CONSULT_SEEDS["ミナト"]
        fixed_pick = pick_cross_char_consult_seed(
            haru_char,
            all_solo,
            recent_topics={minato_fixed[0]["topic"]},
            open_angle_prob=0.0,
        )
        self.assertIsNotNone(fixed_pick)
        self.assertEqual(fixed_pick["topic"], minato_fixed[1]["topic"])

        open_pick = pick_cross_char_consult_seed(haru_char, all_solo, open_angle_prob=1.0)
        self.assertIsNotNone(open_pick)
        self.assertIn(open_pick["target_name"], CLOSE_RELATIONS["ミナト"])
        self.assertIn("自由に考えて", open_pick["topic"])

    async def test_context_size_trimming_and_auto_retry_on_400(self) -> None:
        import json as _json
        import httpx
        from backend.llm_client import ContextSizeExceededError, LLMClient
        from backend.prompt_builder import (
            build_chat_messages,
            estimate_messages_tokens,
            fit_messages_to_context,
        )

        # 1. All 3 preset groups fit comfortably inside 4096 ctx even with 20 history messages
        chars = self.db.list_characters()
        settings = self.db.get_settings()
        sched_ctx = evaluate_schedule(datetime(2026, 12, 1, 19, 30), self.db.get_schedules())
        long_hist = [
            {
                "role": "user" if i % 2 == 0 else "assistant",
                "content": f"会話ログテスト{i}：今日のみんなの調子はどう？資料の確認もよろしくね。",
                "sender_name": "ミナト" if i % 2 == 1 else "",
            }
            for i in range(21)
        ]
        for gname in ("星見カフェ夜番チーム",):
            grp = next(c for c in chars if c["name"] == gname and c.get("is_group"))
            members = self.db.get_group_members(grp["id"])
            g_lore = self.db.list_lore(grp["id"])
            for gm in members:
                for le in self.db.list_lore(int(gm["id"])):
                    g_lore.append({**le, "_owner_name": gm["name"]})
            msgs, _, _ = await build_chat_messages(
                character=grp,
                history=long_hist,
                lore_entries=g_lore,
                schedule_ctx=sched_ctx,
                settings=settings,
                group_members=members,
            )
            self.assertLessEqual(
                estimate_messages_tokens(msgs),
                4096 - 512 - 160,
                f"{gname} exceeded conservative 4K token budget",
            )

        # 2. fit_messages_to_context preserves alternation, final user turn & <reminder> even under tight n_ctx=2048
        gdd = next(c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group"))
        gdd_members = self.db.get_group_members(gdd["id"])
        gdd_lore = self.db.list_lore(gdd["id"])
        for gm in gdd_members:
            for le in self.db.list_lore(int(gm["id"])):
                gdd_lore.append({**le, "_owner_name": gm["name"]})
        base_msgs, _, _ = await build_chat_messages(
            character=gdd,
            history=long_hist,
            lore_entries=gdd_lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            group_members=gdd_members,
        )
        shrunk = fit_messages_to_context(
            base_msgs,
            n_ctx=2048,
            max_tokens=512,
            is_group=True,
            static_fewshot_msgs=len(gdd.get('example_dialogues') or []) * 2,
        )
        self.assertLessEqual(estimate_messages_tokens(shrunk), 2048 - 512 - 160)
        roles = [m["role"] for m in shrunk[1:]]
        self.assertEqual(roles[0], "user")
        self.assertEqual(roles[-1], "user")
        for idx in range(1, len(roles)):
            self.assertNotEqual(roles[idx], roles[idx - 1])
        self.assertIn("<reminder>", shrunk[-1]["content"])

        # 3. LLMClient parses llama-server HTTP 400 exceed_context_size_error and caches n_ctx
        err_body = _json.dumps(
            {
                "error": {
                    "code": 400,
                    "message": "request (4750 tokens) exceeds the available context size (4096 tokens), try increasing it",
                    "type": "exceed_context_size_error",
                    "n_prompt_tokens": 4750,
                    "n_ctx": 4096,
                }
            }
        )

        class _Mock400Transport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                return httpx.Response(400, text=err_body)

        client = LLMClient()
        client._client = httpx.AsyncClient(transport=_Mock400Transport())
        client._client_loop = asyncio.get_running_loop()
        try:
            with self.assertRaises(ContextSizeExceededError) as ctx_cm:
                async for _ in client.stream_chat_completions(base_msgs, settings):
                    pass
            self.assertEqual(ctx_cm.exception.n_prompt_tokens, 4750)
            self.assertEqual(ctx_cm.exception.n_ctx, 4096)
            self.assertEqual(client.detected_n_ctx, 4096)
        finally:
            await client.aclose()

        # 4. ChatEngine._stream_and_deliver silently compresses & retries on ContextSizeExceededError
        class RetryingOverflowLLM:
            def __init__(self) -> None:
                self.attempts: list[list[dict[str, str]]] = []
                self.detected_n_ctx = None

            async def detect_n_ctx(self, s):
                return None

            async def get_embedding(self, text, s):
                return None

            async def stream_chat_completions(self, messages, s):
                self.attempts.append(messages)
                if len(self.attempts) == 1:
                    self.detected_n_ctx = 4096
                    raise ContextSizeExceededError(
                        err_body,
                        n_prompt_tokens=4750,
                        n_ctx=4096,
                        raw_body=err_body,
                    )
                yield "ハル: おっ、無事届いた！\n"
                yield "レン: 通信も問題なさそうだな。"

        ws = DummyWSManager()
        retry_llm = RetryingOverflowLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=retry_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.005,
            inter_bubble_gap_fn=lambda: 0.005,
        )
        delivered = await engine._stream_and_deliver(
            character_id=gdd["id"],
            openai_messages=base_msgs,
            settings={**settings, "max_tokens": 512},
            group_members=gdd_members,
            character=gdd,
            history=long_hist,
        )
        self.assertEqual(len(retry_llm.attempts), 2)
        self.assertLess(
            estimate_messages_tokens(retry_llm.attempts[1]),
            estimate_messages_tokens(retry_llm.attempts[0]),
        )
        self.assertEqual(len(delivered), 2)
        self.assertFalse(any(ev.get("type") == "error" for ev in ws.events))

    async def test_group_autonomous_member_banter_cadence_and_aftertalk(self) -> None:
        from backend.prompt_builder import build_chat_messages

        chars = self.db.list_characters()
        gdd = next(c for c in chars if c["name"] == "星見カフェ夜番チーム" and c.get("is_group"))
        gdd_members = self.db.get_group_members(gdd["id"])
        gdd_lore = self.db.list_lore(gdd["id"])
        for gm in gdd_members:
            for le in self.db.list_lore(int(gm["id"])):
                gdd_lore.append({**le, "_owner_name": gm["name"]})

        settings = self.db.get_settings()
        sched_ctx = evaluate_schedule(datetime(2026, 12, 1, 20, 0), self.db.get_schedules())  # High

        # 1. group_banter prompt injects member-to-member banter instructions and keeps static KV prefix intact
        passive_msgs, _, _ = await build_chat_messages(
            character=gdd,
            history=[{"role": "user", "content": "テスト"}],
            lore_entries=gdd_lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            group_members=gdd_members,
        )
        banter_msgs, _, _ = await build_chat_messages(
            character=gdd,
            history=[
                {"role": "user", "content": "新作の調子どう？"},
                {"role": "assistant", "content": "新作ラテアートいい感じだよ！", "sender_name": "ハル"},
            ],
            lore_entries=gdd_lore,
            schedule_ctx=sched_ctx,
            settings=settings,
            proactive_mode="group_banter",
            group_members=gdd_members,
        )
        self.assertEqual(passive_msgs[0]["content"], banter_msgs[0]["content"])
        self.assertIn("メンバー同士の自律会話指示", banter_msgs[-1]["content"])
        self.assertIn("4〜6吹き出し", banter_msgs[-1]["content"])
        self.assertIn("メンバー同士が自然に会話・掛け合いを行うターンです", banter_msgs[-1]["content"])

        # 2. Group cadence: 20m cooldown, 2.2x probability boost, continuous banter for unanswered=1..4, limit at 6
        fake_llm = FakeLLMClient(
            chunks=[
                "ハル: ねぇレン、さっきのタルト見た？\n",
                "レン: 見たよ。また派手なトッピングにしてたな。",
            ]
        )
        ws = DummyWSManager()
        engine = ChatEngine(
            db=self.db,
            llm_client=fake_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.005,
            inter_bubble_gap_fn=lambda: 0.005,
        )
        now_t = datetime(2026, 12, 1, 20, 0)

        # Within 20m cooldown -> cooldown
        self.db.update_runtime_state(
            gdd["id"],
            last_interaction_at=(now_t - timedelta(minutes=10)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_cd = await engine.evaluate_proactive_once(gdd["id"], now=now_t, rng=lambda: 0.0)
        self.assertFalse(res_cd["triggered"])
        self.assertEqual(res_cd["reason"], "cooldown")

        # Past 20m with roll=0.06 (0.04 * 2.2 = 0.088 > 0.06) and unanswered=0 -> triggers initial
        self.db.update_runtime_state(
            gdd["id"],
            last_interaction_at=(now_t - timedelta(minutes=25)).isoformat(),
            last_proactive_at=(now_t - timedelta(minutes=25)).isoformat(),
            proactive_unanswered_count=0,
        )
        res_0 = await engine.evaluate_proactive_once(gdd["id"], now=now_t, rng=lambda: 0.06)
        self.assertTrue(res_0["triggered"])
        self.assertEqual(res_0["mode"], "initial")

        # Advance 25m -> unanswered=1 -> triggers group_banter without waiting 6h!
        t1 = now_t + timedelta(minutes=25)
        res_1 = await engine.evaluate_proactive_once(gdd["id"], now=t1, rng=lambda: 0.05)
        self.assertTrue(res_1["triggered"])
        self.assertEqual(res_1["mode"], "group_banter")

        # At unanswered=6 -> hits unanswered_limit
        self.db.update_runtime_state(
            gdd["id"],
            last_interaction_at=(t1 - timedelta(minutes=30)).isoformat(),
            proactive_unanswered_count=6,
        )
        res_max = await engine.evaluate_proactive_once(gdd["id"], now=t1, rng=lambda: 0.0)
        self.assertFalse(res_max["triggered"])
        self.assertEqual(res_max["reason"], "unanswered_limit")

        # 3. evaluate_proactive_all still picks groups running group_banter even when all solo chars are capped
        for c in chars:
            if not c.get("is_group"):
                self.db.update_runtime_state(c["id"], proactive_unanswered_count=2)
            elif c["id"] == gdd["id"]:
                self.db.update_runtime_state(
                    c["id"],
                    last_interaction_at=(t1 - timedelta(minutes=30)).isoformat(),
                    proactive_unanswered_count=2,
                )
            else:
                self.db.update_runtime_state(
                    c["id"],
                    last_interaction_at=(t1 - timedelta(minutes=5)).isoformat(),
                    proactive_unanswered_count=0,
                )
        res_all = await engine.evaluate_proactive_all(now=t1, rng=lambda: 0.0)
        self.assertTrue(res_all["triggered"])
        self.assertEqual(res_all["character_id"], gdd["id"])
        self.assertEqual(res_all["mode"], "group_banter")

        # 4. _schedule_group_aftertalk fires group_banter after delay, and user message cancels a pending aftertalk
        before_calls = len(fake_llm.calls)
        at_task = engine._schedule_group_aftertalk(gdd["id"], delay_seconds=0.02)
        await at_task
        self.assertEqual(len(fake_llm.calls), before_calls + 1)

        pending_task = engine._schedule_group_aftertalk(gdd["id"], delay_seconds=1.0)
        await engine.handle_user_message(gdd["id"], "おっと待って")
        await asyncio.sleep(0.01)
        self.assertTrue(pending_task.cancelled())
        await engine.cancel_pending_tasks()

    async def test_generation_queue_serialization_priority_and_interrupt(self) -> None:
        from backend.generation_queue import (
            PRIORITY_PROACTIVE,
            PRIORITY_USER,
            GenerationQueue,
            GenerationQueueCancelled,
        )

        # 1. Direct GenerationQueue priority ordering (PRIORITY_USER jumps ahead of PRIORITY_PROACTIVE)
        gq = GenerationQueue(max_concurrency=1)
        order: list[str] = []
        hold_release = asyncio.Event()
        holder_entered = asyncio.Event()

        async def _holder() -> None:
            async with gq.slot(character_id=1, kind="holder", priority=PRIORITY_PROACTIVE):
                holder_entered.set()
                await hold_release.wait()

        async def _waiter(label: str, prio: int) -> None:
            async with gq.slot(character_id=2, kind=label, priority=prio):
                order.append(label)

        h_task = asyncio.create_task(_holder())
        await holder_entered.wait()
        p_task = asyncio.create_task(_waiter("proactive", PRIORITY_PROACTIVE))
        await asyncio.sleep(0.01)
        u_task = asyncio.create_task(_waiter("user", PRIORITY_USER))
        await asyncio.sleep(0.01)
        self.assertTrue(gq.is_busy())
        self.assertTrue(gq.has_user_work())
        self.assertEqual(gq.pending_count, 2)
        hold_release.set()
        await asyncio.gather(h_task, p_task, u_task)
        self.assertEqual(order, ["user", "proactive"])
        self.assertEqual(gq.active_count, 0)
        self.assertEqual(gq.pending_count, 0)

        # 2. Interrupting a queued waiter raises GenerationQueueCancelled without leaking slots
        hold_release2 = asyncio.Event()
        holder_entered2 = asyncio.Event()

        async def _holder2() -> None:
            async with gq.slot(character_id=1, kind="holder2", priority=PRIORITY_USER):
                holder_entered2.set()
                await hold_release2.wait()

        int_ev = asyncio.Event()
        h2_task = asyncio.create_task(_holder2())
        await holder_entered2.wait()

        async def _cancelled_waiter() -> None:
            async with gq.slot(
                character_id=3,
                kind="queued",
                priority=PRIORITY_PROACTIVE,
                interrupt_event=int_ev,
            ):
                raise AssertionError("Should not run after interrupt")

        cw_task = asyncio.create_task(_cancelled_waiter())
        await asyncio.sleep(0.01)
        int_ev.set()
        with self.assertRaises(GenerationQueueCancelled):
            await cw_task
        hold_release2.set()
        await h2_task
        self.assertEqual(gq.active_count, 0)
        self.assertEqual(gq.pending_count, 0)

        # 3. Multi-character passive replies serialize on single slot & release before typing finishes
        chars = [c for c in self.db.list_characters() if not c.get("is_group")]
        c1, c2, c3 = chars[0], chars[1], chars[2]

        import time as _time

        class TrackingLLM:
            def __init__(self) -> None:
                self.in_flight = 0
                self.max_in_flight = 0
                self.calls: list[str] = []
                self.char1_started = asyncio.Event()
                self.char1_release = asyncio.Event()
                self.c2_calls = 0
                self.c3_calls = 0
                self.c2_prompts: list[str] = []
                self.other_started_at: Optional[float] = None

            async def stream_chat_completions(self, messages, settings):
                self.in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self.in_flight)
                sys_prompt = messages[0]["content"]
                self.calls.append(sys_prompt[:24])
                try:
                    if f"あなたは「{c1['name']}」" in sys_prompt:
                        self.char1_started.set()
                        await self.char1_release.wait()
                        yield "ハルの返信です。"
                    elif f"あなたは「{c2['name']}」" in sys_prompt:
                        self.c2_calls += 1
                        if self.other_started_at is None:
                            self.other_started_at = _time.monotonic()
                        self.c2_prompts.append(
                            [m for m in messages if m["role"] == "user"][-1]["content"]
                        )
                        await asyncio.sleep(0.02)
                        yield "2人目の返信です。"
                    else:
                        self.c3_calls += 1
                        if self.other_started_at is None:
                            self.other_started_at = _time.monotonic()
                        await asyncio.sleep(0.02)
                        yield "3人目の返信です。"
                finally:
                    self.in_flight -= 1

        ws = DummyWSManager()
        llm = TrackingLLM()
        typing_started = asyncio.Event()

        def _typing_delay(text: str) -> float:
            if "ハル" in text:
                typing_started.set()
                return 0.25
            return 0.01

        engine = ChatEngine(
            db=self.db,
            llm_client=llm,
            ws_manager=ws,
            typing_delay_fn=_typing_delay,
            inter_bubble_gap_fn=lambda: 0.01,
        )

        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.01, False)):
            await engine.handle_user_message(c1["id"], "ハルへ")
            await llm.char1_started.wait()

            # Enqueue c2 and c3 while c1 holds the single generation slot
            await engine.handle_user_message(c2["id"], "1通目")
            await engine.handle_user_message(c3["id"], "3人目へ")
            await asyncio.sleep(0.04)

            # Interrupt c2 while c2 is still queued -> c2 cancels queue slot, absorbs 2通目 into 1 call!
            await engine.handle_user_message(c2["id"], "2通目")
            await asyncio.sleep(0.02)
            self.assertEqual(llm.c2_calls, 0)
            self.assertEqual(llm.c3_calls, 0)

            # Release c1 stream; c2/c3 proceed while c1 typing animation runs, and max_in_flight stays 1
            llm.char1_release.set()
            await asyncio.wait_for(typing_started.wait(), timeout=2.0)

            tasks = [
                engine._pending_read_tasks.get(cid)
                for cid in (c1["id"], c2["id"], c3["id"])
                if engine._pending_read_tasks.get(cid) is not None
            ]
            if tasks:
                await asyncio.wait_for(asyncio.gather(*tasks), timeout=5.0)

        c1_done_at = None
        for ev in ws.events:
            if ev.get("type") == "message" and ev["message"]["character_id"] == c1["id"] and ev["message"]["role"] == "assistant":
                c1_done_at = ev
                break
        self.assertIsNotNone(c1_done_at)
        self.assertEqual(llm.max_in_flight, 1)
        self.assertEqual(llm.c2_calls, 1)
        self.assertEqual(llm.c3_calls, 1)
        self.assertIn("1通目", llm.c2_prompts[0])
        self.assertIn("2通目", llm.c2_prompts[0])
        self.assertEqual(engine.generation_queue.active_count, 0)
        self.assertEqual(engine.generation_queue.pending_count, 0)
        c2_msgs = [m for m in self.db.get_messages(c2["id"]) if m["role"] == "assistant"]
        self.assertEqual(len(c2_msgs), 1)
        self.assertEqual(self.db.get_unread_user_messages(c2["id"]), [])

    async def test_llm_error_formatting_retry_and_background_suppression(self) -> None:
        from backend.llm_client import LLMClient, format_llm_error

        # 1. format_llm_error never returns empty string
        for exc in (
            httpx.ReadTimeout(""),
            httpx.ConnectTimeout(""),
            httpx.WriteTimeout(""),
            httpx.PoolTimeout(""),
            httpx.ConnectError(""),
            httpx.RemoteProtocolError(""),
            RuntimeError('llama-server HTTP 503: {"error":{"message":"Loading model"}}'),
            RuntimeError(""),
        ):
            msg = format_llm_error(exc)
            self.assertTrue(len(msg) > 0, f"Empty message for {type(exc).__name__}")

        # 2. Empty-string httpx.ReadTimeout on explicit file request -> non-empty error & NO Stage-2 fallback
        class ReadTimeoutLLM:
            def __init__(self) -> None:
                self.calls = 0

            async def stream_chat_completions(self, messages, settings):
                self.calls += 1
                raise httpx.ReadTimeout("")
                yield ""  # pragma: no cover

        ws = DummyWSManager()
        rt_llm = ReadTimeoutLLM()
        engine = ChatEngine(
            db=self.db,
            llm_client=rt_llm,
            ws_manager=ws,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        char = self.db.get_active_character()
        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.01, False)):
            await engine.handle_user_message(char["id"], "予定メモ.mdを作成して添付ファイルで送って")
            task = engine._pending_read_tasks[char["id"]]
            await asyncio.wait_for(task, timeout=5.0)

        # Should not fire Stage-2 attachment fallback after ReadTimeout, and error msg must be non-empty
        self.assertEqual(rt_llm.calls, 1)
        err_events = [e for e in ws.events if e.get("type") == "error"]
        self.assertTrue(len(err_events) >= 1)
        for ev in err_events:
            self.assertFalse(ev["message"].endswith("エラー: "))
            self.assertIn("タイムアウト", ev["message"])

        # 3. Pre-first-token RemoteProtocolError retries transparently without error broadcast
        class FlakyThenOkLLM:
            def __init__(self) -> None:
                self.attempts = 0
                self.reset_calls = 0

            async def reset_client(self) -> None:
                self.reset_calls += 1

            async def stream_chat_completions(self, messages, settings):
                self.attempts += 1
                if self.attempts == 1:
                    raise httpx.RemoteProtocolError("")
                yield "再接続して返信できました！"

        ws2 = DummyWSManager()
        flaky_llm = FlakyThenOkLLM()
        engine2 = ChatEngine(
            db=self.db,
            llm_client=flaky_llm,
            ws_manager=ws2,
            typing_delay_fn=lambda _: 0.01,
            inter_bubble_gap_fn=lambda: 0.01,
        )
        with patch("backend.chat_engine.calculate_read_lag", return_value=(0.01, False)):
            await engine2.handle_user_message(char["id"], "接続テスト")
            await asyncio.wait_for(engine2._pending_read_tasks[char["id"]], timeout=5.0)

        self.assertEqual(flaky_llm.attempts, 2)
        self.assertEqual(flaky_llm.reset_calls, 1)
        self.assertFalse(any(e.get("type") == "error" for e in ws2.events))
        self.assertTrue(
            any(
                m["role"] == "assistant" and "再接続" in m["content"]
                for m in self.db.get_messages(char["id"])
            )
        )

        # 4. Background proactive error suppresses WS modal error, manual trigger broadcasts it,
        #    and queue_busy / not-ready guards work cleanly.
        class FailingReadyLLM:
            def __init__(self) -> None:
                self.ready = True

            async def check_ready(self, settings):
                return (self.ready, "ok" if self.ready else "loading")

            async def stream_chat_completions(self, messages, settings):
                raise httpx.ConnectError("connection refused")
                yield ""  # pragma: no cover

        ws3 = DummyWSManager()
        fail_llm = FailingReadyLLM()
        engine3 = ChatEngine(
            db=self.db,
            llm_client=fail_llm,
            ws_manager=ws3,
            typing_delay_fn=lambda _: 0.01,
        )
        sched_ctx = evaluate_schedule(datetime(2026, 11, 28, 20, 0), self.db.get_schedules())

        await engine3._execute_proactive(
            char["id"],
            mode="initial",
            sched_ctx=sched_ctx,
            now_real=datetime(2026, 11, 28, 20, 0),
            manual=False,
        )
        self.assertEqual([e for e in ws3.events if e.get("type") == "error"], [])
        self.assertTrue(any(l["event"] == "LLMストリームエラー" for l in engine3.get_debug_logs()))

        await engine3.trigger_proactive_now(char["id"], mode="initial", manual=True)
        manual_errs = [e for e in ws3.events if e.get("type") == "error"]
        self.assertEqual(len(manual_errs), 1)
        self.assertIn("llama-serverに接続できません", manual_errs[0]["message"])

        fail_llm.ready = False
        self.assertFalse(await engine3._is_llm_ready(self.db.get_settings()))

        # evaluate_proactive_all skips when queue is busy
        async with engine3.generation_queue.slot(character_id=char["id"], kind="test"):
            busy_res = await engine3.evaluate_proactive_all(
                now=datetime(2026, 11, 28, 20, 0), rng=lambda: 0.0
            )
            self.assertEqual(busy_res["reason"], "queue_busy")

        # 5. LLMClient.detect_n_ctx retries after transient startup failure once cooldown expires
        client = LLMClient()
        probe_calls = 0

        class _MockResp:
            def __init__(self, status_code: int, payload: dict) -> None:
                self.status_code = status_code
                self._payload = payload

            def json(self) -> dict:
                return self._payload

        class _MockAsyncClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get(self, url, headers=None):
                nonlocal probe_calls
                probe_calls += 1
                if probe_calls == 1:
                    raise httpx.ConnectError("not listening yet")
                return _MockResp(200, {"default_generation_settings": {"n_ctx": 8192}})

        cfg = {"llm_base_url": "http://127.0.0.1:18080/v1", "llm_api_key": "sk-local"}
        with patch("backend.llm_client.httpx.AsyncClient", _MockAsyncClient):
            first = await client.detect_n_ctx(cfg)
            self.assertIsNone(first)
            # Within 15s cooldown -> does not re-probe
            second = await client.detect_n_ctx(cfg)
            self.assertIsNone(second)
            self.assertEqual(probe_calls, 1)
            # Simulate cooldown expiration -> re-probes and caches 8192
            norm = client._normalize_base_url(cfg["llm_base_url"])
            client._props_failed_at[norm] -= 20.0
            third = await client.detect_n_ctx(cfg)
            self.assertEqual(third, 8192)
            self.assertEqual(probe_calls, 2)


    async def test_micro_thinking_budget_and_dual_rag(self) -> None:
        from backend.llm_client import compute_thinking_budget
        from backend.rag import extract_data_rag_queries, retrieve_dual_rag, search_data_rag, strip_data_rag_directives

        settings = self.db.get_settings()
        short_b = compute_thinking_budget("やあ", settings)
        long_b = compute_thinking_budget("あ" * 300, settings)
        self.assertGreaterEqual(short_b, 30)
        self.assertLess(short_b, long_b)
        self.assertEqual(long_b, 500)

        minato = next(c for c in self.db.list_characters() if c["name"] == "ミナト")
        entries = self.db.list_lore(minato["id"])
        dual = await retrieve_dual_rag("ケニアとネビュラブレンドについて教えて", entries, settings)
        char_titles = [h["title"] for h in dual["character_rag"]]
        data_titles = [h["title"] for h in dual["data_rag"]]
        self.assertIn("ミナトの焙煎ノート", char_titles)
        self.assertIn("雨の日限定の深煎りケニア", char_titles)
        self.assertIn("看板メニュー・ネビュラブレンド", data_titles)
        self.assertNotIn("看板メニュー・ネビュラブレンド", char_titles)

        queries = extract_data_rag_queries("少し確認するね [DATA_SEARCH: 観望会]")
        self.assertEqual(queries, ["観望会"])
        self.assertEqual(strip_data_rag_directives("少し確認するね [DATA_SEARCH: 観望会]"), "少し確認するね")
        data_only = await search_data_rag("金曜夜のレコード観望会", entries, settings)
        self.assertTrue(any(h["title"] == "金曜夜のレコード＆観望会" for h in data_only))

    async def test_planning_notes_spilling_into_reply_are_not_delivered(self) -> None:
        sora = next(c for c in self.db.list_characters() if c["name"] == "ソラ")

        class ScriptedLLM(FakeLLMClient):
            def __init__(self, replies: list[str]) -> None:
                super().__init__(chunks=[])
                self.replies = list(replies)
                self.disabled_flags: list[bool] = []

            async def stream_chat_completions(self, messages, settings):
                self.disabled_flags.append(bool(settings.get("llm_disable_thinking")))
                reply = self.replies.pop(0)
                for i in range(0, len(reply), 7):
                    yield reply[i : i + 7]

        async def deliver(*replies: str) -> tuple[list[str], list[bool]]:
            llm = ScriptedLLM(list(replies))
            engine = ChatEngine(
                db=self.db,
                llm_client=llm,
                ws_manager=DummyWSManager(),
                typing_delay_fn=lambda _: 0.0,
                inter_bubble_gap_fn=lambda: 0.0,
            )
            saved = await engine._stream_and_deliver(
                character_id=sora["id"],
                openai_messages=[{"role": "user", "content": "x"}],
                settings=self.db.get_settings(),
            )
            return [m["content"] for m in saved], llm.disabled_flags

        # Both observed with Gemma 4 26B when the thinking budget ran out mid-notes
        notes = "    *   Activity level: High (evening/night).\n    *   Tone: Polite (keigo).\n"
        draft = "\n    *   *Draft 2 (Dessert/Consultation):*\n        マスター、お疲れ様。\n"

        # Nothing delivered yet: the reply is written again without thinking
        for spilled in (notes, draft):
            self.assertEqual(
                await deliver(spilled, "元気ですよ！\nマスターは？"),
                (["元気ですよ！", "マスターは？"], [False, True]),
            )
        # Retried only once, and notes never reach the user
        self.assertEqual(await deliver(notes, notes), ([], [False, True]))
        # Notes after a real line just end the reply
        self.assertEqual(await deliver("元気ですよ！\n" + notes), (["元気ですよ！"], [False]))
        # Ordinary lists, English lines and colons are untouched
        self.assertEqual(
            await deliver("材料: 卵だ。\n* Point: 混ぜすぎない。\nGood night!"),
            (["材料: 卵だ。", "* Point: 混ぜすぎない。", "Good night!"], [False]),
        )

    async def test_prompts_and_groups_are_setting_neutral(self) -> None:
        from backend.chat_engine import _parse_group_speaker_line
        from backend.main import CreateGroupPayload
        from backend.prompt_builder import GROUP_OPEN_TOPIC_ANGLES, OPEN_TOPIC_ANGLES, build_chat_messages

        school_words = ("学園", "放課後", "部活", "部室", "執務", "生徒", "先生")

        def assert_neutral(text: str) -> None:
            self.assertEqual([w for w in school_words if w in text], [], text)

        for seed in OPEN_TOPIC_ANGLES + GROUP_OPEN_TOPIC_ANGLES:
            assert_neutral(seed)

        chars = self.db.list_characters()
        minato = next(c for c in chars if c["name"] == "ミナト")
        sora = next(c for c in chars if c["name"] == "ソラ")

        # A group created without user_name inherits what its members call the user
        payload = CreateGroupPayload(name="屋上の観望会", member_ids=[minato["id"], sora["id"]])
        group = self.db.create_group(payload.model_dump())
        self.assertEqual(group["user_name"], minato["user_name"])

        members = self.db.get_group_members(group["id"])
        schedule_ctx = evaluate_schedule(datetime(2026, 12, 1, 20, 0), self.db.get_schedules())
        for character, group_members, mode in (
            (group, members, "group_banter"),
            (group, members, "initial"),
            (group, members, "followup"),
            (sora, None, "initial"),
            (sora, None, "followup"),
        ):
            messages, _, _ = await build_chat_messages(
                character=character,
                history=[],
                lore_entries=[],
                schedule_ctx=schedule_ctx,
                settings=self.db.get_settings(),
                proactive_mode=mode,
                group_members=group_members,
            )
            assert_neutral("\n".join(m["content"] for m in messages))

        # A member who is literally named 先生 can speak; the user's own lines are still dropped
        teacher = {**minato, "name": "先生"}
        self.assertEqual(
            _parse_group_speaker_line("先生: 席について", [teacher, sora], sora, user_name="マスター"),
            (teacher, "席について"),
        )
        self.assertEqual(
            _parse_group_speaker_line("マスター: やあ", [teacher, sora], sora, user_name="マスター"),
            (sora, ""),
        )

    async def test_micro_thinking_budget_reaches_llama_server_and_tracks_typed_text(self) -> None:
        import json as _json
        from backend.llm_client import LLMClient, compute_thinking_budget
        from backend.prompt_builder import build_chat_messages

        settings = self.db.get_settings()
        sora = next(c for c in self.db.list_characters() if c["name"] == "ソラ")
        payloads: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payloads.append(_json.loads(request.content))
            return httpx.Response(200, text="data: [DONE]\n\n")

        client = LLMClient()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            with patch.object(client, "_get_client", return_value=http):
                for text in ("今夜、星見えそう？", "あ" * 300):
                    self.db.clear_messages(sora["id"])
                    self.db.add_message(sora["id"], "user", text)
                    messages, _, _ = await build_chat_messages(
                        character=sora,
                        history=self.db.get_messages(sora["id"]),
                        lore_entries=self.db.list_lore(sora["id"]),
                        schedule_ctx=evaluate_schedule(resolve_now(""), self.db.get_schedules()),
                        settings=settings,
                        db=self.db,
                    )
                    self.assertIn("<context>", messages[-1]["content"])
                    async for _chunk in client.stream_chat_completions(messages, settings):
                        pass

                disabled = {**settings, "llm_disable_thinking": True}
                async for _chunk in client.stream_chat_completions(messages, disabled):
                    pass

        short_p, long_p, disabled_p = payloads
        self.assertEqual(
            short_p["thinking_budget_tokens"],
            compute_thinking_budget("今夜、星見えそう？", settings),
        )
        self.assertLess(short_p["thinking_budget_tokens"], 60)
        self.assertEqual(long_p["thinking_budget_tokens"], 500)
        self.assertEqual(
            short_p["max_tokens"], int(settings["max_tokens"]) + short_p["thinking_budget_tokens"]
        )
        self.assertNotIn("thinking_budget_tokens", disabled_p)

    async def test_recursive_world_loader_and_world_store_install(self) -> None:
        import json as _json
        from backend.world_loader import scan_worlds_root
        from backend.world_store import WorldStore

        # 1. Verify recursive multi-tier world_loader finds arbitrarily nested worlds & inherits data_rag
        nested_root = Path(self._tmp_dir.name) / "custom_worlds"
        world_dir = nested_root / "JA" / "DeepWorld"
        (world_dir / "data_rag").mkdir(parents=True)
        (world_dir / "world.json").write_text(
            _json.dumps({"name": "DeepWorld", "language": "JA", "default_user_name": "旅人"}, ensure_ascii=False),
            encoding="utf-8",
        )
        (world_dir / "data_rag" / "shared.json").write_text(
            _json.dumps([{"title": "共有設定", "keywords": "旅,遺跡", "content": "古代の空島群。"}], ensure_ascii=False),
            encoding="utf-8",
        )
        char_dir = world_dir / "RegionA" / "GuildB" / "TeamC" / "Hero"
        char_dir.mkdir(parents=True)
        (char_dir / "profile.json").write_text(
            _json.dumps(
                {
                    "name": "テスト旅人",
                    "persona": "空島を巡る冒険者。",
                    "lore": [{"title": "個人の持ち物", "keywords": "コンパス", "content": "真鍮の羅針盤。"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        scanned = scan_worlds_root(nested_root)
        self.assertEqual(len(scanned["worlds"]), 1)
        self.assertEqual(len(scanned["characters"]), 1)
        loaded_lore_types = {l["title"]: l["rag_type"] for l in scanned["characters"][0]["lore"]}
        self.assertEqual(loaded_lore_types["個人の持ち物"], "character_rag")
        self.assertEqual(loaded_lore_types["共有設定"], "data_rag")

        # 2. Verify WorldStore fetches local OrcaTalk-worlds manifest, searches, and installs into DB
        worlds_repo = Path(__file__).resolve().parents[2] / "OrcaTalk-worlds"
        if (worlds_repo / "manifest.json").is_file():
            install_dst = Path(self._tmp_dir.name) / "installed_worlds"
            store = WorldStore(worlds_dir=install_dst)
            catalog = await store.fetch_catalog(str(worlds_repo / "manifest.json"))
            filtered = store.search_catalog(catalog, query="Starlight", lang="EN")
            self.assertEqual(len(filtered["worlds"]), 1)
            res = await store.install_item(
                repo_url=str(worlds_repo / "manifest.json"),
                item_type="character",
                item_path="EN/StarlightCafe/Staff/NightShift/Sora",
                db=self.db,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(any(c["name"] == "Sora" for c in self.db.list_characters()))

            # Verify /api/worlds/catalog endpoint with local repo path
            app = create_app(db_path=self.db_path)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                api_res = await client.get(
                    "/api/worlds/catalog",
                    params={"repo_url": str(worlds_repo / "manifest.json"), "q": "Minato", "lang": "EN"},
                )
                self.assertEqual(api_res.status_code, 200)
                self.assertEqual(len(api_res.json()["worlds"]), 1)


if __name__ == "__main__":
    unittest.main()
