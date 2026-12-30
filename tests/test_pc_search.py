"""Desktop message search, jumping into the past and returning to the latest message."""

from __future__ import annotations

from tests.pc_harness import PCFeatureTestCase


class PCSearchTests(PCFeatureTestCase):
    start_ws = True

    def setUp(self) -> None:
        super().setUp()
        self.other = next(
            int(c["id"]) for c in self.win.state["characters"] if int(c["id"]) != self.cid
        )
        self.target = int(self.db.add_message(self.other, "user", "深海ソーダの話")["id"])
        for i in range(400):
            self.db.add_message(self.other, "user", f"発言{i}")
        self.bar = self.win.scroll_area.verticalScrollBar()

    def shown(self) -> list[str]:
        return [m["content"] for m in self.win.state["messages"]]

    def jump(self) -> None:
        self.win.char_search.setText("ソーダ")
        panel = self.win.search_panel
        self.wait(lambda: panel.list.count() == 1)
        self.assertTrue(panel.isVisible())
        panel.list.itemClicked.emit(panel.list.item(0))

    def test_jump_shows_the_message_and_new_ones_wait_until_return(self) -> None:
        self.jump()
        self.assertEqual(int(self.win.state["active_character"]["id"]), self.other)
        self.assertTrue(self.win.history.viewing_past)
        bubble = self.win._bubble_widgets[self.target]
        self.wait(lambda: self.bar.value() <= bubble.y() <= self.bar.value() + self.win.scroll_area.viewport().height())

        before = self.shown()
        reply = self.db.add_message(self.other, "assistant", "新着だよ")
        self.win._on_ws_event({"type": "message", "message": reply})
        self.win._resync_after_connect()
        self.assertEqual(self.shown(), before)
        self.assertIn("1件", self.win.btn_scroll_latest.text())
        self.assertEqual(self.db.get_character_unread_count(self.other), 1)

        self.win.btn_scroll_latest.click()
        self.assertFalse(self.win.history.viewing_past)
        self.assertEqual(self.shown()[-1], "新着だよ")
        self.assertNotIn("件", self.win.btn_scroll_latest.text())

    def test_scrolling_loads_both_directions_without_gaps(self) -> None:
        self.jump()
        everything = [m["content"] for m in self.db.get_messages(self.other, -1)]

        def scroll_to_end() -> bool:
            self.bar.setValue(self.bar.maximum())
            return not self.win.history.viewing_past

        self.wait(scroll_to_end, 30)
        self.assertEqual(self.shown(), everything)

        self.win.history.go_to_latest()
        self.win.history.show_latest(self.db.get_messages(self.other, 150))

        def scroll_to_start() -> bool:
            self.bar.setValue(0)
            return not self.win.history.has_older

        self.wait(scroll_to_start, 30)
        self.assertEqual(self.shown(), everything)
        # A reconnect must not throw the loaded pages away.
        self.win._resync_after_connect()
        self.assertEqual(self.shown(), everything)

    def test_sending_returns_to_the_latest_message(self) -> None:
        self.jump()
        self.win.input_edit.setPlainText("いま送るね")
        self.win.send_current_message()
        self.assertFalse(self.win.history.viewing_past)
        self.wait(lambda: self.shown()[-1] == "いま送るね" or "いま送るね" in self.shown())

    def test_no_hit_and_clearing_the_box(self) -> None:
        panel = self.win.search_panel
        self.win.char_search.setText("絶対にない語")
        self.wait(lambda: "ありません" in panel.title.text())
        self.win.char_search.clear()
        self.assertFalse(panel.isVisible())
