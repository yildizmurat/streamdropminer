from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ..bandwidth import BandwidthTracker
from ..models import (
    AppConfig,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    SubRewardReminder,
)

LogFn = Callable[[str, str, str], None]  # (level, platform, message)
SaveSessionFn = Callable[[str, dict[str, Any]], None]

_CF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "cf-challenge",
    "attention required! | cloudflare",
    "blocked by security policy",
)


class ProviderError(Exception):
    """Genel platform sağlayıcı hatası."""


class AuthRequiredError(ProviderError):
    """Oturum eksik, geçersiz veya süresi dolmuş."""


class ChallengeRequiredError(ProviderError):
    """Platform doğrulama/güvenlik kontrolü (CAPTCHA/Cloudflare) istiyor."""


def looks_like_challenge(status_code: int, content_type: str, body_preview: str) -> bool:
    if status_code not in (403, 429, 503):
        return False
    lower = body_preview[:1200].lower()
    if any(marker in lower for marker in _CF_MARKERS):
        return True
    if status_code == 403 and "text/html" in content_type.lower() and "cloudflare" in lower:
        return True
    return False


def slugify_game(name: str) -> str:
    cleaned = re.sub(r"'", "", name.lower())
    cleaned = re.sub(r"\W+", "-", cleaned)
    return re.sub(r"-{2,}", "-", cleaned).strip("-")


def estimate_headers_bytes(headers: Any) -> int:
    if not headers:
        return 0
    total = 0
    for k, v in headers.items():
        total += len(str(k)) + len(str(v)) + 4
    return total


def estimate_request_body_bytes(content: Any = None, data: Any = None, json_body: Any = None) -> int:
    if content is not None:
        return len(content) if isinstance(content, (bytes, bytearray)) else len(str(content).encode("utf-8"))
    if json_body is not None:
        return len(json.dumps(json_body, separators=(",", ":")).encode("utf-8"))
    if isinstance(data, dict):
        return sum(len(str(k)) + len(str(v)) + 2 for k, v in data.items())
    if isinstance(data, (bytes, bytearray)):
        return len(data)
    if data is not None:
        return len(str(data).encode("utf-8"))
    return 0


