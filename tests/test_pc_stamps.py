"""Stamps and reactions in the desktop app against a real hub."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QPushButton

from backend.stamps import REACTIONS, STAMPS
from pc_app.features.stamps import stamp_menu, stamp_pixmap
from tests.pc_harness import PCFeatureTestCase


class PCStampTests(PCFeatureTestCase):
    start_ws = True

    def test_send_a_stamp_and_react(self) -> None:
        self.db.update_settings({"llm_base_url": "http://127.0.0.1:9/v1"})
        self.assertTrue(all(not stamp_pixmap(s, 40).isNull() for s in STAMPS))
        mid = self.db.add_message(self.cid, "assistant", "新作できたよ")["id"]
        self.db.add_message(self.cid, "assistant", "[スタンプ] 笑", metadata={"stamp": "laugh"})
        self.win.bootstrap()
        self.wait(lambda: mid in self.win._bubble_widgets)

        menu = stamp_menu(self.win, self.win.send_stamp)
        buttons = menu.findChildren(QPushButton)
        self.assertEqual(len(buttons), len(STAMPS))
        buttons[1].click()
        self.wait(lambda: self.win.state["messages"][-1]["metadata"].get("stamp") == "yay")
        row = self.win._bubble_widgets[self.win.state["messages"][-1]["id"]]
        self.assertTrue(any(not w.pixmap().isNull() for w in row.findChildren(QLabel)))

        row = self.win._bubble_widgets[mid]
        self.assertTrue(row.reactions.isHidden())
        row._react(REACTIONS[0])
        self.assertEqual([c.text() for c in row.reactions.chips], [REACTIONS[0]])
        self.assertEqual(self.db.get_message(mid)["id"], mid)
        row._react(REACTIONS[1])
        self.assertEqual(self.db.get_messages(self.cid)[0]["reactions"][0]["emoji"], REACTIONS[1])
        row.reactions.chips[0].click()  # the same one again takes it back
        self.assertEqual(row.reactions.chips, [])
        self.assertNotIn("reactions", self.db.get_messages(self.cid)[0])

        # A change made on another device arrives as an event.
        self.win.rest.react(mid, REACTIONS[3])
        self.wait(lambda: [c.text() for c in row.reactions.chips] == [REACTIONS[3]])
