from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

SESSION_COOKIE_NAME = "sdm_session"
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 gün
WEB_APP_TTL_SECONDS = 60 * 60 * 12  # Telegram mini uygulaması her açılışta yeniden giriş yapar
MIN_PASSWORD_LENGTH = 10
REMOTE_SCOPE_KEY = "sdm_remote"  # tünel kapısından gelen istekleri işaretler (remote_access.py)
_EXTENSION_SCHEMES = ("chrome-extension", "moz-extension", "extension")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")
# Yerel ağ adları ve Tailscale; internetteki biri bu uzantılarda ad alıp bu bilgisayara yönlendiremez
_PRIVATE_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".internal", ".home.arpa", ".ts.net")
_SIGNED_TOKEN_RE = re.compile(r"\d+\.\w+\.[0-9a-f]{64}")


class TooManyAttempts(Exception):
    def __init__(self, wait_seconds: float) -> None:
        super().__init__(f"Çok sayıda hatalı deneme yapıldı. {max(1, round(wait_seconds / 60))} dakika sonra yeniden deneyin.")
        self.wait_seconds = wait_seconds


class AttemptLimiter:
    """Hatalı şifre denemelerini adres başına ve internetten gelenlerin toplamında sınırlar."""

    WINDOW = 900.0
    PER_CLIENT = 5
    TOTAL_REMOTE = 60

    def __init__(self) -> None:
        self._failures: deque[tuple[float, str, str, bool]] = deque()  # an, adres, denenen şifrenin özeti, uzaktan mı

    def _groups(self, client: str, remote: bool) -> tuple[tuple[list[float], int], ...]:
        mine = [at for at, who, _, _ in self._failures if who == client]
        everyone = [at for at, _, _, far in self._failures if far] if remote else []
        return (mine, self.PER_CLIENT), (everyone, self.TOTAL_REMOTE)

    def check(self, client: str, digest: str, remote: bool) -> bool:
        """Sınır dolduysa hata verir; aynı yanlış şifre yineleniyorsa `False` döndürür ve yeni deneme saymaz."""
        now = time.monotonic()
        while self._failures and now - self._failures[0][0] >= self.WINDOW:
            self._failures.popleft()
        for times, limit in self._groups(client, remote):
            if len(times) >= limit:
                raise TooManyAttempts(self.WINDOW - (now - times[-limit]))
        return not any(who == client and tried == digest for _, who, tried, _ in self._failures)

    def fail(self, client: str, digest: str, remote: bool) -> bool:
        """Denemeyi kaydeder; bu deneme sınırı doldurduysa `True` döndürür."""
        self._failures.append((time.monotonic(), client, digest, remote))
        return any(len(times) == limit for times, limit in self._groups(client, remote))


def is_remote(conn: HTTPConnection) -> bool:
    """İstek internetten mi geliyor? Tünel kapısı kesin işarettir; başlıklar, ana porta elle bağlanmış bir tüneli yakalar."""
    return bool(conn.scope.get(REMOTE_SCOPE_KEY)) or "cf-ray" in conn.headers or "cf-connecting-ip" in conn.headers


def _hostname(address: str) -> str:
    try:
        return (urlsplit(address).hostname or "").rstrip(".")
    except ValueError:
        return ""


def foreign_host(conn: HTTPConnection, public_url: str = "") -> bool:
    """İstek, panelin olmayan bir alan adıyla mı geldi?

    Kötü niyetli bir site kendi adını bu bilgisayarın adresine yönlendirip (DNS rebinding) şifresiz paneli
    kendi sayfasıymış gibi okuyabilir. IP adresi ve yerel ağ adlarıyla bu yapılamaz.
    """
    host = _hostname(f"//{conn.headers.get('host', '')}")
    if "." not in host or host.endswith(_PRIVATE_SUFFIXES) or host == _hostname(public_url):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


def foreign_origin(conn: HTTPConnection, public_url: str = "") -> bool:
    """İstek başka bir sitenin sayfasından mı geldi? Tarayıcı dışındaki istemciler `Origin` göndermez."""
    origin = conn.headers.get("origin")
    if origin is None or origin.startswith(tuple(f"{scheme}://" for scheme in _EXTENSION_SCHEMES)):
        return False
    host = _hostname(origin)
    if host in _LOOPBACK or (host and host == _hostname(public_url)):
        return False
    own = (conn.headers.get("host"), conn.headers.get("x-forwarded-host"))  # ikincisi ters vekil sunucuda
    return not host or origin.partition("://")[2] not in own


