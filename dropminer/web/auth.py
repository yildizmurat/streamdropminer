from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sys
import time
from pathlib import Path

from fastapi import Request, WebSocket

SESSION_COOKIE_NAME = "sdm_session"
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 gün


class PanelAuth:
    """
    Uzaktan erişim (SDM_WEB_PASSWORD) için hafif HMAC-SHA256 oturum/token doğrulaması.
    Web UI için HttpOnly çerez; tarayıcı eklentisi, Android uygulaması ve API için
    `Authorization: Bearer <token>` veya `X-API-Key: <password_or_token>` destekler.
    """

    def __init__(self, password: str, secret: str = "", data_dir: Path | None = None) -> None:
        self._password = password.strip()
        self._secret = self._resolve_secret(secret.strip(), data_dir)

    @staticmethod
    def _resolve_secret(explicit: str, data_dir: Path | None) -> bytes:
        if explicit:
            return explicit.encode("utf-8")
        if data_dir is not None:
            secret_path = data_dir / ".panel_secret"
            if secret_path.exists():
                try:
                    raw = secret_path.read_text(encoding="utf-8").strip()
                    if len(raw) >= 32:
                        return raw.encode("utf-8")
                except OSError:
                    pass
            generated = secrets.token_hex(32)
            try:
                data_dir.mkdir(parents=True, exist_ok=True)
                secret_path.write_text(generated, encoding="utf-8")
                if sys.platform != "win32":
                    os.chmod(secret_path, 0o600)
            except OSError:
                pass
            return generated.encode("utf-8")
        return secrets.token_bytes(32)

    @property
    def enabled(self) -> bool:
        return bool(self._password)

    def verify_password(self, candidate: str) -> bool:
        if not self.enabled:
            return True
        return hmac.compare_digest(candidate.encode("utf-8"), self._password.encode("utf-8"))

    def _password_tag(self) -> str:
        # Şifre değiştiğinde eski token'lar otomatik geçersiz olsun
        return hashlib.sha256(self._password.encode("utf-8")).hexdigest()[:12]

    def issue_token(self) -> str:
        exp = int(time.time()) + TOKEN_TTL_SECONDS
        payload = f"{exp}.{self._password_tag()}"
        sig = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_token(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token:
            return False
        # Doğrudan şifre (X-API-Key kolaylığı için) veya imzalı token
        if self.verify_password(token):
            return True
        parts = token.strip().split(".")
        if len(parts) != 3:
            return False
        exp_s, tag, sig = parts
        try:
            exp = int(exp_s)
        except ValueError:
            return False
        if exp < int(time.time()):
            return False
        if not hmac.compare_digest(tag, self._password_tag()):
            return False
        payload = f"{exp_s}.{tag}"
        expected = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)

    def _extract_from_headers(self, headers: dict[str, str], cookies: dict[str, str], query_token: str | None = None) -> str | None:
        auth = headers.get("authorization") or headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        api_key = headers.get("x-api-key") or headers.get("X-API-Key")
        if api_key:
            return api_key.strip()
        if SESSION_COOKIE_NAME in cookies:
            return cookies[SESSION_COOKIE_NAME]
        if query_token:
            return query_token.strip()
        return None

    def is_request_authorized(self, request: Request) -> bool:
        if not self.enabled:
            return True
        tok = self._extract_from_headers(dict(request.headers), dict(request.cookies), request.query_params.get("token"))
        return self.verify_token(tok)

    def is_ws_authorized(self, ws: WebSocket) -> bool:
        if not self.enabled:
            return True
        tok = self._extract_from_headers(dict(ws.headers), dict(ws.cookies), ws.query_params.get("token"))
        return self.verify_token(tok)
