"""Desktop character studio against a real hub."""

from __future__ import annotations

import zipfile
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QMessageBox

from pc_app.features.studio import StudioEditor, StudioHome
from tests.pc_harness import PCFeatureTestCase

YES = QMessageBox.StandardButton.Yes
NO = QMessageBox.StandardButton.No


class FakeLLM:
    async def detect_n_ctx(self, _settings):
        return None

    async def stream_chat_completions(self, _messages, _settings):
        yield "灯台へ\nようこそ"

    async def aclose(self):
        pass


class PCStudioTests(PCFeatureTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = StudioHome(self.win)
        self.home.show()
        self._idle(self.home)

    def _idle(self, dlg) -> None:
        self.wait(lambda: not dlg.runner.busy)

    def _editor(self) -> StudioEditor:
        self._idle(self.home)
        self.assertIsNotNone(self.home.editor, self.home.status.text())
        return self.home.editor

    def _saved(self, ed: StudioEditor) -> dict:
        self.wait(lambda: not ed._dirty and not ed._saver.busy)
        return self.home.rest.call("GET", f"/api/studio/projects/{ed.project_id}")["data"]

    def test_write_try_and_share_a_character(self) -> None:
        self.engine.llm_client = FakeLLM()
        self.home.create([])
        ed = self._editor()
        ed.tabs.setCurrentIndex(6)
        self._idle(ed)
        self.wait(lambda: ed.finish_info)
        self.assertEqual(len(ed.finish_info["problems"]), 3)

        ed.tabs.setCurrentIndex(0)
        ed.project["world"]["name"] = "月の港"
        ed.tabs.setCurrentIndex(1)
        form = ed.editor.form
        form.controls["name"].setText("アオ")
        form.controls["persona"].setPlainText("灯台守")
        form.controls["topic_seeds"].setPlainText("潮\n\n星")
        form.controls["example_dialogues"]._add()
        self.assertEqual(ed.editor.list.item(0).text(), "アオ")
        ed.editor.add()
        ed.editor.form.controls["name"].setText("ナミ")
        ed.editor.form.controls["persona"].setPlainText("船乗り")
        ed.tabs.setCurrentIndex(2)
        ed.editor.add()
        ed.editor.form.controls["name"].setText("港")
        for box in ed.editor.form.controls["members"].findChildren(QCheckBox):
            box.setChecked(True)
        ed.tabs.setCurrentIndex(4)
        ed.editor.add()
        ed.editor.form.controls["source"].setCurrentIndex(1)
        ed.editor.form.controls["target"].setCurrentIndex(2)
        self.assertEqual(ed.editor.list.item(0).text(), "アオ → ナミ")
        data = self._saved(ed)
        self.assertEqual(data["characters"][0]["topic_seeds"], ["潮", "星"])
        self.assertEqual(len(data["groups"][0]["members"]), 2)
        self.assertEqual(data["relations"][0]["target"], data["characters"][1]["id"])

        ed.tabs.setCurrentIndex(5)
        ed.input.setText("やあ")
        ed.send()
        ed.tabs.setCurrentIndex(0)  # the answer arrives while another page is open
        self.wait(lambda: not ed.talker.busy)
        ed.tabs.setCurrentIndex(5)
        self.assertIn("ようこそ", ed.log.toPlainText())

        ed.tabs.setCurrentIndex(6)
        self.wait(lambda: ed.finish_info)
        self.assertEqual(ed.finish_info["problems"], [])
        out = self.root / "world.zip"
        ed.export(out)
        self._idle(ed)
        self.assertTrue(zipfile.is_zipfile(out), ed.status.text())
        ed.install()
        self._idle(ed)
        self.assertIn("アオ", ed.status.text())
        self.assertIn("アオ", [c["name"] for c in self.db.list_characters()])

        ed.tabs.setCurrentIndex(1)
        with patch.object(QMessageBox, "question", return_value=YES):
            ed.editor.remove()
        data = self._saved(ed)
        self.assertEqual((len(data["characters"]), len(data["groups"][0]["members"]), data["relations"]), (1, 1, []))
        ed.reject()
        self.wait(lambda: not ed.isVisible())

        with patch.object(StudioHome, "ask_import", return_value="draft") as ask:
            self._idle(self.home)
            self.home.inspect_pack(out)
            self.wait(lambda: self.home.editor is not ed)
        self.assertIn("上書き", ask.call_args.args[0])
        self.assertEqual(len(self.home.editor.project["characters"]), 2)
        self.home.editor.reject()
        self.wait(lambda: not self.home.editor.isVisible())

    def test_closing_saves_and_a_conflict_is_reported(self) -> None:
        for i in range(self.home.installed.count()):
            self.home.installed.item(i).setCheckState(Qt.CheckState.Checked)
        self.home.create_from_installed()
        ed = self._editor()
        self.assertTrue(ed.project["characters"])
        for index in range(ed.tabs.count()):
            ed.tabs.setCurrentIndex(index)
            self._idle(ed)
        ed.tabs.setCurrentIndex(0)
        ed.project["world"]["name"] = "閉じる前の変更"
        ed.changed()
        ed.close()
        self.wait(lambda: not ed.isVisible())
        path = f"/api/studio/projects/{ed.project_id}"
        self.assertEqual(self.home.rest.call("GET", path)["data"]["world"]["name"], "閉じる前の変更")

        self._idle(self.home)
        self.home.edit_selected()
        self.wait(lambda: self.home.editor is not ed)
        ed = self.home.editor
        now = self.home.rest.call("GET", path)
        self.home.rest.call("PUT", path, {"revision": now["revision"], "data": now["data"]})
        ed.changed()
        with patch.object(QMessageBox, "question", return_value=NO):
            ed.reject()
            self.wait(lambda: ed._conflict)
        self.assertTrue(ed.isVisible())
        self.assertIn("別の画面", ed.save_status.text())
        with patch.object(QMessageBox, "question", return_value=YES):
            ed.reject()
            self.wait(lambda: not ed.isVisible())
