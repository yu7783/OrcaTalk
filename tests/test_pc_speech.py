"""Reading aloud on the desktop, with Qt's mock speech engine."""

from __future__ import annotations

import unittest

from pc_app.features import speech_text
from pc_app.features.speech import NO_JAPANESE, Profile, SpeechDialog, SpeechPlayer
from tests.pc_harness import PCFeatureTestCase

ANNE = "en_GB|Anne"


class SpeechTextTests(unittest.TestCase):
    def test_links_emoji_and_markup_are_not_read(self) -> None:
        clean = speech_text.clean_text
        self.assertEqual(clean("見て！ https://example.com/a?b=1 すごいよ😊✨"), "見て！ すごいよ")
        self.assertEqual(clean("これhttps://example.com/xを見て"), "これ を見て")
        self.assertEqual(clean("**大事**な話👨‍👩‍👧"), "大事 な話")
        self.assertEqual(clean("😂👍🏽🇯🇵❤️"), "")
        self.assertEqual(clean("…！？"), "")

    def test_long_text_is_split_without_losing_words(self) -> None:
        text = "今日はいい天気だね。" * 30 + "あ" * 300 + "、" + "い" * 10
        parts = speech_text.split_text(text)
        self.assertEqual("".join(parts), text)
        self.assertLessEqual(max(map(len, parts)), speech_text.MAX_CHUNK)
        self.assertEqual(speech_text.split_text("おはよう！\n元気？"), ["おはよう！元気？"])

    def test_characters_sound_different(self) -> None:
        self.assertEqual(len({speech_text.default_tone(i) for i in range(1, 8)}), 7)


class PCSpeechTests(PCFeatureTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.speech = SpeechPlayer(self.win, engine="mock")
        self.win.speech = self.speech
        self.speech.current_changed.connect(self.win._mark_speaking)
        self.spoken: list[int] = []
        self.speech.current_changed.connect(self.spoken.append)
        self.speech.set_profile(self.cid, Profile(ANNE, 1.2, 1.0))

    def arrive(self, text: str, **extra) -> int:
        msg = self.db.add_message(self.cid, "assistant", text, **extra)
        self.win._on_ws_event({"type": "message", "message": msg})
        return int(msg["id"])

    def test_new_messages_are_read_in_order_only_when_enabled(self) -> None:
        self.arrive("オフのとき")
        self.assertEqual(self.spoken, [])
        self.speech.auto = True
        first, second = self.arrive("ひとつめ"), self.arrive("ふたつめ。" * 40)
        self.arrive("😊")
        self.arrive("ファイル", metadata={"attachment": {"id": "x", "filename": "a.md"}})
        self.wait(lambda: self.speech.current_id == 0)
        self.assertEqual(self.spoken, [first, second, 0])

        self.win.state["characters"][0]["is_muted"] = True
        for c in self.win.state["characters"]:
            c["is_muted"] = True
        self.arrive("ミュート中")
        self.assertEqual(self.spoken[-1], 0)

    def test_button_starts_stops_and_switches(self) -> None:
        a, b = self.arrive("a b c d e f g h"), self.arrive("i j k l m n")
        rows = self.win._bubble_widgets
        rows[a].speak_btn.click()
        self.assertEqual(self.speech.current_id, a)
        self.assertIn("止める", rows[a].speak_btn.toolTip())
        rows[b].speak_btn.click()
        self.wait(lambda: self.speech.current_id == b)
        self.assertNotIn("止める", rows[a].speak_btn.toolTip())
        rows[b].speak_btn.click()
        self.assertEqual(self.speech.current_id, 0)

        rows[a].speak_btn.click()
        self.win.open_chat(next(c["id"] for c in self.win.state["characters"] if c["id"] != self.cid))
        self.assertEqual(self.speech.current_id, 0)

    def test_japanese_needs_a_japanese_voice(self) -> None:
        problems: list[str] = []
        self.speech.failed.connect(problems.append)
        self.speech.set_profile(self.cid, Profile("", 1.0, 1.0))
        self.win._bubble_widgets[self.arrive("こんにちは")].speak_btn.click()
        self.assertEqual(problems, [NO_JAPANESE])
        self.win._bubble_widgets[self.arrive("hello")].speak_btn.click()
        self.assertNotEqual(self.speech.current_id, 0)

    def test_dialog_keeps_a_voice_per_character(self) -> None:
        dlg = SpeechDialog(self.win)
        self.addCleanup(dlg.deleteLater)
        dlg.character.setCurrentIndex(dlg.character.findData(self.cid))
        self.assertEqual(dlg.voice.currentData(), ANNE)
        dlg.pitch.setValue(150)
        dlg.character.setCurrentIndex((dlg.character.currentIndex() + 1) % dlg.character.count())
        self.assertEqual(dlg.voice.currentData(), "")
        dlg.auto.setChecked(True)
        dlg.done(0)
        again = SpeechPlayer(self.win, engine="mock")
        self.assertEqual(again.profile(self.cid), Profile(ANNE, 1.5, 1.0))
        self.assertTrue(again.auto)
