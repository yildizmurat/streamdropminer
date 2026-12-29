from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from ..bandwidth import BandwidthTracker
from ..desktop import has_webengine
from ..hls import HlsPlayer
from ..models import (
    AppConfig,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    RewardCode,
    SubRewardReminder,
)

LogFn = Callable[[str, str, str], None]  # (level, platform, message)
SaveSessionFn = Callable[[str, dict[str, Any]], None]

_CHALLENGE_STATUSES = (403, 429, 503)
_CF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "cf-challenge",
    "attention required! | cloudflare",
    "blocked by security policy",
)

# Sunucu Retry-After göndermediğinde kullanılan 429 bekleme süreleri (saniye)
RATE_LIMIT_BASE_SECONDS = 30.0
RATE_LIMIT_MAX_SECONDS = 900.0
RETRY_AFTER_MAX_SECONDS = 86_400.0


EventKind = Literal[
    "drop_progress",  # reward_id, minutes
    "drop_claim",  # reward_id, claim_id
    "inventory_changed",
    "stream_up",  # channel_id
    "stream_down",  # channel_id
    "viewers",  # channel_id, viewers
    "channel_updated",  # channel_id, title, game_name, game_id
    "points_earned",  # channel_id, points, balance, reason
    "points_balance",  # channel_id, balance
    "raid",  # raid_id, target_login
    "codes_changed",
    "points_claimable",  # channel_id, claim_id
    "realtime_status",
]


@dataclass(frozen=True)
class ProviderEvent:
    """Platformun yoklama beklemeden motora ilettiği canlı olay."""

    kind: EventKind
    data: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """Genel platform sağlayıcı hatası."""


class AuthRequiredError(ProviderError):
    """Oturum eksik, geçersiz veya süresi dolmuş."""


class ChallengeRequiredError(ProviderError):
    """Platform doğrulama/güvenlik kontrolü (CAPTCHA/Cloudflare) istiyor."""


