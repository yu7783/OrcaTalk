"""Backup, restore and chat export dialog."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from pc_app.features.common import BusyRunner, hint_label
from pc_app.theme import DIALOG_COMMON_QSS, set_button_role

if TYPE_CHECKING:
    from pc_app.main_window import OrcaMainWindow

_ZIP_FILTER = "OrcaTalk バックアップ (*.zip)"


def describe_backup(info: dict[str, Any]) -> str:
    c = info.get("counts") or {}
    when = str(info.get("created_at") or "").replace("T", " ")[:16]
    return (
        f"{when} のバックアップ\n"
        f"メッセージ {c.get('messages', 0)}件 / キャラ {c.get('characters', 0)}人 / "
        f"グループ {c.get('groups', 0)} / 知識 {c.get('lore', 0)}件 / 添付 {c.get('attachments', 0)}件"
    )


class BackupDialog(QDialog):
    def __init__(self, window: "OrcaMainWindow") -> None:
        super().__init__(window)
        self.window_ = window
        self.rest = window.rest
        self.setWindowTitle("バックアップ・書き出し")
        self.setMinimumWidth(500)
        self.setStyleSheet(DIALOG_COMMON_QSS)

        root = QVBoxLayout(self)
        root.setSpacing(12)

        save_box, save_lay = self._section("バックアップ")
        save_lay.addWidget(
            hint_label(
                "会話・キャラ・知識・設定・添付ファイルを1つのZIPに保存します。"
                "APIキーと、ペアリングしたスマホの情報は入りません。"
            )
        )
        self.save_btn = QPushButton("バックアップを保存...")
        set_button_role(self.save_btn, "primary")
        self.save_btn.clicked.connect(self._choose_backup_target)
        save_lay.addWidget(self.save_btn)
        root.addWidget(save_box)

        restore_box, restore_lay = self._section("復元")
        restore_lay.addWidget(
            hint_label("接続先・APIキー・スマホの接続設定は、このPCのものがそのまま残ります。")
        )
        self.restore_btn = QPushButton("バックアップから復元...")
        self.restore_btn.clicked.connect(self._choose_restore_source)
        restore_lay.addWidget(self.restore_btn)
        root.addWidget(restore_box)

        export_box, export_lay = self._section("トークを読める形で書き出す")
        self.target = QComboBox()
        self.target.addItem("すべてのトーク（ZIP）", None)
        active_id = (window.state.get("active_character") or {}).get("id")
        for c in window.state.get("characters") or []:
            self.target.addItem(c["name"], int(c["id"]))
            if c["id"] == active_id:
                self.target.setCurrentIndex(self.target.count() - 1)
        export_lay.addWidget(self.target)
        row = QHBoxLayout()
        self.html_btn = QPushButton("HTMLで保存...")
        self.html_btn.clicked.connect(lambda: self._choose_export_target("html"))
        self.txt_btn = QPushButton("テキストで保存...")
        self.txt_btn.clicked.connect(lambda: self._choose_export_target("txt"))
        row.addWidget(self.html_btn)
        row.addWidget(self.txt_btn)
        export_lay.addLayout(row)
        root.addWidget(export_box)

        self.status = hint_label("")
        root.addWidget(self.status)
        self.runner = BusyRunner(self, self.status)

    @staticmethod
    def _section(title: str) -> tuple[QGroupBox, QVBoxLayout]:
        box = QGroupBox(title)
        return box, QVBoxLayout(box)

    def _choose_backup_target(self) -> None:
        name = f"OrcaTalk-backup-{datetime.now():%Y%m%d-%H%M}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "バックアップを保存", name, _ZIP_FILTER)
        if path:
            self.save_backup(Path(path))

    def save_backup(self, path: Path) -> None:
        self.runner.run(
            "バックアップを作成中...",
            lambda: self.rest.download("POST", "/api/backup", path),
            lambda _res: self.status.setText(f"保存しました: {path}"),
        )

    def _choose_restore_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "バックアップを選択", "", _ZIP_FILTER)
        if path:
            self.inspect(Path(path))

    def inspect(self, path: Path) -> None:
        def confirm(info: dict[str, Any]) -> None:
            self.status.setText("")
            answer = QMessageBox.warning(
                self,
                "復元の確認",
                f"{describe_backup(info)}\n\n今の会話・キャラ・設定は、この内容にすべて置き換わります。",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Ok:
                self.restore(path)

        self.runner.run(
            "中身を確認中...", lambda: self.rest.upload("/api/backup/inspect", path), confirm
        )

    def restore(self, path: Path) -> None:
        def done(res: dict[str, Any]) -> None:
            self.window_.bootstrap()
            self.status.setText(
                f"復元しました。入れ替える前のデータは data/backups/{res['safety_copy']} に残しています。"
            )

        self.runner.run("復元中...", lambda: self.rest.upload("/api/backup/restore", path), done)

    def _choose_export_target(self, fmt: str) -> None:
        cid = self.target.currentData()
        ext = fmt if cid is not None else "zip"
        name = f"{self.target.currentText() if cid is not None else 'OrcaTalk-talks'}.{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "トークを書き出す", name, f"(*.{ext})")
        if path:
            self.export(Path(path), fmt, cid)

    def export(self, path: Path, fmt: str, character_id: int | None) -> None:
        params: dict[str, Any] = {"format": fmt}
        if character_id is not None:
            params["character_id"] = character_id
        self.runner.run(
            "書き出し中...",
            lambda: self.rest.download("GET", "/api/export", path, params=params),
            lambda _res: self.status.setText(f"保存しました: {path}"),
        )

    def reject(self) -> None:
        if not self.runner.busy:  # closing would hide the result of a running restore
            super().reject()


def open_dialog(window: "OrcaMainWindow") -> None:
    BackupDialog(window).exec()
