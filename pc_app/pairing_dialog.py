"""Native PySide6 QR/1-Tap Pairing, Remote HTTPS Tunnel, and Paired Device Management dialog."""

from __future__ import annotations

import base64
import threading
from typing import Any, Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pc_app.api_client import MomoRestClient
from pc_app.icons import make_icon
from pc_app.theme import DIALOG_COMMON_QSS, TEXT_MAIN, set_button_role


class PairingDialog(QDialog):
    """PC dialog for 1-tap LAN / QR pairing and remote HTTPS access."""

    _tunnel_result_signal = Signal(bool, dict)

    def __init__(
        self,
        rest: MomoRestClient,
        state: dict[str, Any],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.rest = rest
        self.state = state
        self._remaining_sec = 0
        self._current_pair_url = ""
        self._current_remote_url = ""
        self._tunnel_busy = False
        self._known_device_ids: set[int] = set()
        self._initial_devices_loaded = False
        self._tunnel_result_signal.connect(self._on_tunnel_finished)

        self.setWindowTitle("スマホ簡単ペアリング＆外出先安全接続")
        self.resize(660, 650)
        self.setMinimumSize(540, 500)
        self.setStyleSheet(DIALOG_COMMON_QSS)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("pairingBody")
        body.setStyleSheet("#pairingBody { background: #F8FAFC; }")
        root = QVBoxLayout(body)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)

        # Live status banner for 1-tap pairing
        self.status_banner = QLabel(
            "ペアリング待機中 — 同じWi-FiのAndroidアプリで「ワンタップ接続」を押すか、QRコードを読み取ってください。"
        )
        self.status_banner.setWordWrap(True)
        self.status_banner.setStyleSheet(
            "background: #ECFDF5; color: #065F46; border: 1px solid #A7F3D0; "
            "border-radius: 10px; padding: 10px 14px; font-size: 12px; font-weight: 700;"
        )
        root.addWidget(self.status_banner)

        # 1. QR & 6-digit PIN Pairing
        qr_box = QGroupBox("QRコード / 6桁コード（ワンタップ時はスキャン不要）")
        qr_lay = QHBoxLayout(qr_box)
        qr_lay.setSpacing(16)

        self.qr_label = QLabel("QR読込中...")
        self.qr_label.setFixedSize(204, 204)
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 12px; padding: 6px;"
        )
        qr_lay.addWidget(self.qr_label)

        info_col = QVBoxLayout()
        info_col.setSpacing(7)
        desc = QLabel(
            "自宅Wi-Fi内ならこの画面を開いた状態でAndroidの「ワンタップ接続」だけで設定完了します。\n"
            "ペアリング済みスマホは次回起動時も外出先HTTPS URLを自動同期するため、QRの再読込は不要です。"
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 12px; color: #475569; background: transparent;")

        pin_cap = QLabel("手動入力用 6桁コード:")
        pin_cap.setStyleSheet("font-size: 11.5px; color: #64748B; font-weight: 700; background: transparent;")

        self.code_lbl = QLabel("------")
        self.code_lbl.setStyleSheet(
            "font-size: 26px; font-weight: 900; letter-spacing: 5px; color: #059669; background: transparent;"
        )
        self.expiry_lbl = QLabel("有効期限: --:--")
        self.expiry_lbl.setStyleSheet("font-size: 12px; color: #64748B; background: transparent;")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        regen_btn = QPushButton("再発行")
        regen_btn.setIcon(make_icon("refresh", "#FFFFFF", 14))
        regen_btn.setIconSize(QSize(14, 14))
        regen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(regen_btn, "success")
        regen_btn.clicked.connect(self.refresh_qr)

        copy_link_btn = QPushButton("リンクコピー")
        copy_link_btn.setIcon(make_icon("copy", TEXT_MAIN, 14))
        copy_link_btn.setIconSize(QSize(14, 14))
        copy_link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(copy_link_btn, "secondary")
        copy_link_btn.clicked.connect(self._copy_pair_url)
        btn_row.addWidget(regen_btn)
        btn_row.addWidget(copy_link_btn)
        btn_row.addStretch(1)

        info_col.addWidget(desc)
        info_col.addWidget(pin_cap)
        info_col.addWidget(self.code_lbl)
        info_col.addWidget(self.expiry_lbl)
        info_col.addLayout(btn_row)
        info_col.addStretch(1)
        qr_lay.addLayout(info_col, stretch=1)
        root.addWidget(qr_box)

        # 2. Remote HTTPS Tunnel & Auth Guard
        rem_box = QGroupBox("外出先からの安全接続（HTTPS/WSS ＋ 端末トークン認証）")
        rem_form = QFormLayout(rem_box)
        rem_form.setSpacing(9)

        self.lan_lbl = QLabel("-")
        self.lan_lbl.setStyleSheet("font-weight: 700; color: #1E293B; background: transparent;")
        remote_row = QHBoxLayout()
        remote_row.setSpacing(8)
        self.remote_lbl = QLabel("-")
        self.remote_lbl.setWordWrap(True)
        self.remote_lbl.setStyleSheet("color: #059669; font-weight: 700; background: transparent;")
        self.copy_remote_btn = QPushButton("URLコピー")
        self.copy_remote_btn.setIcon(make_icon("copy", TEXT_MAIN, 13))
        self.copy_remote_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(self.copy_remote_btn, "secondary")
        self.copy_remote_btn.clicked.connect(self._copy_remote_url)
        remote_row.addWidget(self.remote_lbl, stretch=1)
        remote_row.addWidget(self.copy_remote_btn)

        tunnel_row = QHBoxLayout()
        self.tunnel_btn = QPushButton("外出先HTTPSトンネルを起動 (Cloudflare)")
        self.tunnel_btn.setIcon(make_icon("globe", "#FFFFFF", 14))
        self.tunnel_btn.setIconSize(QSize(14, 14))
        self.tunnel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(self.tunnel_btn, "success")
        self.tunnel_btn.clicked.connect(self._toggle_tunnel)
        self.tunnel_hint = QLabel("")
        self.tunnel_hint.setWordWrap(True)
        self.tunnel_hint.setStyleSheet("font-size: 11px; color: #64748B; background: transparent;")
        tunnel_row.addWidget(self.tunnel_btn)

        self.auto_tunnel_chk = QCheckBox("PC起動時に外出先HTTPSトンネルを自動起動する")
        self.keep_awake_chk = QCheckBox("外出先トンネル稼働中はPCのスリープを防止する")
        self.custom_url_ed = QLineEdit()
        self.custom_url_ed.setPlaceholderText("任意: 固定HTTPS URL (例: https://momo.example.com)")
        self.tunnel_token_ed = QLineEdit()
        self.tunnel_token_ed.setEchoMode(QLineEdit.EchoMode.Password)
        self.tunnel_token_ed.setPlaceholderText("任意: Cloudflare Zero Trust 固定トンネルToken")
        self.auth_chk = QCheckBox("外出先・プロキシ経由のアクセスに端末トークン認証を必須にする（推奨）")
        save_rem_btn = QPushButton("接続・認証設定を保存して更新")
        save_rem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(save_rem_btn, "primary")
        save_rem_btn.clicked.connect(self._save_remote_settings)

        rem_form.addRow("自宅LAN URL:", self.lan_lbl)
        rem_form.addRow("外出先URL (現在):", remote_row)
        rem_form.addRow(tunnel_row)
        rem_form.addRow(self.tunnel_hint)
        rem_form.addRow(self.auto_tunnel_chk)
        rem_form.addRow(self.keep_awake_chk)
        rem_form.addRow("固定外部URL:", self.custom_url_ed)
        rem_form.addRow("固定トンネルToken:", self.tunnel_token_ed)
        rem_form.addRow(self.auth_chk)
        rem_form.addRow(save_rem_btn)
        root.addWidget(rem_box)

        # 3. Paired Devices List
        dev_box = QGroupBox("ペアリング済み端末（自動更新）")
        dev_lay = QVBoxLayout(dev_box)
        dev_lay.setSpacing(8)
        self.dev_list = QListWidget()
        self.dev_list.setFixedHeight(108)
        revoke_btn = QPushButton("選択した端末のアクセスを失効 (Revoke)")
        revoke_btn.setIcon(make_icon("trash", "#E11D48", 14))
        revoke_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_button_role(revoke_btn, "danger")
        revoke_btn.clicked.connect(self._revoke_selected)
        dev_lay.addWidget(self.dev_list)
        dev_lay.addWidget(revoke_btn, alignment=Qt.AlignmentFlag.AlignRight)
        root.addWidget(dev_box)

        scroll.setWidget(body)
        outer.addWidget(scroll)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick_expiry)
        self._timer.start()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(2000)
        self._poll_timer.timeout.connect(self._refresh_devices)
        self._poll_timer.start()

        self._load_all()

    def _load_all(self) -> None:
        settings = self.state.get("settings") or {}
        self.custom_url_ed.setText(str(settings.get("remote_public_url", "")))
        self.tunnel_token_ed.setText(str(settings.get("cloudflare_tunnel_token", "")))
        self.auto_tunnel_chk.setChecked(bool(settings.get("auto_start_tunnel", True)))
        self.keep_awake_chk.setChecked(bool(settings.get("keep_pc_awake_remote", True)))
        self.auth_chk.setChecked(bool(settings.get("require_auth_remote", True)))
        self._refresh_remote_status()
        self._refresh_devices()
        self.refresh_qr()

    def _refresh_remote_status(self) -> None:
        st = self.rest.get_remote_status().get("remote") or {}
        self.lan_lbl.setText(st.get("lan_url", "-"))
        raw_eff = (st.get("effective_remote_url") or "").strip()
        self._current_remote_url = raw_eff
        eff = raw_eff or "未設定（自宅LANのみ / 下のボタンでHTTPS起動可）"
        self.remote_lbl.setText(eff)
        self.copy_remote_btn.setEnabled(bool(raw_eff))
        if st.get("tunnel_running"):
            awake_tag = " / スリープ防止中" if st.get("keep_awake_active") else ""
            self.tunnel_btn.setText(f"HTTPSトンネルを停止{awake_tag}")
            self.tunnel_btn.setIcon(make_icon("globe", "#E11D48", 14))
            set_button_role(self.tunnel_btn, "danger")
        else:
            self.tunnel_btn.setText("外出先HTTPSトンネルを起動 (Cloudflare)")
            self.tunnel_btn.setIcon(make_icon("globe", "#FFFFFF", 14))
            set_button_role(self.tunnel_btn, "success")
        self.tunnel_btn.setEnabled(not self._tunnel_busy)

        hints = []
        if st.get("tailscale_url"):
            hints.append(f"Tailscale検出済み: {st['tailscale_url']}")
        if not st.get("cloudflared_available"):
            hints.append("※ Cloudflareトンネルを使う場合: tools/cloudflared.exe を配置（またはTailscale利用可）")
        if st.get("last_error"):
            hints.append(f"トンネル状態: {st['last_error']}")
        self.tunnel_hint.setText("\n".join(hints))

    def refresh_qr(self) -> None:
        res = self.rest.create_pairing()
        self._current_pair_url = res.get("pair_url", "")
        raw_code = res.get("code", "------")
        self.code_lbl.setText(f"{raw_code[:3]} {raw_code[3:]}" if len(raw_code) == 6 else raw_code)
        self._remaining_sec = int(res.get("expires_in", 300))

        b64 = res.get("qr_png_base64", "")
        if b64:
            pix = QPixmap()
            if pix.loadFromData(base64.b64decode(b64)):
                self.qr_label.setPixmap(
                    pix.scaled(190, 190, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                )

    def _tick_expiry(self) -> None:
        if self._remaining_sec > 0:
            self._remaining_sec -= 1
            m, s = divmod(self._remaining_sec, 60)
            self.expiry_lbl.setText(f"有効期限: {m:02d}:{s:02d}")
        else:
            self.expiry_lbl.setText("期限切れ（再発行を押してください）")

    def _copy_pair_url(self) -> None:
        if self._current_pair_url:
            QApplication.clipboard().setText(self._current_pair_url)
            QMessageBox.information(self, "コピー", "ペアリングリンクをコピーしました。")

    def _copy_remote_url(self) -> None:
        if self._current_remote_url:
            QApplication.clipboard().setText(self._current_remote_url)
            QMessageBox.information(self, "コピー", f"外出先HTTPS URLをコピーしました:\n{self._current_remote_url}")

    def _toggle_tunnel(self) -> None:
        if self._tunnel_busy:
            return
        st = self.rest.get_remote_status().get("remote") or {}
        stopping = bool(st.get("tunnel_running"))
        self._tunnel_busy = True
        self.tunnel_btn.setEnabled(False)
        self.tunnel_btn.setText("停止中..." if stopping else "HTTPSトンネル接続中...")

        def worker() -> None:
            try:
                res = self.rest.stop_tunnel() if stopping else self.rest.start_tunnel()
            except Exception as exc:
                res = {"ok": False, "message": str(exc)}
            try:
                self._tunnel_result_signal.emit(not stopping, res)
            except RuntimeError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _on_tunnel_finished(self, was_starting: bool, res: dict[str, Any]) -> None:
        self._tunnel_busy = False
        self._refresh_remote_status()
        self.refresh_qr()
        if was_starting:
            if not res.get("ok"):
                QMessageBox.warning(self, "トンネル起動不可", res.get("message", "起動できませんでした"))
            else:
                QMessageBox.information(
                    self,
                    "起動完了",
                    f"外出先HTTPS URLを発行し、QRコードを更新しました:\n{res.get('url')}",
                )

    def _save_remote_settings(self) -> None:
        res = self.rest.update_settings(
            {
                "remote_public_url": self.custom_url_ed.text().strip().rstrip("/"),
                "cloudflare_tunnel_token": self.tunnel_token_ed.text().strip(),
                "auto_start_tunnel": self.auto_tunnel_chk.isChecked(),
                "keep_pc_awake_remote": self.keep_awake_chk.isChecked(),
                "require_auth_remote": self.auth_chk.isChecked(),
            }
        )
        self.state["settings"] = res["settings"]
        self._refresh_remote_status()
        self.refresh_qr()

    def _refresh_devices(self) -> None:
        try:
            devices = self.rest.list_paired_devices().get("devices") or []
        except Exception:
            return
        current_ids = {int(d["id"]) for d in devices}
        if self._initial_devices_loaded and (current_ids - self._known_device_ids):
            newest = next((d for d in devices if int(d["id"]) in (current_ids - self._known_device_ids)), None)
            dev_name = newest["device_name"] if newest else "Android"
            self.status_banner.setText(f"「{dev_name}」とのペアリングが完了しました！")
            self.status_banner.setStyleSheet(
                "background: #DCFCE7; color: #166534; border: 1px solid #86EFAC; "
                "border-radius: 10px; padding: 10px 14px; font-size: 12px; font-weight: 800;"
            )
            self.refresh_qr()

        self._known_device_ids = current_ids
        self._initial_devices_loaded = True

        self.dev_list.clear()
        for d in devices:
            item = QListWidgetItem(f"{d['device_name']}  (最終アクセス: {d['last_seen_at']})")
            item.setData(Qt.ItemDataRole.UserRole, int(d["id"]))
            self.dev_list.addItem(item)

    def _revoke_selected(self) -> None:
        item = self.dev_list.currentItem()
        if not item:
            return
        dev_id = int(item.data(Qt.ItemDataRole.UserRole))
        self.rest.revoke_device(dev_id)
        self._refresh_devices()

    def closeEvent(self, event: Any) -> None:
        self._timer.stop()
        self._poll_timer.stop()
        super().closeEvent(event)
