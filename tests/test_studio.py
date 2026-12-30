"""Character studio: drafts, packs in both directions and test chats."""

from __future__ import annotations

import base64
import copy
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from backend.database import Database
from backend.main import create_app
from backend.studio import MEMORY_CATEGORY, SCHEMA, clean_project, folder_name, write_pack
from backend.world_loader import scan_worlds_root

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


class FakeLLM:
    def __init__(self) -> None:
        self.reply = "うん！"
        self.seen: list[list[dict]] = []
        self.on_chunk = lambda: None
        self.detected_n_ctx = None

    async def detect_n_ctx(self, _settings):
        return None

    async def stream_chat_completions(self, messages, _settings):
        self.seen.append(messages)
        for ch in self.reply:
            self.on_chunk()
            yield ch

    async def aclose(self):
        pass


def sample() -> dict:
    return clean_project(
        {
            "world": {"name": "月の港: A/B", "language": "JA", "default_user_name": "ナギ", "tags": ["海", " "]},
            "characters": [
                {
                    "id": "aaaaaaaa",
                    "name": "アオ",
                    "persona": "灯台守",
                    "speech_style": "〜だよ",
                    "ng_rules": "敬語禁止",
                    "author_note": "短く",
                    "avatar_image": PNG,
                    "example_dialogues": [{"user": "やあ", "assistant": "おー！"}, {"user": "", "assistant": "x"}],
                    "topic_seeds": ["潮の話"],
                    "lore": [
                        {"title": "灯台", "content": "百年前からある", "keywords": "灯台"},
                        {"title": "灯台", "content": "階段は二百段"},
                        {"title": "ひみつ", "content": "ナギの誕生日", "category": MEMORY_CATEGORY},
                    ],
                },
                {"id": "bbbbbbbb", "name": "con", "persona": "船乗り"},
                {"id": "cccccccc", "name": "ソロ", "persona": "ひとり"},
            ],
            "groups": [{"name": "港のみんな", "persona": "集まり", "members": ["aaaaaaaa", "bbbbbbbb", "ffffffff"]}],
            "data_rag": [{"title": "港", "content": "月が近い港", "priority": 99, "always_include": True}],
            "relations": [
                {"source": "aaaaaaaa", "target": "bbbbbbbb", "close": True, "alias": "船長", "topics": ["無茶をする"]},
                {"source": "aaaaaaaa", "target": "", "close": True},
            ],
        }
    )


class StudioTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Database(self.root / "data" / "s.db")
        app = create_app(db_path=self.db.db_path, worlds_dir=self.root / "worlds")
        client = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 5000))
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.engine = app.state.engine
        self.engine.llm_client = self.llm = FakeLLM()

    def _json(self, method: str, path: str, status: int = 200, **kw):
        res = self.client.request(method, path, **kw)
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def _project(self, data: dict) -> int:
        pid = self._json("POST", "/api/studio/projects", json={})["id"]
        self._json("PUT", f"/api/studio/projects/{pid}", json={"revision": 1, "data": data})
        return pid

    def _export(self, pid: int, **params) -> bytes:
        res = self.client.get(f"/api/studio/projects/{pid}/export", params=params)
        self.assertEqual(res.status_code, 200, res.text)
        return res.content

    def _scan(self, archive: bytes) -> dict:
        out = Path(tempfile.mkdtemp(dir=self.root))
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            zf.extractall(out)
        return scan_worlds_root(out)

    # -- drafts -----------------------------------------------------------
    def test_every_schema_field_survives_a_save(self) -> None:
        data = sample()
        for section, item in (("characters", data["characters"][0]), ("groups", data["groups"][0]),
                              ("world", data["world"]), ("lore", data["data_rag"][0]), ("relations", data["relations"][0])):
            keys = {f["key"] for f in SCHEMA[section]} - {"avatar"}
            self.assertLessEqual(keys, set(item), section)
        pid = self._project(data)
        self.assertEqual(self._json("GET", f"/api/studio/projects/{pid}")["data"], data)
        listed = self._json("GET", "/api/studio/projects")["projects"]
        self.assertEqual([(p["name"], p["characters"]) for p in listed], [("月の港: A/B", 3)])

    def test_a_stale_screen_cannot_overwrite_newer_work(self) -> None:
        pid = self._project(sample())
        path = f"/api/studio/projects/{pid}"
        self._json("PUT", path, 409, json={"revision": 1, "data": {}})
        self.assertEqual(self._json("PUT", path, json={"revision": 2, "data": sample()}), {"revision": 3})
        self._json("DELETE", path)
        self._json("PUT", path, 404, json={"revision": 3, "data": {}})

    def test_garbage_becomes_a_complete_document(self) -> None:
        data = clean_project(
            {"world": [], "characters": [{"id": "x", "name": None, "avatar_image": "http://evil/x.png"}, 5],
             "groups": "no", "data_rag": [{"priority": "high"}], "relations": [{"source": 3}]}
        )
        self.assertEqual(data["world"]["language"], "JA")
        self.assertEqual(len(data["characters"]), 1)
        self.assertEqual(data["characters"][0]["avatar_image"], "")
        self.assertRegex(data["characters"][0]["id"], r"^[0-9a-f]{8}$")

    def test_folder_names_work_everywhere(self) -> None:
        used: set[str] = set()
        self.assertEqual(folder_name("a/b:c", used), "a_b_c")
        self.assertEqual(folder_name("A_B_C", used), "A_B_C_2")
        self.assertEqual(folder_name("..", used), "untitled")
        self.assertEqual(folder_name("CON", used), "_CON")
        self.assertEqual(folder_name("data_rag", used), "_data_rag")

    # -- export -------------------------------------------------------------
    def test_export_can_be_read_back_and_leaves_private_things_out(self) -> None:
        pid = self._project(sample())
        check = self._json("GET", f"/api/studio/projects/{pid}/check")
        self.assertEqual((check["problems"], check["memories"], check["user_name"]), ([], 1, "ナギ"))
        archive = self._export(pid)
        self.assertNotIn("ナギ".encode(), b"".join(zipfile.ZipFile(io.BytesIO(archive)).read(n) for n in zipfile.ZipFile(io.BytesIO(archive)).namelist()))
        s = self._scan(archive)
        self.assertEqual([w["name"] for w in s["worlds"]], ["月の港: A/B"])
        people = {c["character"]["name"]: c for c in s["characters"]}
        self.assertEqual(set(people), {"アオ", "con", "ソロ"})
        ao = people["アオ"]["character"]
        self.assertEqual((ao["speech_style"], ao["ng_rules"], ao["author_note"]), ("〜だよ", "敬語禁止", "短く"))
        self.assertEqual(ao["avatar_image"], PNG)
        self.assertEqual(len(ao["example_dialogues"]), 1)
        self.assertEqual(
            [(e["title"], e["rag_type"]) for e in people["アオ"]["lore"]],
            [("灯台", "character_rag"), ("灯台 (2)", "character_rag"), ("港", "data_rag")],
        )
        self.assertEqual(people["ソロ"]["lore"][0]["priority"], 10)
        self.assertEqual(s["groups"][0]["group"]["member_names"], ["アオ", "con"])
        self.assertEqual(
            s["social"],
            {
                "close_relations": {"アオ": ["con"]},
                "speaker_aliases": {"アオ": {"船長": "con"}},
                "consult_seeds": {"アオ": [{"target_name": "con", "topic": "無茶をする"}]},
            },
        )
        full = self._scan(self._export(pid, memories=True, user_name=True))
        self.assertIn("ひみつ", [e["title"] for c in full["characters"] for e in c["lore"]])
        self.assertEqual(full["characters"][0]["character"]["user_name"], "ナギ")

    def test_unfinished_projects_are_not_exported(self) -> None:
        data = sample()
        data["characters"][1]["name"] = "アオ"
        data["groups"][0]["members"] = []
        pid = self._project(data)
        problems = self._json("GET", f"/api/studio/projects/{pid}/check")["problems"]
        self.assertEqual(len(problems), 2)
        self._json("GET", f"/api/studio/projects/{pid}/export", 422)
        self._json("POST", f"/api/studio/projects/{pid}/install", 422)

    # -- installed characters -------------------------------------------------
    def test_shared_knowledge_of_installed_characters_becomes_one_list(self) -> None:
        group = next(c for c in self.db.list_characters() if c["is_group"])
        haru = group["member_ids"][0]
        self.db.create_lore({"character_id": haru, "title": "昨日", "category": MEMORY_CATEGORY, "content": "内緒の話"})
        data = self._json("POST", "/api/studio/projects", json={"character_ids": [group["id"]]})["data"]
        self.assertEqual(len(data["characters"]), len(group["member_ids"]))
        self.assertEqual(len(data["groups"][0]["members"]), len(group["member_ids"]))
        titles = [e["title"] for e in data["data_rag"]]
        self.assertTrue(titles)
        self.assertEqual(len(titles), len(set(titles)))
        self.assertIn("昨日", [e["title"] for e in data["characters"][0]["lore"]])
        self.assertTrue(data["relations"])
        self.assertTrue(data["world"]["name"])

        before = {c["name"]: (c["persona"], len(self.db.list_lore(c["id"]))) for c in self.db.list_characters()}
        with tempfile.TemporaryDirectory() as tmp:
            write_pack(data, Path(tmp), memories=True, user_name=True)
            s = scan_worlds_root(Path(tmp))
        for item in s["characters"]:
            c = item["character"]
            self.assertEqual((c["persona"], len(item["lore"])), before[c["name"]])

    def test_install_updates_without_losing_the_users_own_settings(self) -> None:
        pid = self._project(sample())
        first = self._json("POST", f"/api/studio/projects/{pid}/install")
        self.assertEqual(first["groups"], ["港のみんな"])
        ao = next(c for c in self.db.list_characters() if c["name"] == "アオ")
        self.assertEqual(ao["user_name"], "ナギ")
        self.db.add_message(ao["id"], "user", "消えないで")
        self.db.update_character(ao["id"], {"is_favorite": True})
        self.db.create_lore({"character_id": ao["id"], "title": "自分で足した", "content": "残る"})

        data = sample()
        data["world"]["default_user_name"] = ""
        data["characters"][0]["persona"] = "引退した灯台守"
        data["characters"][0]["lore"][0]["content"] = "建て直した"
        data["groups"][0]["name"] = "港の仲間"
        data["groups"][0]["members"] = ["bbbbbbbb", "cccccccc"]
        self._json("PUT", f"/api/studio/projects/{pid}", json={"revision": 2, "data": data})
        self._json("POST", f"/api/studio/projects/{pid}/install")
        again = self.db.get_character(ao["id"])
        self.assertEqual((again["persona"], again["user_name"], again["is_favorite"]), ("引退した灯台守", "ナギ", True))
        lore = {e["title"]: e["content"] for e in self.db.list_lore(ao["id"])}
        self.assertEqual((lore["灯台"], lore["自分で足した"]), ("建て直した", "残る"))
        self.assertEqual(len(self.db.get_messages(ao["id"])), 1)
        # Only one version of each character stays below worlds/, so a rescan changes nothing.
        kept = scan_worlds_root(self.root / "worlds")
        self.assertEqual(len(kept["worlds"]), 1)
        self.assertEqual(sorted(c["character"]["name"] for c in kept["characters"]), sorted(["アオ", "con", "ソロ"]))

    def test_removing_a_member_in_the_studio_removes_it_from_the_group(self) -> None:
        data = sample()
        data["groups"][0]["members"].append("cccccccc")
        pid = self._project(data)
        self._json("POST", f"/api/studio/projects/{pid}/install")
        self._json("PUT", f"/api/studio/projects/{pid}", json={"revision": 2, "data": sample()})
        self._json("POST", f"/api/studio/projects/{pid}/install")
        members = {c["name"]: c for c in self.db.list_characters()}["港のみんな"]["member_ids"]
        self.assertEqual([self.db.get_character(m)["name"] for m in members], ["アオ", "con"])
        # A pack from someone else only adds members.
        self._post_zip("install", self._export(self._project(data)))
        self.assertEqual(len(self.db.get_character(next(c["id"] for c in self.db.list_characters() if c["name"] == "港のみんな"))["member_ids"]), 3)

    # -- import -----------------------------------------------------------------
    def _post_zip(self, action: str, archive: bytes, status: int = 200):
        return self._json("POST", f"/api/studio/import/{action}", status, content=archive)

    def test_import_shows_what_it_overwrites_first(self) -> None:
        data = sample()
        data["characters"][2]["name"] = "ハル"
        archive = self._export(self._project(data))
        before = self.db.list_characters()
        info = self._post_zip("inspect", archive)
        self.assertEqual({c["name"]: c["exists"] for c in info["characters"]}, {"アオ": False, "con": False, "ハル": True})
        self.assertEqual(self.db.list_characters(), before)
        self.assertFalse((self.root / "worlds").exists())

        draft = self._post_zip("draft", archive)["data"]
        self.assertEqual(len(draft["relations"]), 1)
        self.assertEqual(draft["relations"][0]["alias"], "船長")
        self.assertEqual([e["title"] for e in draft["data_rag"]], ["港"])
        self.assertEqual(self.db.list_characters(), before)

        haru = next(c for c in before if c["name"] == "ハル")
        self._post_zip("install", archive)
        self.assertEqual(self.db.get_character(haru["id"])["user_name"], haru["user_name"])
        self.assertEqual(self.db.get_character(haru["id"])["persona"], "ひとり")

    def test_bad_archives_change_nothing(self) -> None:
        def pack(files: dict[str, str]) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for name, text in files.items():
                    zf.writestr(name, text)
            return buf.getvalue()

        before = self.db.list_characters()
        self._post_zip("install", b"nope", 422)
        self._post_zip("install", pack({"a.txt": "x"}), 422)
        self._post_zip("install", pack({"world.json": "{}", "../../evil.json": "{}"}), 422)
        self.assertFalse((self.root.parent / "evil.json").exists())
        # A world at the top of the ZIP works; programs are not copied and web images are dropped.
        self._post_zip(
            "install",
            pack(
                {
                    "world.json": json.dumps({"name": "根っこ", "language": "../x"}),
                    "run.exe": "MZ",
                    "a/profile.json": json.dumps({"name": "外", "persona": "p", "avatar_image": "https://evil/x.png"}),
                }
            ),
        )
        new = [c for c in self.db.list_characters() if c["id"] not in {b["id"] for b in before}]
        self.assertEqual([(c["name"], c["avatar_image"]) for c in new], [("外", "")])
        self.assertTrue((self.root / "worlds" / "JA" / "根っこ" / "world.json").is_file())
        self.assertEqual(list(self.root.rglob("run.exe")), [])

    # -- test chat ---------------------------------------------------------------
    def _preview(self, data: dict, target: str, status: int = 200, history=None):
        body = {"data": data, "target": target, "history": history or [{"role": "user", "text": "灯台ってどんなとこ？"}]}
        return self._json("POST", "/api/studio/preview", status, json=body)

    def _counts(self) -> list[int]:
        with self.db._connect() as conn:
            tables = ("messages", "lore_entries", "social_events", "characters", "runtime_state", "studio_projects")
            return [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables]

    def test_preview_answers_as_the_draft_and_stores_nothing(self) -> None:
        before = self._counts()
        self.llm.reply = "<think>考える</think>階段がすごいよ！\n（笑う）\n見においで"
        lines = self._preview(sample(), "aaaaaaaa")["lines"]
        self.assertEqual([l["text"] for l in lines], ["階段がすごいよ！", "見においで"])
        prompt = json.dumps(self.llm.seen[-1], ensure_ascii=False)
        for needed in ("灯台守", "敬語禁止", "ナギ", "月が近い港", "百年前からある"):
            self.assertIn(needed, prompt)
        self.assertEqual(self._counts(), before)

    def test_group_preview_names_the_speakers(self) -> None:
        data = sample()
        self.llm.reply = "アオ: やあ\ncon: おう"
        lines = self._preview(data, data["groups"][0]["id"])["lines"]
        self.assertEqual(lines, [{"speaker": "アオ", "text": "やあ"}, {"speaker": "con", "text": "おう"}])

    def test_preview_gives_way_to_a_real_conversation(self) -> None:
        real = self.engine.generation_queue.has_user_work
        self.addCleanup(setattr, self.engine.generation_queue, "has_user_work", real)
        self.engine.generation_queue.has_user_work = lambda: True
        self._preview(sample(), "aaaaaaaa", 409)
        self.assertEqual(self.engine.generation_queue.active_count, 0)
        self._preview(sample(), "ffffffff", 422)

        def broken():
            raise RuntimeError("down")

        self.engine.generation_queue.has_user_work = real
        self.llm.on_chunk = broken
        self._preview(sample(), "aaaaaaaa", 502)

    def test_sample_is_not_modified_by_cleaning(self) -> None:
        data = sample()
        self.assertEqual(clean_project(copy.deepcopy(data)), data)


if __name__ == "__main__":
    unittest.main()