class PlatformProvider(ABC):
    """Yeni yayın platformları (Trovo, YouTube vb.) eklemek için temel arayüz."""

    name: str = ""
    display_name: str = ""
    accent_color: str = "#38BDF8"
    supports_public_campaigns: bool = False
    capabilities: list[str] = []
    tier: str = "full"  # full | drops_live | watchlist
    tagline: str = ""

    def get_login_spec(self) -> dict[str, Any]:
        """Web panel, tarayıcı eklentisi ve Android uygulaması için dinamik giriş yönergeleri."""
        return {
            "supports_browser": "browser_login" in self.capabilities,
            "fields": [
                {"name": "token", "label": "Token", "placeholder": "Oturum token değeri"},
            ],
            "steps": [],
            "cookie_domains": [],
        }

    def __init__(
        self,
        *,
        config_getter: Callable[[], AppConfig],
        bandwidth: BandwidthTracker,
        log_fn: LogFn,
        save_session_fn: SaveSessionFn,
        initial_session: dict[str, Any] | None = None,
    ) -> None:
        self._config_getter = config_getter
        self.bandwidth = bandwidth
        self._log_fn = log_fn
        self._save_session_fn = save_session_fn
        self.session_data: dict[str, Any] = dict(initial_session or {})
        self.account = PlatformAccount(platform=self.name)
        self._client: httpx.AsyncClient | None = None
        self._client_proxy: str = ""
        self.blocked_media_requests: int = 0
        self.last_sub_rewards: list[SubRewardReminder] = []
        self.data_dir: Path | None = None

    @property
    def config(self) -> AppConfig:
        return self._config_getter()

    def log(self, level: str, message: str) -> None:
        self._log_fn(level, self.name, message)

    def persist_session(self) -> None:
        self._save_session_fn(self.name, self.session_data)

    def get_client(self) -> httpx.AsyncClient:
        desired_proxy = str(getattr(self.config, "proxy_url", "") or "").strip()
        if self._client is not None and not self._client.is_closed and self._client_proxy != desired_proxy:
            # Eski istemciyi kapatıp yeni proxy ile oluştur
            old = self._client
            self._client = None
            try:
                import asyncio

                loop = asyncio.get_running_loop()
                loop.create_task(old.aclose())
            except RuntimeError:
                pass
        if self._client is None or self._client.is_closed:
            kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(15.0, connect=10.0),
                "follow_redirects": True,
                "limits": httpx.Limits(max_connections=20, max_keepalive_connections=10),
            }
            if desired_proxy:
                kwargs["proxy"] = desired_proxy
            self._client = httpx.AsyncClient(**kwargs)
            self._client_proxy = desired_proxy
        return self._client

    async def http_request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        data: Any = None,
        json_body: Any = None,
        content: Any = None,
        timeout: float | None = None,
        check_challenge: bool = True,
    ) -> httpx.Response:
        client = self.get_client()
        sent = len(method) + len(url) + 12 + estimate_headers_bytes(headers) + estimate_request_body_bytes(
            content=content, data=data, json_body=json_body
        )
        kwargs: dict[str, Any] = {}
        if headers is not None:
            kwargs["headers"] = headers
        if params is not None:
            kwargs["params"] = params
        if data is not None:
            kwargs["data"] = data
        if json_body is not None:
            kwargs["json"] = json_body
        if content is not None:
            kwargs["content"] = content
        if timeout is not None:
            kwargs["timeout"] = timeout

        resp = await client.request(method, url, **kwargs)
        recv_headers = estimate_headers_bytes(resp.headers)
        recv_body = 0 if method.upper() == "HEAD" else len(resp.content)
        self.bandwidth.record_http(
            self.name,
            method=method,
            bytes_sent=sent,
            bytes_received=recv_headers + recv_body,
        )
        if check_challenge and method.upper() != "HEAD":
            ctype = resp.headers.get("content-type", "")
            preview = resp.text[:1200] if "text" in ctype or "json" in ctype or not ctype else ""
            if looks_like_challenge(resp.status_code, ctype, preview):
                raise ChallengeRequiredError(
                    f"{self.display_name} güvenlik/doğrulama kontrolü istedi (HTTP {resp.status_code}). "
                    "Lütfen tarayıcı penceresinden tekrar giriş yapın."
                )
        return resp

    @abstractmethod
    def get_watch_mode_label(self) -> str:
        """Aktif izleme modunun kullanıcıya görünen kısa etiketi."""

    @abstractmethod
    def get_watch_interval_seconds(self) -> int:
        """İki watch/heartbeat adımı arasındaki bekleme süresi."""

    @abstractmethod
    def has_saved_credentials(self) -> bool:
        """Kayıtlı token/çerez bilgisi var mı?"""

    @abstractmethod
    async def validate_session(self) -> PlatformAccount:
        """Kayıtlı oturumu doğrular ve güncel hesap bilgisini döner."""

    @abstractmethod
    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        """Token veya tarayıcıdan yakalanan çerezlerle giriş yapar."""

    async def logout(self) -> None:
        await self.stop_watch()
        self.session_data.clear()
        self.persist_session()
        self.account = PlatformAccount(platform=self.name)
        self.log("INFO", "Oturum kapatıldı ve yerel kayıt temizlendi.")

    @abstractmethod
    async def fetch_campaigns(self) -> list[DropCampaign]:
        """Aktif ve/veya yaklaşan kampanyaları ve (girişliyse) ilerlemeyi döner."""

    @abstractmethod
    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        """Kampanya için şu an canlı ve uygun yayıncıları döner."""

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        """Manuel olarak seçilen kanal login'ini canlı kanal bilgisine çevirir."""
        return None

    @abstractmethod
    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        """Belirtilen kanalı düşük kota modunda izlemeyi başlatır."""

    @abstractmethod
    async def tick_watch(self) -> tuple[bool, str | None]:
        """İzleme heartbeat'ini gönderir. (başarılı_mı, hata_veya_bilgi) döner."""

    @abstractmethod
    async def stop_watch(self) -> None:
        """Aktif izlemeyi ve varsa açık WebSocket/alt süreci kapatır."""

    @abstractmethod
    async def refresh_progress(
        self,
        campaigns: list[DropCampaign],
        channel: LiveChannel | None = None,
    ) -> tuple[bool, dict[str, int]]:
        """
        Güncel drop ilerlemesini yeniler.
        Dönüş: (başarılı_mı, {reward_id: current_minutes})
        """

    @abstractmethod
    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        """Hazır bir ödülü talep eder."""

    async def check_and_claim_channel_points(self, channel: LiveChannel) -> int:
        """Varsa izlenen kanaldaki bonus kanal puanını talep eder; alınan adet döner."""
        return 0

    async def close(self) -> None:
        await self.stop_watch()
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
