"""Self-contained desktop features, opened from the main window's tools menu."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow


@dataclass(frozen=True)
class Tool:
    label: str
    module: str  # imported on first use; must expose open_dialog(window)

    def open(self, window: "OrcaMainWindow") -> None:
        import_module(f"{__name__}.{self.module}").open_dialog(window)


TOOLS: tuple[Tool, ...] = (
    Tool("📊 トーク統計", "stats"),
    Tool("🔊 読み上げ", "speech"),
    Tool("🎨 キャラ工房", "studio"),
    Tool("💾 バックアップ・書き出し", "backup"),
)