def client_address(conn: HTTPConnection) -> str:
    raw = (conn.headers.get("cf-connecting-ip") if is_remote(conn) else None) or (conn.client.host if conn.client else "")
    try:
        address = ipaddress.ip_address(raw.strip())
    except ValueError:
        return "?"
    if address.version == 6:  # tek abone genellikle bütün bir /64 bloğunu kullanır
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _scrypt(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


class PanelAuth:
    """
    Panel girişi: HMAC-SHA256 imzalı oturum belirteçleri.
    Web UI için HttpOnly çerez; tarayıcı eklentisi, Android uygulaması ve API için
    `Authorization: Bearer <token>` veya `X-API-Key: <password_or_token>` destekler.

    Şifre `.env` dosyasından (SDM_WEB_PASSWORD) gelir ya da panelden belirlenir. Panelden belirlenen şifre
    bu bilgisayardaki pencerede sorulmaz; tünelden ve (SDM_HOST ile açıldıysa) ağdan gelenlere sorulur.
    """

    def __init__(
        self, password: str, secret: str = "", data_dir: Path | None = None, *, oidc: bool = False, exposed: bool = False
    ) -> None:
        self._password = password.strip()
        self._oidc = oidc
        self._exposed = exposed
        self._secret = self._resolve_secret(secret.strip(), data_dir)
        self._store_path = data_dir / ".panel_password" if data_dir is not None else None
        self._stored = self._load_stored()
        self._verified: str = ""  # son doğrulanan şifrenin özeti; API anahtarı her istekte yeniden hesaplanmaz
        self.limiter = AttemptLimiter()

    def _load_stored(self) -> dict[str, str]:
        try:
            raw = json.loads(self._store_path.read_text(encoding="utf-8")) if self._store_path else {}
            return {"salt": str(raw["salt"]), "hash": str(raw["hash"])} if raw else {}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def set_password(self, password: str) -> None:
        """Panelden belirlenen şifreyi yalnızca özeti kalacak biçimde saklar; eski oturumlar geçersiz olur."""
        if self._password:
            raise ValueError("Şifre .env dosyasındaki SDM_WEB_PASSWORD ile belirlenmiş; oradan değiştirin.")
        if len(password.strip()) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Şifre en az {MIN_PASSWORD_LENGTH} karakter olmalı.")
        if self._store_path is None:
            raise ValueError("Şifre saklanamıyor: veri klasörü yok.")
        salt = secrets.token_hex(16)
        stored = {"salt": salt, "hash": _scrypt(password.strip(), salt)}
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        self._store_path.write_text(json.dumps(stored), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(self._store_path, 0o600)
        self._stored, self._verified = stored, ""
        self.limiter = AttemptLimiter()  # önceki yanlış denemelerden biri artık doğru şifre olabilir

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
        """Her istekte giriş gerekiyor mu? (Tünelden gelenler için `requires` her zaman doğrudur.)"""
        return bool(self._password) or self._oidc or (self._exposed and bool(self._stored))

    @property
    def has_password(self) -> bool:
        return bool(self._password or self._stored)

    @property
    def password_source(self) -> str:
        return "env" if self._password else "panel" if self._stored else ""

    @property
    def can_go_remote(self) -> bool:
        return self.has_password or self._oidc

    def requires(self, conn: HTTPConnection) -> bool:
        return self.enabled or is_remote(conn)

    def _keyed(self, text: str) -> str:
        return hmac.new(self._secret, text.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify_password(self, candidate: str) -> bool:
        candidate = candidate.strip()
        if not candidate:
            return False
        if self._password:
            return hmac.compare_digest(candidate.encode("utf-8"), self._password.encode("utf-8"))
        if not self._stored:
            return False
        digest = self._keyed(candidate)
        if self._verified and hmac.compare_digest(digest, self._verified):
            return True
        if not hmac.compare_digest(_scrypt(candidate, self._stored["salt"]), self._stored["hash"]):
            return False
        self._verified = digest
        return True

    def attempt(self, candidate: str, conn: HTTPConnection) -> tuple[bool, bool]:
        """Sınırlı şifre denemesi: (doğru mu, bu deneme sınırı doldurdu mu)."""
        client, remote, digest = client_address(conn), is_remote(conn), self._keyed(candidate.strip())
        if not self.limiter.check(client, digest, remote):
            return False, False
        if self.verify_password(candidate):
            return True, False
        return False, self.limiter.fail(client, digest, remote)

    def _password_tag(self) -> str:
        # Şifre değiştiğinde eski token'lar otomatik geçersiz olsun
        return self._keyed(self._password or self._stored.get("hash", ""))[:12]

    def issue_token(self, ttl: int = TOKEN_TTL_SECONDS) -> str:
        exp = int(time.time()) + ttl
        payload = f"{exp}.{self._password_tag()}"
        sig = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_token(self, token: str | None) -> bool:
        if not token or not _SIGNED_TOKEN_RE.fullmatch(token.strip()):
            return False
        exp_s, tag, sig = token.strip().split(".")
        if int(exp_s) < int(time.time()):
            return False
        if not hmac.compare_digest(tag, self._password_tag()):
            return False
        payload = f"{exp_s}.{tag}"
        expected = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)

    def is_authorized(self, conn: HTTPConnection) -> bool:
        if not self.requires(conn):
            return True
        if not self.can_go_remote:
            return False
        bearer = conn.headers.get("authorization") or ""
        given = bearer[7:] if bearer.lower().startswith("bearer ") else conn.headers.get("x-api-key") or ""
        if not given and not is_remote(conn):  # adresteki belirteç günlüklere sızabilir; internetten kabul edilmez
            given = conn.query_params.get("token") or ""
        if not given:
            return self.verify_token(conn.cookies.get(SESSION_COOKIE_NAME))
        if _SIGNED_TOKEN_RE.fullmatch(given.strip()):
            return self.verify_token(given)
        # Eklenti ve Android uygulaması şifreyi doğrudan başlıkta gönderir
        try:
            return self.attempt(given, conn)[0]
        except TooManyAttempts:
            return False
