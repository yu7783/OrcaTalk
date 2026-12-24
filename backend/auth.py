"""Device pairing and SHA-256 Bearer token authentication manager."""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any, Optional

from backend.database import Database


def hash_token(raw_token: str) -> str:
    """Return hex SHA-256 digest of a raw device token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass
class PairingSession:
    code: str
    secret: str
    expires_at: float
    created_at: float
    attempts: int = 0


class PairingManager:
    """Manages short-lived QR/PIN pairing sessions and persistent device tokens."""

    # The PIN has only 10^6 values and /api/pair/claim is reachable through the tunnel.
    MAX_FAILED_CLAIMS = 10

    def __init__(self, db: Database) -> None:
        self.db = db
        self._failed_claims = 0
        self._sessions: dict[str, PairingSession] = {}

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, s in self._sessions.items() if s.expires_at <= now]
        for k in expired:
            self._sessions.pop(k, None)

    def create_session(self, ttl_seconds: int = 300) -> dict[str, Any]:
        self._prune_expired()
        for _ in range(16):
            code = f"{secrets.randbelow(1_000_000):06d}"
            if code not in self._sessions:
                break
        secret = secrets.token_urlsafe(18)
        self._failed_claims = 0
        now = time.monotonic()
        self._sessions[code] = PairingSession(
            code=code,
            secret=secret,
            expires_at=now + ttl_seconds,
            created_at=now,
        )
        return {
            "code": code,
            "secret": secret,
            "expires_in": ttl_seconds,
        }

    def has_active_session(self) -> bool:
        self._prune_expired()
        return bool(self._sessions)

    def claim_latest_session(self, *, device_name: str) -> dict[str, Any]:
        """Consume the most recently issued active session for 1-tap LAN pairing."""
        self._prune_expired()
        if not self._sessions:
            raise ValueError("PC側で「スマホ接続」画面を開いてください。")
        latest_code, _ = max(self._sessions.items(), key=lambda kv: kv[1].created_at)
        self._sessions.pop(latest_code, None)
        raw_token = secrets.token_urlsafe(32)
        token_digest = hash_token(raw_token)
        clean_name = (device_name or "Androidスマホ").strip()[:64] or "Androidスマホ"
        device = self.db.add_paired_device(clean_name, token_digest)
        return {
            "device_id": device["id"],
            "device_name": device["device_name"],
            "device_token": raw_token,
        }

    def claim_session(
        self,
        *,
        code: str,
        device_name: str,
        secret: Optional[str] = None,
    ) -> dict[str, Any]:
        self._prune_expired()
        # After too many wrong guesses only the QR code (which carries the secret) still works.
        if secret is None and self._failed_claims >= self.MAX_FAILED_CLAIMS:
            raise ValueError("試行回数上限を超えました。PCでコードを再発行してください。")

        clean_code = "".join(ch for ch in (code or "") if ch.isdigit())
        session = self._sessions.get(clean_code)
        if session is None:
            self._failed_claims += 1
            raise ValueError("ペアリングコードが無効か期限切れです。")

        if session.attempts >= 5:
            self._sessions.pop(clean_code, None)
            raise ValueError("試行回数上限を超えました。PCでコードを再発行してください。")

        if secret is not None and not secrets.compare_digest(
            session.secret.encode("utf-8"), secret.encode("utf-8")
        ):
            session.attempts += 1
            self._failed_claims += 1
            if session.attempts >= 5:
                self._sessions.pop(clean_code, None)
            raise ValueError("ペアリングシークレットが一致しません。")

        # Single-use: consume session on success
        self._sessions.pop(clean_code, None)
        raw_token = secrets.token_urlsafe(32)
        token_digest = hash_token(raw_token)
        clean_name = (device_name or "Androidスマホ").strip()[:64] or "Androidスマホ"
        device = self.db.add_paired_device(clean_name, token_digest)
        return {
            "device_id": device["id"],
            "device_name": device["device_name"],
            "device_token": raw_token,
        }

    def verify_bearer(self, raw_token: Optional[str]) -> Optional[dict[str, Any]]:
        if not raw_token or len(raw_token) < 16:
            return None
        return self.db.get_device_by_token_hash(hash_token(raw_token))
