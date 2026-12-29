"""Panel için isteğe bağlı OpenID Connect girişi (yetkilendirme kodu + PKCE)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx

FLOW_COOKIE = "sdm_oidc"
FLOW_SECONDS = 600


class OidcError(Exception):
    """Girişin neden tamamlanamadığını kullanıcıya anlatan hata."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _claims(id_token: str) -> dict[str, Any]:
    try:
        body = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError) as exc:
        raise OidcError("Kimlik sağlayıcı geçersiz bir yanıt verdi.") from exc
    if not isinstance(claims, dict):
        raise OidcError("Kimlik sağlayıcı geçersiz bir yanıt verdi.")
    return claims


class OidcLogin:
    def __init__(self, issuer: str, client_id: str, client_secret: str, allowed: list[str], public_url: str = "") -> None:
        self._issuer = issuer.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._allowed = {a.strip().lower() for a in allowed if a.strip()}
        self._public_url = public_url.rstrip("/")
        self._key = secrets.token_bytes(32)
        self._meta: dict[str, Any] | None = None

    def redirect_uri(self, base_url: str) -> str:
        return f"{self._public_url or base_url.rstrip('/')}/api/panel-auth/oidc/callback"

    async def _metadata(self, client: httpx.AsyncClient) -> dict[str, Any]:
        if self._meta is None:
            if not self._issuer.startswith(("https://", "http://localhost", "http://127.0.0.1")):
                raise OidcError("SDM_OIDC_ISSUER https:// ile başlamalı.")
            resp = await client.get(f"{self._issuer}/.well-known/openid-configuration")
            meta = resp.json() if resp.status_code == 200 else {}
            if str(meta.get("issuer") or "").rstrip("/") != self._issuer or not meta.get("token_endpoint"):
                raise OidcError("Kimlik sağlayıcının ayarları okunamadı. SDM_OIDC_ISSUER değerini kontrol edin.")
            self._meta = meta
        return self._meta

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode("ascii"), hashlib.sha256).hexdigest()

    async def begin(self, base_url: str) -> tuple[str, str]:
        """Yönlendirilecek adresi ve akışı tarayıcıya bağlayan imzalı çerez değerini döndürür."""
        flow = {k: secrets.token_urlsafe(32) for k in ("state", "nonce", "verifier")} | {"exp": int(time.time()) + FLOW_SECONDS}
        async with httpx.AsyncClient(timeout=10.0) as client:
            meta = await self._metadata(client)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": self.redirect_uri(base_url),
                "scope": "openid email profile",
                "state": flow["state"],
                "nonce": flow["nonce"],
                "code_challenge": _b64(hashlib.sha256(flow["verifier"].encode("ascii")).digest()),
                "code_challenge_method": "S256",
            }
        )
        payload = _b64(json.dumps(flow).encode("utf-8"))
        separator = "&" if "?" in meta["authorization_endpoint"] else "?"
        return f"{meta['authorization_endpoint']}{separator}{query}", f"{payload}.{self._sign(payload)}"

    def _read_flow(self, cookie: str, state: str) -> dict[str, Any]:
        payload, _, signature = cookie.partition(".")
        if not payload or not hmac.compare_digest(signature, self._sign(payload)):
            raise OidcError("Giriş isteği bulunamadı. Yeniden deneyin.")
        flow = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if flow["exp"] < time.time() or not hmac.compare_digest(flow["state"], state):
            raise OidcError("Giriş isteğinin süresi doldu. Yeniden deneyin.")
        return flow

    async def finish(self, base_url: str, cookie: str, state: str, code: str) -> str:
        """Kodu doğrular ve giren kullanıcının adını döndürür; izinli değilse hata verir."""
        flow = self._read_flow(cookie, state)
        async with httpx.AsyncClient(timeout=10.0) as client:
            meta = await self._metadata(client)
            form = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri(base_url),
                "client_id": self._client_id,
                "code_verifier": flow["verifier"],
            }
            if self._client_secret:
                form["client_secret"] = self._client_secret
            resp = await client.post(meta["token_endpoint"], data=form, headers={"Accept": "application/json"})
        if resp.status_code != 200:
            raise OidcError(f"Kimlik sağlayıcı girişi reddetti (HTTP {resp.status_code}).")
        # Belirteç doğrudan sağlayıcıdan TLS ile alındığı için imza yerine içeriği denetlenir (OIDC Core 3.1.3.7)
        claims = _claims(str(resp.json().get("id_token") or ""))
        audience = claims.get("aud")
        audience = audience if isinstance(audience, list) else [audience]
        valid = (
            str(claims.get("iss") or "").rstrip("/") == self._issuer
            and self._client_id in audience
            and (len(audience) == 1 or claims.get("azp") == self._client_id)
            and isinstance(claims.get("exp"), (int, float))
            and claims["exp"] > time.time() - 60
            and hmac.compare_digest(str(claims.get("nonce") or ""), flow["nonce"])
        )
        if not valid:
            raise OidcError("Kimlik belirteci doğrulanamadı.")
        # Doğrulanmamış e-postayı kullanıcı kendisi yazmış olabilir; o durumda yalnızca `sub` kimliğine bakılır
        email = str(claims.get("email") or "").lower() if claims.get("email_verified") is True else ""
        subject = str(claims.get("sub") or "")
        if not ({email, subject.lower()} - {""}) & self._allowed:
            raise OidcError(f"Bu hesabın panele girme izni yok. İzin vermek için SDM_OIDC_ALLOWED içine ekleyin: {email or subject}")
        return email or subject