class RateLimitedError(ProviderError):
    """Platform istek sınırı uyguladı (HTTP 429 veya Retry-After içeren 503)."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = max(1.0, float(retry_after))


# Yalnızca o isteği değil platformun tamamını etkileyen hatalar; yutulmaz, bekleme ve uyarıyı motor yönetir
BLOCKING_ERRORS = (AuthRequiredError, ChallengeRequiredError, RateLimitedError)


# "Henüz hiç olmadı" anı. 0 olmaz: monotonic() bilgisayarın açılışından sayar, yeni açılmış
# cihazda "son iş az önce yapıldı" anlamına gelir.
NEVER = float("-inf")


def backoff_seconds(attempt: int, base: float, maximum: float) -> float:
    """Üstel bekleme: base, 2*base, 4*base ... (en fazla `maximum`)."""
    exponent = min(max(0, attempt - 1), 30)
    return min(maximum, base * (2**exponent))


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """`Retry-After` başlığını (saniye veya HTTP tarihi) saniyeye çevirir; geçersizse None."""
    text = (value or "").strip()
    if not text:
        return None
    if text.isascii() and text.isdigit():
        seconds = float(text)
    else:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - (now or datetime.now(timezone.utc))).total_seconds()
    return min(RETRY_AFTER_MAX_SECONDS, max(0.0, seconds))


def looks_like_challenge(
    status_code: int,
    content_type: str,
    body_preview: str,
    headers: Any = None,
) -> bool:
    if status_code not in _CHALLENGE_STATUSES:
        return False
    # Cloudflare doğrulama sayfalarını bu başlıkla açıkça işaretler
    if headers is not None and str(headers.get("cf-mitigated") or "").strip().lower() == "challenge":
        return True
    lower = body_preview[:1200].lower()
    if any(marker in lower for marker in _CF_MARKERS):
        return True
    if status_code == 403 and "text/html" in content_type.lower() and "cloudflare" in lower:
        return True
    return False


def proxy_problem(url: str) -> str | None:
    """SOCKS desteği ayrı paketlerle gelir; eksikse kullanıcıya ne yapacağını söyler."""
    if not url.strip().lower().startswith("socks"):
        return None
    if find_spec("socksio") and find_spec("python_socks"):
        return None
    return 'SOCKS için ek paket gerekir: pip install "httpx[socks]" "python-socks[asyncio]"'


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
    supports_realtime: bool = False
    max_tracked_channels: int = 0  # canlı bildirimle aynı anda izlenebilecek kanal sayısı
    claim_grace_hours: float | None = None  # kampanya bittikten sonra ödülün alınabildiği süre
    video_headers: dict[str, str] = {}  # yayın parçaları istenirken gönderilen başlıklar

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

    def browser_profile_dir(self) -> Path | None:
        """Kalıcı tarayıcı profili; her hesabın çerezleri ayrı klasörde durur."""
        return None if self.data_dir is None else self.data_dir / "browser_profile" / self.name.replace(":", "-")

    def share_with(self, first: PlatformProvider) -> None:
        """Ek hesap, platformun ilk hesabıyla hesaba bağlı olmayan verileri paylaşabilir."""

    async def start_device_login(self) -> dict[str, Any]:
        """`device_login` yeteneği olan platformlarda kullanıcının tarayıcısında onaylayacağı kodu ister."""
        raise ProviderError(f"{self.display_name} kodla girişi desteklemiyor.")

    async def poll_device_login(self, grant: dict[str, Any]) -> str | None:
        """Kod onaylandıysa oturum belirtecini, henüz onaylanmadıysa None döndürür."""
        raise ProviderError(f"{self.display_name} kodla girişi desteklemiyor.")

    def __init__(
        self,
        *,
        config_getter: Callable[[], AppConfig],
        bandwidth: BandwidthTracker,
        log_fn: LogFn,
        save_session_fn: SaveSessionFn,
        initial_session: dict[str, Any] | None = None,
        account_key: str = "",
    ) -> None:
        if account_key and account_key != self.name:
            # Ek hesap: oturum, kampanya, günlük ve kuyruk kayıtları bu anahtarla ayrılır
            self.name = account_key
            self.display_name = f"{self.display_name} {account_key.partition(':')[2]}"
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
        self.remembered: dict[str, dict[str, Any]] = {}  # yeniden başlatmada unutulmaması gereken kampanyalar; motor saklar
        self.claimed_codes: list[RewardCode] = []  # ödül alınırken gelen kodlar; motor kaydedip boşaltır
        self.data_dir: Path | None = None
        self.browser_available = has_webengine()  # gömülü tarayıcı açılabilir mi? Ekransız çalışmada motor kapatır
        self.points_enabled: Callable[[], bool] = lambda: True  # hesap kanal puanı da topluyor mu?
        self.event_sink: Callable[[ProviderEvent], None] | None = None
        self._player: HlsPlayer | None = None
        self._player_channel: LiveChannel | None = None
        # Platform doğrulama istediğinde dolar; temizlenene kadar yeni istek gönderilmez.
        self.pending_challenge: ChallengeRequiredError | None = None
        self._host_cooldowns: dict[str, tuple[float, int]] = {}  # host -> (bitiş, ardışık 429 sayısı)

    @property
    def config(self) -> AppConfig:
        return self._config_getter()

    def log(self, level: str, message: str) -> None:
        self._log_fn(level, self.name, message)

    def persist_session(self) -> None:
        self._save_session_fn(self.name, self.session_data)

    def clear_challenge(self) -> None:
        self.pending_challenge = None

    def emit(self, kind: EventKind, **data: Any) -> None:
        if self.event_sink is not None:
            self.event_sink(ProviderEvent(kind, data))

    async def start_realtime(self) -> None:
        """Destekleniyorsa canlı bildirim bağlantısını açar."""

    async def stop_realtime(self) -> None:
        """Canlı bildirim bağlantısını kapatır."""

    async def track_channels(self, channel_ids: list[str]) -> None:
        """Yayın açılma/kapanma ve oyun değişimi dinlenecek kanalları belirler."""

    def realtime_status(self) -> dict[str, Any] | None:
        return None

    def is_realtime_active(self) -> bool:
        """İlerleme olayları şu an canlı geliyor mu? Gelmiyorsa motor yoklamaya devam eder."""
        return False

    async def list_campaign_channels(self, campaign: DropCampaign, limit: int) -> list[LiveChannel]:
        """Takip edilecek kanallar; özel listedeki çevrimdışı yayıncılar da dahil edilebilir."""
        return (await self.find_live_channels(campaign))[:limit]

    async def claim_channel_points(self, channel_id: str, claim_id: str) -> bool:
        return False

    async def followed_live(self) -> list[LiveChannel]:
        """Hesabın takip ettiği, şu an yayında olan kanallar."""
        return []

    async def fetch_points_balances(self, logins: list[str]) -> dict[str, int]:
        return {}

    async def join_raid(self, raid_id: str) -> bool:
        return False

    def can_watch_two(self) -> bool:
        """Ana kanalın yanında başka bir oyunun kanalı da açılabilir mi?"""
        return False

    async def start_side_watch(self, channel: LiveChannel, campaign: DropCampaign | None = None) -> bool:
        """Ana kanalın yanında ikinci kanal açar; `campaign` boşsa kanal yalnızca puan içindir."""
        return False

    async def tick_side_watch(self) -> tuple[bool, str | None]:
        return False, None

    async def stop_side_watch(self) -> None:
        """İkinci kanalı kapatır."""

    # --- En düşük kalitede izleme (`lowest_quality` yeteneği) ---

    def lowest_quality(self) -> bool:
        return "lowest_quality" in self.capabilities and self.config.lowest_quality(self.name)

    def _video_note(self) -> str:
        return "En Düşük Kalite" if self.lowest_quality() else "Sıfır Video"

    async def _video_source(self, channel: LiveChannel) -> str | None:
        """Yayının HLS adresi; ilk açılışta ve adresin süresi dolunca istenir."""
        return channel.playback_url

    def play_video(self, channel: LiveChannel) -> bool:
        """Seçildiyse yayını en düşük kalitede oynatır. `False` ise video gelmiyordur ve olağan yoklama yapılmalıdır."""
        if not self.lowest_quality():
            self.stop_video()
            return False
        if self._player is None or self._player_channel is None or self._player_channel.login != channel.login:
            self.stop_video()
            self._player = HlsPlayer(self._fetch_video, self._resolve_video, self._on_video_error)
        self._player_channel = channel
        return self._player.healthy

    def stop_video(self) -> None:
        if self._player is not None:
            self._player.stop()
        self._player = self._player_channel = None

    def video_status(self) -> dict[str, Any] | None:
        """Panel için: oynatıcı açıksa kalite ve varsa hata."""
        player = self._player  # Qt tepsisi başka iş parçacığından sorabilir
        return None if player is None else {"playing": player.healthy, "quality": player.quality, "error": player.error}

    async def _resolve_video(self) -> str | None:
        return await self._video_source(self._player_channel) if self._player_channel is not None else None

    async def _fetch_video(self, url: str) -> httpx.Response:
        return await self.http_request("GET", url, headers=self.video_headers, check_challenge=False)

    def _on_video_error(self, message: str) -> None:
        self.log("WARNING", f"Video alınamıyor, yalnızca izleme sinyaliyle sürüyor: {message}")

    async def fetch_reward_codes(self) -> list[RewardCode]:
        return []

    async def fetch_daily_reward(self) -> dict[str, Any] | None:
        """`daily_reward` yeteneği: id, status (in_progress | claimable | claimed), progress, threshold, resets_at."""
        return None

    async def claim_daily_reward(self, reward_id: str) -> str:
        """Günlük ödülü alır, kazanılan şeyin adını (bilinmiyorsa boş) döndürür."""
        raise ProviderError(f"{self.display_name} günlük ödülü desteklemiyor.")

    def get_site_url(self) -> str | None:
        """Kullanıcının doğrulamayı elle tamamlamak için açacağı ana sayfa."""
        parts = urlsplit(str(self.get_login_spec().get("login_url") or ""))
        return f"{parts.scheme}://{parts.netloc}/" if parts.scheme and parts.netloc else None

    def _raise_if_blocked(self, host: str) -> None:
        """Doğrulama veya hız sınırı sürerken platforma istek gönderilmesini engeller."""
        if self.pending_challenge is not None:
            raise ChallengeRequiredError(str(self.pending_challenge))
        until, _ = self._host_cooldowns.get(host, (0.0, 0))
        remaining = until - time.monotonic()
        if remaining > 0:
            raise RateLimitedError(self._rate_limit_message(host, remaining), remaining)

    def _rate_limit_message(self, host: str, seconds: float) -> str:
        return f"{self.display_name} istek sınırı uyguladı ({host}); {max(1, round(seconds))} sn beklenecek."

    def _track_rate_limit(self, host: str, resp: httpx.Response) -> None:
        now_m = time.monotonic()
        until, strikes = self._host_cooldowns.get(host, (0.0, 0))
        retry_after = parse_retry_after(resp.headers.get("retry-after"))
        limited = resp.status_code == 429 or (resp.status_code == 503 and retry_after is not None)
        if not limited:
            # Bekleme sürerken dönen eski paralel yanıtlar sayacı sıfırlamamalı
            if strikes and now_m >= until:
                self._host_cooldowns.pop(host, None)
            return
        if now_m >= until:
            strikes += 1  # Aynı anda dönen paralel 429'lar tek ihlal sayılır
        # "Retry-After: 0" gönderen sunucularda da artan bekleme uygulanır
        delay = retry_after or backoff_seconds(strikes, RATE_LIMIT_BASE_SECONDS, RATE_LIMIT_MAX_SECONDS)
        until = max(until, now_m + delay)
        self._host_cooldowns[host] = (until, strikes)
        raise RateLimitedError(self._rate_limit_message(host, until - now_m), until - now_m)

    def get_client(self) -> httpx.AsyncClient:
        desired_proxy = self.config.proxy_url.strip()
        if self._client is not None and not self._client.is_closed and self._client_proxy != desired_proxy:
            # Eski istemciyi kapatıp yeni proxy ile oluştur
            old, self._client = self._client, None
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().create_task(old.aclose())
        if self._client is None or self._client.is_closed:
            kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(15.0, connect=10.0),
                "follow_redirects": True,
                # İki izleme adımı arasında bağlantı açık kalsın: her yeni TLS el sıkışması 4-5 KB harcar
                "limits": httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=90.0),
            }
            if desired_proxy:
                kwargs["proxy"] = desired_proxy
            try:
                self._client = httpx.AsyncClient(**kwargs)
            except (ImportError, ValueError) as exc:
                raise ProviderError(f"Proxy kullanılamıyor: {proxy_problem(desired_proxy) or exc}") from exc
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
        host = (urlsplit(url).hostname or "").lower()
        self._raise_if_blocked(host)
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
        # Sıkıştırılmış yanıtın ağdan geçen boyu; açılmış hali birkaç kat büyük olabilir
        recv_body = 0 if method.upper() == "HEAD" else resp.num_bytes_downloaded or len(resp.content)
        self.bandwidth.record_http(
            self.name,
            method=method,
            bytes_sent=sent,
            bytes_received=recv_headers + recv_body,
        )
        if check_challenge and method.upper() != "HEAD" and resp.status_code in _CHALLENGE_STATUSES:
            ctype = resp.headers.get("content-type", "")
            preview = resp.text[:1200] if "text" in ctype or "json" in ctype or not ctype else ""
            if looks_like_challenge(resp.status_code, ctype, preview, resp.headers):
                self.pending_challenge = ChallengeRequiredError(
                    f"{self.display_name} güvenlik/doğrulama kontrolü istedi (HTTP {resp.status_code}). "
                    "Siteyi tarayıcınızda açıp doğrulamayı tamamlayın, gerekirse tekrar giriş yapın."
                )
                raise ChallengeRequiredError(str(self.pending_challenge))
        self._track_rate_limit(host, resp)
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
        await self.stop_realtime()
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
        await self.stop_realtime()
        await self.stop_watch()
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
