"""Desktop backup dialog against a real hub."""

from __future__ import annotations

import zipfile
from unittest.mock import patch

from PySide6.QtWidgets import QMessageBox

from pc_app.features.backup import BackupDialog
from tests.pc_harness import PCFeatureTestCase


class PCBackupTests(PCFeatureTestCase):
    start_ws = True

    def test_save_restore_and_export(self) -> None:
        self.db.add_message(self.cid, "user", "復元で戻ってくる発言")
        dlg = BackupDialog(self.win)
        idle = lambda: not dlg.runner.busy

        archive = self.root / "backup.zip"
        dlg.save_backup(archive)
        self.wait(idle)
        self.assertTrue(zipfile.is_zipfile(archive), dlg.status.text())

        self.db.clear_messages(self.cid)
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Cancel):
            dlg.inspect(archive)
            self.wait(idle)
        self.assertEqual(self.db.get_messages(self.cid), [])

        with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok):
            dlg.inspect(archive)
            self.wait(lambda: "復元しました" in dlg.status.text())
        self.assertEqual([m["content"] for m in self.win.state["messages"]], ["復元で戻ってくる発言"])

        out = self.root / "talk.txt"
        dlg.export(out, "txt", self.cid)
        self.wait(idle)
        self.assertIn("復元で戻ってくる発言", out.read_text("utf-8"))

        bad = self.root / "bad.zip"
        bad.write_bytes(b"not a zip")
        dlg.inspect(bad)
        self.wait(idle)
        self.assertIn("バックアップファイルではありません", dlg.status.text())
        self.assertEqual(list(self.root.glob("*.part")), [])
