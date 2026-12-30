"""Reading messages aloud with the voices installed on this PC."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from pc_app.features.common import hint_label
from pc_app.features.speech_text import clean_text, default_tone, is_japanese, split_text
from pc_app.theme import DANGER_RED, DIALOG_COMMON_QSS, set_button_role

if TYPE_CHECKING:
    from PySide6.QtTextToSpeech import QTextToSpeech, QVoice

    from pc_app.main_window import OrcaMainWindow

NO_ENGINE = "このPCでは音声合成を使えません。"
NO_JAPANESE = (
    "日本語の声が見つかりません。Windowsなら「設定 → 時刻と言語 → 音声認識」で日本語の音声を追加してください。"
)


class Profile(NamedTuple):
    voice: str  # "" picks one by language
    pitch: float
    rate: float


class _Chunk(NamedTuple):
    msg_id: int
    text: str
    voice: "QVoice"
    pitch: float
    rate: float


def local_settings() -> QSettings:
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "OrcaTalk", "speech")


class SpeechPlayer(QObject):
    """One queue of messages to read. The voices are only looked up on first use."""

    current_changed = Signal(int)  # id of the message being read, 0 when silent
    failed = Signal(str)

    def __init__(self, window: "OrcaMainWindow", engine: str = "") -> None:
        super().__init__(window)
        self.win = window
        self.settings = local_settings()
        self.current_id = 0
        self._engine_name = engine
        self._tts: Optional["QTextToSpeech"] = None
        self._voices: dict[str, "QVoice"] = {}
        self._queue: deque[_Chunk] = deque()
        self._speaking = False
        window.hub_event.connect(self._on_hub_event)

    # -- settings -----------------------------------------------------------
    @property
    def auto(self) -> bool:
        return self.settings.value("auto", False, type=bool)

    @auto.setter
    def auto(self, on: bool) -> None:
        self.settings.setValue("auto", on)
        if not on:
            self.stop()

    def profile(self, character_id: int) -> Profile:
        pitch, rate = default_tone(character_id)
        get = self.settings.value
        return Profile(
            str(get(f"voice/{character_id}/name", "")),
            float(get(f"voice/{character_id}/pitch", pitch)),
            float(get(f"voice/{character_id}/rate", rate)),
        )

    def set_profile(self, character_id: int, profile: Profile) -> None:
        self.settings.setValue(f"voice/{character_id}/name", profile.voice)
        self.settings.setValue(f"voice/{character_id}/pitch", profile.pitch)
        self.settings.setValue(f"voice/{character_id}/rate", profile.rate)

    # -- voices ---------------------------------------------------------------
    def voices(self) -> dict[str, "QVoice"]:
        """Installed voices by "language|name", Japanese first."""
        if self._tts is None:
            from PySide6.QtTextToSpeech import QTextToSpeech

            tts = QTextToSpeech(self._engine_name, self) if self._engine_name else QTextToSpeech(self)
            found: list[tuple[str, "QVoice"]] = []
            if tts.state() != QTextToSpeech.State.Error:
                for locale in tts.availableLocales():
                    tts.setLocale(locale)
                    found += [(f"{locale.name()}|{v.name()}", v) for v in tts.availableVoices()]
            self._voices = dict(sorted(found, key=lambda kv: (not kv[0].startswith("ja"), kv[0])))
            if not self._voices:
                tts.deleteLater()  # look again next time: a voice may be installed meanwhile
                return {}
            self._tts = tts
            tts.stateChanged.connect(self._on_state)
        return self._voices

    def _pick_voice(self, name: str, text: str) -> tuple[Optional["QVoice"], str]:
        voices = self.voices()
        if not voices:
            return None, NO_ENGINE
        if name in voices:
            return voices[name], ""
        if is_japanese(text):
            key = next(iter(voices))
            return (voices[key], "") if key.startswith("ja") else (None, NO_JAPANESE)
        return next(iter(voices.values())), ""

    # -- playback ---------------------------------------------------------------
    def enqueue(self, msg_id: int, character_id: int, text: str, profile: Optional[Profile] = None) -> str:
        """Read ``text`` after everything queued before. Returns why it cannot, or ""."""
        profile = profile or self.profile(character_id)
        text = clean_text(text)
        if not text:
            return "読み上げる文字がありません。"
        voice, problem = self._pick_voice(profile.voice, text)
        if voice is None:
            return problem
        self._queue.extend(
            _Chunk(msg_id, part, voice, profile.pitch, profile.rate) for part in split_text(text)
        )
        self._advance()
        return ""

    def toggle(self, message: dict[str, Any]) -> None:
        """The button on a bubble: read this message now, or stop reading it."""
        msg_id = int(message["id"])
        was_playing = self.current_id == msg_id
        self.stop()
        if not was_playing:
            problem = self.enqueue(msg_id, speaker_of(message), str(message.get("content") or ""))
            if problem:
                self.failed.emit(problem)

    def stop(self) -> None:
        self._queue.clear()
        if self._speaking and self._tts is not None:
            self._tts.stop()  # _on_state continues once the engine is silent
            self._on_state(self._tts.state())
        self._set_current(0)

    def _advance(self) -> None:
        from PySide6.QtTextToSpeech import QTextToSpeech

        if self._speaking or not self._queue:
            return
        chunk = self._queue.popleft()
        tts = self._tts
        tts.setLocale(chunk.voice.locale())
        tts.setVoice(chunk.voice)
        # Qt counts from -1 to 1 around the normal voice.
        tts.setPitch(max(-1.0, min(1.0, chunk.pitch - 1)))
        tts.setRate(max(-1.0, min(1.0, chunk.rate - 1)))
        self._speaking = True
        self._set_current(chunk.msg_id)
        tts.say(chunk.text)
        if tts.state() == QTextToSpeech.State.Error:
            self._on_state(tts.state())

    def _on_state(self, state: Any) -> None:
        from PySide6.QtTextToSpeech import QTextToSpeech

        if not self._speaking:
            return
        if state == QTextToSpeech.State.Error:
            self._queue.clear()
            self.failed.emit(self._tts.errorString() or NO_ENGINE)
        elif state != QTextToSpeech.State.Ready:
            return
        self._speaking = False
        if self._queue:
            self._advance()
        else:
            self._set_current(0)

    def _set_current(self, msg_id: int) -> None:
        if msg_id != self.current_id:
            self.current_id = msg_id
            self.current_changed.emit(msg_id)

    def _on_hub_event(self, data: dict[str, Any]) -> None:
        msg = data.get("message")
        if data.get("type") != "message" or not msg or msg.get("role") != "assistant" or not self.auto:
            return
        active = self.win.state.get("active_character") or {}
        if msg.get("character_id") != active.get("id") or self.win.history.viewing_past:
            return
        muted = any(
            c["id"] == active["id"] and c.get("is_muted") for c in self.win.state.get("characters") or []
        )
        if not muted and can_speak(msg):
            self.enqueue(int(msg["id"]), speaker_of(msg), str(msg.get("content") or ""))


def speaker_of(message: dict[str, Any]) -> int:
    return int(message.get("sender_character_id") or message.get("character_id") or 0)


def can_speak(message: dict[str, Any]) -> bool:
    """Files and stamps have no words of their own."""
    metadata = message.get("metadata") or {}
    return (
        message.get("role") == "assistant"
        and not metadata.get("attachment")
        and not metadata.get("stamp")
        and bool(clean_text(str(message.get("content") or "")))
    )


class SpeechDialog(QDialog):
    def __init__(self, window: "OrcaMainWindow") -> None:
        super().__init__(window)
        self.player: SpeechPlayer = window.speech
        self.setWindowTitle("読み上げ")
        self.setMinimumWidth(460)
        self.setStyleSheet(DIALOG_COMMON_QSS)
        root = QVBoxLayout(self)
        root.setSpacing(12)

        self.auto = QCheckBox("届いた返信を自動で読み上げる")
        self.auto.setChecked(self.player.auto)
        self.auto.toggled.connect(lambda on: setattr(self.player, "auto", on))
        root.addWidget(self.auto)
        root.addWidget(
            hint_label(
                "いま開いているトークの新着だけを読みます。通知をオフにしたキャラは読みません。"
                "1つずつ聞くときは、吹き出しの横のスピーカーを押してください。"
            )
        )

        box = QGroupBox("キャラごとの声")
        form = QFormLayout(box)
        self.character = QComboBox()
        for c in window.state.get("characters") or []:
            if not c.get("is_group"):
                self.character.addItem(c["name"], int(c["id"]))
        self.voice = QComboBox()
        self.voice.addItem("おまかせ", "")
        voices = self.player.voices()
        for key, voice in voices.items():
            language = voice.locale().nativeLanguageName() or voice.locale().name()
            self.voice.addItem(f"{voice.name()}（{language}）", key)
        self.pitch = self._slider(50, 160)
        self.rate = self._slider(60, 160)
        form.addRow("キャラ", self.character)
        form.addRow("声", self.voice)
        form.addRow("高さ", self.pitch)
        form.addRow("速さ", self.rate)
        self.test_btn = QPushButton("この声で試す")
        set_button_role(self.test_btn, "primary")
        self.test_btn.clicked.connect(self._test)
        form.addRow(self.test_btn)
        root.addWidget(box)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color: {DANGER_RED}; font-size: 12px;")
        root.addWidget(self.status)
        root.addWidget(hint_label("この設定は、このPCの中だけに保存されます。"))
        if not voices:
            box.setEnabled(False)
            self.auto.setEnabled(False)
            self.status.setText(NO_ENGINE)
        elif not next(iter(voices)).startswith("ja"):
            self.status.setText(NO_JAPANESE)

        self.player.failed.connect(self.status.setText)
        self._shown: Optional[int] = None  # whose voice the controls show
        self.character.currentIndexChanged.connect(self._show_profile)
        self._show_profile()
        for signal in (self.voice.activated, self.pitch.sliderReleased, self.rate.sliderReleased):
            signal.connect(self._save)
        # Keyboard and wheel changes do not release the slider.
        self.finished.connect(lambda _r: self._save())

    @staticmethod
    def _slider(low: int, high: int) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        return slider

    def _show_profile(self) -> None:
        self._save()
        self._shown = self.character.currentData()
        if self._shown is None:
            return
        profile = self.player.profile(self._shown)
        self.voice.setCurrentIndex(max(0, self.voice.findData(profile.voice)))
        self.pitch.setValue(round(profile.pitch * 100))
        self.rate.setValue(round(profile.rate * 100))

    def _profile(self) -> Profile:
        return Profile(self.voice.currentData() or "", self.pitch.value() / 100, self.rate.value() / 100)

    def _save(self) -> None:
        if self._shown is None or not self.voice.isEnabled():
            return
        if self._profile() != self.player.profile(self._shown):
            self.player.set_profile(self._shown, self._profile())

    def _test(self) -> None:
        self._save()
        self.status.clear()
        self.player.stop()
        self.status.setText(
            self.player.enqueue(-1, self._shown or 0, f"こんにちは、{self.character.currentText()}だよ。")
        )


def open_dialog(window: "OrcaMainWindow") -> None:
    SpeechDialog(window).exec()
