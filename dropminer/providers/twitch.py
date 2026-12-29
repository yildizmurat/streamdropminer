from __future__ import annotations

import asyncio
import base64
import copy
import gzip
import json
import random
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from ..models import (
    CampaignStatus,
    ChannelPreview,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    RewardCode,
    SubRewardReminder,
    TwitchWatchMode,
    iso_now,
)
from .base import (
    NEVER,
    BLOCKING_ERRORS,
    AuthRequiredError,
    ChallengeRequiredError,
    PlatformProvider,
    ProviderError,
    slugify_game,
)
from .twitch_realtime import MAX_SOCKETS, TOPICS_PER_SOCKET, TwitchRealtime


@dataclass(frozen=True)
class TwitchClientProfile:
    key: str
    client_url: str
    client_id: str
    user_agent: str


CLIENT_PROFILES: dict[str, TwitchClientProfile] = {
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": TwitchClientProfile(
        key="ANDROID_APP",
        client_url="https://www.twitch.tv",
        client_id="kd1unb4b3q4t58fwlpcbzcbnm76a8fp",
        user_agent=(
            "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) "
            "tv.twitch.android.app/31.8.0/3108006"
        ),
    ),
    "kimne78kx3ncx6brgo4mv6wki5h1ko": TwitchClientProfile(
        key="WEB",
        client_url="https://www.twitch.tv",
        client_id="kimne78kx3ncx6brgo4mv6wki5h1ko",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        ),
    ),
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": TwitchClientProfile(
        key="MOBILE_WEB",
        client_url="https://m.twitch.tv",
        client_id="r8s4dac0uhzifbpu9sjdiwzctle17ff",
        user_agent=(
            "Mozilla/5.0 (Linux; Android 16; SM-S911B) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
        ),
    ),
    "ue6666qo983tsx6so1t0vnawi233wa": TwitchClientProfile(
        key="SMARTBOX",
        client_url="https://android.tv.twitch.tv",
        client_id="ue6666qo983tsx6so1t0vnawi233wa",
        user_agent=(
            "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        ),
    ),
}

DEFAULT_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"
DEVICE_LOGIN_CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"  # Twitch kodla girişi TV istemcisine açık tutuyor

# Persisted GQL operasyonları (DevilXD/TwitchDropsMiner MIT referansıyla uyumlu)
GQL_OPS: dict[str, dict[str, Any]] = {
    "Inventory": {
        "operationName": "Inventory",
        "sha256": "8337eb8541b314040b0edde0c09c5c7a2783ba1960aa9edfbf3bac16d0fec404",
        "variables": {"fetchRewardCampaigns": False},
    },
    "Campaigns": {
        "operationName": "ViewerDropsDashboard",
        "sha256": "c16bb890cc8ce7647a96ee69cd313d423a378a3dedadf630a1017cde18975feb",
        "variables": {"fetchRewardCampaigns": False},
    },
    "CampaignDetails": {
        "operationName": "DropCampaignDetails",
        "sha256": "039277bf98f3130929262cc7c6efd9c141ca3749cb6dca442fc8ead9a53f77c1",
        "variables": {},
    },
    "ClaimDrop": {
        "operationName": "DropsPage_ClaimDropRewards",
        "sha256": "a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930",
        "variables": {},
    },
    "CurrentDrop": {
        "operationName": "DropCurrentSessionContext",
        "sha256": "4d06b702d25d652afb9ef835d2a550031f1cf762b193523a92166f40ea3d142b",
        "variables": {"channelLogin": ""},
    },
    "GetStreamInfo": {
        "operationName": "VideoPlayerStreamInfoOverlayChannel",
        "sha256": "198492e0857f6aedead9665c81c5a06d67b25b58034649687124083ff288597d",
        "variables": {},
    },
    "AvailableDrops": {
        "operationName": "DropsHighlightService_AvailableDrops",
        "sha256": "782dad0f032942260171d2d80a654f88bdd0c5a9dddc392e9bc92218a0f42d20",
        "variables": {},
    },
    "PlaybackAccessToken": {
        "operationName": "PlaybackAccessToken",
        "sha256": "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9",
        "variables": {
            "isLive": True,
            "isVod": False,
            "platform": "web",
            "playerType": "site",
            "vodID": "",
        },
    },
    "GameDirectory": {
        "operationName": "DirectoryPage_Game",
        "sha256": "86bcceb4e8b1a51256ff8eed8bd8aae4acacf80d737efe904f84f3aeadf8cafd",
        "variables": {
            "limit": 24,
            "imageWidth": 50,
            "includeCostreaming": False,
            "options": {
                "broadcasterLanguages": [],
                "freeformTags": None,
                "includeRestricted": ["SUB_ONLY_LIVE"],
                "recommendationsContext": {"platform": "web"},
                "sort": "RELEVANCE",
                "systemFilters": [],
                "tags": [],
                "requestID": "JIRA-VXP-2397",
            },
            "sortTypeIsRecency": False,
        },
    },
    "SlugRedirect": {
        "operationName": "DirectoryGameRedirect",
        "sha256": "1f0300090caceec51f33c5e20647aceff9017f740f223c3c532ba6fa59f6b6cc",
        "variables": {},
    },
    "ChannelPointsContext": {
        "operationName": "ChannelPointsContext",
        "sha256": "374314de591e69925fce3ddc2bcf085796f56ebb8cad67a0daa3165c03adc345",
        "variables": {},
    },
    "ChannelFollows": {
        "operationName": "ChannelFollows",
        "sha256": "eecf815273d3d949e5cf0085cc5084cd8a1b5b7b6f7990cf43cb0beadf546907",
        "variables": {},
    },
    "ClaimCommunityPoints": {
        "operationName": "ClaimCommunityPoints",
        "sha256": "46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0",
        "variables": {},
    },
}

# Ödül/rozet kazanıldığını bildiren site bildirimleri; envanterin yenilenmesi gerektiğini gösterir
_INVENTORY_NOTIFICATIONS = {
    "user_drop_reward_reminder_notification",
    "quests_viewer_reward_campaign_earned_emote",
}
_USER_TOPICS = ("user-drop-events", "onsite-notifications", "community-points-user-v1")
_CHANNEL_TOPICS = ("video-playback-by-id", "broadcast-settings-update")
_SPECIAL_GAME_IDS = {"509663", "509672"}  # "Special Events" kategorileri her oyunda geçerlidir

# Kodla alınan oturuma Twitch genel kampanya listesini (dropCampaigns) boş gönderir. Bu durumda kampanyalar
# drop'lu yayınlardan bulunur: önce yayın listesi taranır, sonra bulunanların ayrıntısı kanal üzerinden okunur.
_SCAN_SECONDS = 1800.0
_SCAN_RETRY_SECONDS = 300.0
_SCAN_MAX_PAGES = 40
_SCAN_DETAILS_SECONDS = 120.0
_SCAN_NODE = "id broadcaster{id channel{viewerDropCampaigns{id game{id name}}}}"
_SCAN_QUERY = (
    "query($after:Cursor,$sort:StreamSort){streams(first:30,after:$after,"
    "options:{systemFilters:[DROPS_ENABLED],sort:$sort}){edges{cursor node{" + _SCAN_NODE + "}} pageInfo{hasNextPage}}}"
)
_SCAN_CAMPAIGN_FIELDS = (
    "id name status startAt endAt accountLinkURL game{id name displayName slug boxArtURL} self{isAccountConnected} "
    "allow{isEnabled channels{id name displayName}} timeBasedDrops{id name startAt endAt requiredMinutesWatched "
    "preconditionDrops{id} benefitEdges{benefit{id name imageAssetURL distributionType}} "
    "self{currentMinutesWatched isClaimed dropInstanceID}}"
)

_FOLLOWS_SECONDS = 3600.0
_FOLLOWS_LIMIT = 200  # puan için bakılan en son takip edilen kanallar
_ACL_LIMIT = 300  # kanal kimlikleri bilinmediğinde tek tek sorulan en çok yayıncı
_ACL_LIVE_SECONDS = 45.0
_LIVE_QUERY = (
    "query($ids:[ID!]){users(ids:$ids){id login displayName broadcastSettings{title} "
    "stream{id viewersCount game{id name displayName}}}}"
)
_MINING_CLIENTS = ("ANDROID_APP", "SMARTBOX")  # Twitch kampanyaları yalnızca bu istemcilerin oturumlarına veriyor
_LOGIN_RE = re.compile(r"[a-z0-9_]{2,30}")
_REWARD_CODE_RE = re.compile(r"\bredeem\b\s*:?\s*([A-Za-z0-9][A-Za-z0-9-]{2,}[A-Za-z0-9])")
_REWARD_TITLE_RE = re.compile(r"\breward for\s*:?\s*(.+?)!")
_BOX_ART_DIM_RE = re.compile(r"-\{width\}x\{height\}|-\d+x\d+(?=\.[a-zA-Z]+$)")


def _deep_merge(primary: Any, secondary: Any) -> Any:
    if isinstance(primary, dict) and isinstance(secondary, dict):
        merged = dict(secondary)
        for key, value in primary.items():
            if key in merged and isinstance(value, dict) and isinstance(merged[key], dict):
                merged[key] = _deep_merge(value, merged[key])
            elif value is not None:
                merged[key] = value
        return merged
    return primary if primary is not None else secondary


def _build_gql(op_key: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = GQL_OPS[op_key]
    merged_vars = copy.deepcopy(spec.get("variables", {}))
    if variables:
        merged_vars = _deep_merge(variables, merged_vars)
    return {
        "operationName": spec["operationName"],
        "variables": merged_vars,
        "extensions": {
            "persistedQuery": {
                "version": 1,
                "sha256Hash": spec["sha256"],
            }
        },
    }


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _clean_box_art(url: str | None) -> str | None:
    if not url:
        return None
    return _BOX_ART_DIM_RE.sub("-285x380", url)


def extract_twitch_token(raw: str) -> str:
    """Çıplak token, `OAuth xyz` veya girişten sonraki adresin tamamından token'ı ayıklar."""
    text = raw.strip()
    if "access_token=" in text:
        fragment = urlsplit(text).fragment if "://" in text else text.lstrip("#?")
        return (parse_qs(fragment or urlsplit(text).query).get("access_token") or [""])[0].strip()
    if text.lower().startswith("oauth "):
        return text[6:].strip()
    return text


def _chunked(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


@dataclass
class _StreamView:
    """Açık bir yayının izleme durumu."""

    channel: LiveChannel
    playlist_url: str | None
    fetched_at: float
    last_spade_at: float = NEVER
    seen_chunks: set[str] = field(default_factory=set)


class _DropScan:
    """Drop'lu yayın taramasının sonucu. Hesaba bağlı değildir, bu yüzden Twitch hesapları aynı taramayı paylaşır."""

    def __init__(self) -> None:
        self.found_on: dict[str, str] = {}  # kampanya kimliği -> kampanyanın görüldüğü kanal
        self.live: dict[str, tuple[float, list[LiveChannel]]] = {}  # kampanya kimliği -> listesindeki canlı kanallar
        self.due = 0.0
        self.runs = 0
        self.lock = asyncio.Lock()


class TwitchProvider(PlatformProvider):
    """
    Twitch Drop sağlayıcısı.
    Video indirmeden HLS alt oynatma listesine ve parçalarına HTTP HEAD istekleri
    göndererek (isteğe bağlı olarak GQL minute-watched ile birlikte) drop ilerletir.
    """

    name = "twitch"
    display_name = "Twitch"
    accent_color = "#9146FF"
    supports_public_campaigns = False
    capabilities = ["hls_head", "gql_spade", "auto_claim", "device_login", "browser_login", "token_login", "realtime",
                    "channel_points", "watch_streak", "second_channel", "reward_codes", "lowest_quality"]
    tier = "full"
    tagline = "Tam kampanya keşfi, canlı ilerleme ve kanal takibi, otomatik ödül alma."
    supports_realtime = True
    max_tracked_channels = (MAX_SOCKETS * TOPICS_PER_SOCKET - len(_USER_TOPICS) - 2) // len(_CHANNEL_TOPICS)
    claim_grace_hours = 24.0

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "token", "label": "Twitch OAuth / auth-token", "placeholder": "auth-token, OAuth belirteci veya #access_token=… içeren adres"},
            ],
            "steps": [
                "Önerilen yol: Kodla giriş yap düğmesine basın ve kodu kendi tarayıcınızda twitch.tv/activate sayfasında onaylayın. Ekransız cihazlarda da çalışır.",
                "Eklentiden, çerezlerden veya twitch.tv'deki auth-token değerinden gelen web oturumuna Twitch kampanya listesini vermez.",
            ],
            "cookie_domains": ["twitch.tv"],
            "login_url": "https://www.twitch.tv/login?client_id=kd1unb4b3q4t58fwlpcbzcbnm76a8fp&redirect_params=client_id%3Dkd1unb4b3q4t58fwlpcbzcbnm76a8fp%26redirect_uri%3Dhttps%253A%252F%252Fwww.twitch.tv%252F%26response_type%3Dtoken",
        }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._gql_sem = asyncio.Semaphore(5)
        self._session_id = secrets.token_hex(8)
        self._current_channel: LiveChannel | None = None
        self._current_campaign: DropCampaign | None = None
        self._view: _StreamView | None = None
        self._side_view: _StreamView | None = None
        self._follow_cache: tuple[float, list[str]] = (0.0, [])
        self._realtime: TwitchRealtime | None = None
        self._tracked_ids: list[str] = []
        self._scan = _DropScan()
        self._reset_discovery()

    def _reset_discovery(self) -> None:
        """Kampanya ayrıntıları (ilerleme, oyun hesabı bağlantısı) hesaba özeldir; yeni girişte yeniden okunur."""
        self._found_raw: dict[str, dict[str, Any]] = {}
        self.remembered = {}
        self._read_run = 0
        self._scan_details_due = 0.0

    def share_with(self, first: PlatformProvider) -> None:
        if isinstance(first, TwitchProvider):
            self._scan = first._scan

    def _profile(self) -> TwitchClientProfile:
        cid = self.session_data.get("client_id") or DEFAULT_ANDROID_CLIENT_ID
        if cid in CLIENT_PROFILES:
            return CLIENT_PROFILES[cid]
        return TwitchClientProfile(
            key="CUSTOM",
            client_url="https://www.twitch.tv",
            client_id=cid,
            user_agent=CLIENT_PROFILES[DEFAULT_ANDROID_CLIENT_ID].user_agent,
        )

    def _access_token(self) -> str:
        return str(self.session_data.get("access_token") or "").strip()

    def _device_id(self) -> str:
        did = self.session_data.get("device_id")
        if not did:
            did = secrets.token_hex(16)
            self.session_data["device_id"] = did
        return str(did)

    def _gql_headers(self) -> dict[str, str]:
        token = self._access_token()
        if not token:
            raise AuthRequiredError("Twitch oturumu açık değil.")
        prof = self._profile()
        return {
            "Accept": "application/json",
            "Accept-Language": "en-US",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Client-Id": prof.client_id,
            "Client-Session-Id": self._session_id,
            "X-Device-Id": self._device_id(),
            "Origin": prof.client_url,
            "Referer": prof.client_url,
            "User-Agent": prof.user_agent,
            "Authorization": f"OAuth {token}",
        }

    def get_watch_mode_label(self) -> str:
        if self.config.twitch_watch_mode == TwitchWatchMode.HLS_HEAD_AND_SPADE:
            return f"HLS + Spade ({self._video_note()})"
        return f"HLS{'' if self.lowest_quality() else ' HEAD'} ({self._video_note()})"

    def get_watch_interval_seconds(self) -> int:
        return self.config.twitch_watch_interval_seconds

    def has_saved_credentials(self) -> bool:
        return bool(self._access_token())

    async def validate_session(self) -> PlatformAccount:
        token = self._access_token()
        if not token:
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account

        resp = await self.http_request(
            "GET",
            "https://id.twitch.tv/oauth2/validate",
            headers={"Authorization": f"OAuth {token}", "Accept": "application/json"},
            check_challenge=False,
        )
        if resp.status_code == 401:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Twitch token geçersiz veya süresi dolmuş.",
            )
            return self.account
        if resp.status_code != 200:
            raise ProviderError(f"Twitch doğrulama hatası (HTTP {resp.status_code}).")

        data = resp.json()
        client_id = str(data.get("client_id") or "")
        user_id = str(data.get("user_id") or "")
        login = str(data.get("login") or "")
        if not user_id:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Twitch kullanıcı kimliği alınamadı.",
            )
            return self.account

        self.session_data["client_id"] = client_id
        self.session_data["user_id"] = user_id
        self.session_data["login"] = login
        self._device_id()
        self.persist_session()

        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=user_id,
            username=login,
            display_name=login,
            client_id=client_id,
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        token = extract_twitch_token(str(payload.get("token") or payload.get("access_token") or ""))
        if not token:
            raise AuthRequiredError("Geçerli bir Twitch OAuth / auth-token girmelisiniz.")
        backup = dict(self.session_data)
        self.session_data = {"access_token": token}
        if payload.get("device_id"):
            self.session_data["device_id"] = str(payload["device_id"])
        try:
            account = await self.validate_session()
            if account.authenticated and self._profile().key not in _MINING_CLIENTS:
                await self._gql_request(_build_gql("Inventory"))  # Twitch bu oturuma drop vermiyorsa şimdi söylensin
        except Exception:
            self.session_data = backup
            raise
        if not account.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(account.error or "Twitch token doğrulanamadı.")
        self._reset_discovery()
        self.log("INFO", f"Giriş başarılı: {account.username} (istemci: {self._profile().key}).")
        return account

    async def _device_request(self, endpoint: str, data: dict[str, str], device_id: str) -> tuple[int, dict[str, Any]]:
        prof = CLIENT_PROFILES[DEVICE_LOGIN_CLIENT_ID]
        resp = await self.http_request(
            "POST",
            f"https://id.twitch.tv/oauth2/{endpoint}",
            headers={
                "Accept": "application/json",
                "Client-Id": prof.client_id,
                "Origin": prof.client_url,
                "Referer": prof.client_url,
                "User-Agent": prof.user_agent,
                "X-Device-Id": device_id,
            },
            data={"client_id": prof.client_id, "scopes": "", **data},
            check_challenge=False,
        )
        try:
            body = resp.json()
        except ValueError:
            body = {}
        return resp.status_code, body if isinstance(body, dict) else {}

    async def start_device_login(self) -> dict[str, Any]:
        device_id = secrets.token_hex(16)
        status, body = await self._device_request("device", {}, device_id)
        url = str(body.get("verification_uri") or "")
        if status != 200 or not body.get("device_code") or not body.get("user_code") or not url.startswith("https://www.twitch.tv/"):
            raise ProviderError(f"Twitch giriş kodu vermedi (HTTP {status}). Biraz sonra yeniden deneyin.")
        return {
            "device_code": str(body["device_code"]),
            "device_id": device_id,
            "code": str(body["user_code"]),
            "url": url,
            "expires_in": int(body.get("expires_in") or 1800),
            "interval": int(body.get("interval") or 5),
        }

    async def poll_device_login(self, grant: dict[str, Any]) -> str | None:
        status, body = await self._device_request(
            "token",
            {"device_code": grant["device_code"], "grant_type": "urn:ietf:params:oauth:grant-type:device_code"},
            grant["device_id"],
        )
        if status == 200 and body.get("access_token"):
            return str(body["access_token"])
        reason = str(body.get("message") or body.get("error") or "").lower()
        if "pending" in reason or "slow" in reason:
            return None
        if any(word in reason for word in ("invalid device code", "expired", "denied")):
            raise AuthRequiredError("Twitch giriş kodu artık geçerli değil. Yeni bir kod alın.")
        raise ProviderError(f"Twitch kod onayı sorgulanamadı (HTTP {status}).")

    async def _gql_request(self, ops: dict[str, Any] | list[dict[str, Any]]) -> Any:
        headers = self._gql_headers()
        last_err: str = "Bilinmeyen GQL hatası"
        for attempt in range(3):
            async with self._gql_sem:
                resp = await self.http_request(
                    "POST",
                    "https://gql.twitch.tv/gql",
                    headers=headers,
                    json_body=ops,
                    timeout=20.0,
                )
            if resp.status_code == 401:
                self.account.authenticated = False
                raise AuthRequiredError("Twitch oturumu geçersiz (HTTP 401). Tekrar giriş yapın.")
            if resp.status_code >= 500 and attempt < 2:
                await asyncio.sleep(2 ** attempt)
                continue
            if resp.status_code != 200:
                raise ProviderError(f"Twitch GQL HTTP {resp.status_code}")

            body = resp.json()
            items = body if isinstance(body, list) else [body]
            retry = False
            for item in items:
                for err in item.get("errors") or []:
                    msg = str(err.get("message") or "")
                    last_err = msg
                    if msg in ("service error", "PersistedQueryNotFound") and attempt < 1:
                        retry = True
                        break
                    if msg in ("failed integrity check", "unauthenticated"):
                        if msg == "unauthenticated":
                            self.account.authenticated = False
                            raise AuthRequiredError("Twitch GQL yetkilendirme reddedildi.")
                        if self._profile().key not in _MINING_CLIENTS:
                            # Yeniden denemek sonucu değiştirmez; doğru türde yeni bir giriş gerekir
                            raise AuthRequiredError(
                                "Twitch bu oturumla kampanyaları vermiyor, çünkü oturum normal tarayıcıdan alınmış. "
                                "Kodla yeniden giriş yapın."
                            )
                        raise ProviderError(
                            "Twitch isteği reddetti (integrity). Sürerse kodla yeniden giriş yapın."
                        )
                if retry:
                    break
            if retry:
                await asyncio.sleep(2.5)
                continue
            for item in items:
                for err in item.get("errors") or []:
                    msg = str(err.get("message") or "")
                    if msg and msg not in ("service error", "server error"):
                        op_name = (item.get("extensions") or {}).get("operationName") or "?"
                        self.log("WARNING", f"Twitch GQL uyarısı ({op_name}): {msg}")
            return body
        raise ProviderError(f"Twitch GQL isteği başarısız: {last_err}")

    def _parse_campaign(
        self,
        raw: dict[str, Any],
        claimed_benefits: dict[str, datetime | None],
        now: datetime,
    ) -> DropCampaign | None:
        game = raw.get("game")
        if not isinstance(game, dict) or not game.get("id"):
            return None

        starts_at_str = raw.get("startAt")
        ends_at_str = raw.get("endAt")
        starts_at = _parse_iso(starts_at_str)
        ends_at = _parse_iso(ends_at_str)
        raw_status = str(raw.get("status") or "").upper()
        if raw_status == "EXPIRED" or (ends_at is not None and ends_at <= now):
            status = CampaignStatus.EXPIRED
        elif starts_at is not None and starts_at > now:
            status = CampaignStatus.UPCOMING
        else:
            status = CampaignStatus.ACTIVE

        self_edge = raw.get("self") or {}
        is_linked = bool(self_edge.get("isAccountConnected", False))
        link_url = raw.get("accountLinkURL") or None

        allow = raw.get("allow") or {}
        acl_channels = allow.get("channels") if allow.get("isEnabled", True) else None
        allowed_logins: list[str] = []
        allowed_ids: list[str] = []
        allowed_channels: list[ChannelPreview] = []
        if isinstance(acl_channels, list) and acl_channels:
            for ch in acl_channels:
                if not isinstance(ch, dict):
                    continue
                ch_login = ch.get("name") or ch.get("login")
                ch_id = ch.get("id")
                if ch_login:
                    login_l = str(ch_login).lower()
                    allowed_logins.append(login_l)
                    allowed_channels.append(
                        ChannelPreview(
                            id=str(ch_id) if ch_id is not None else "",
                            login=login_l,
                            display_name=str(ch.get("displayName") or ch_login),
                            avatar_url=ch.get("profileImageURL") or None,
                            url=f"https://www.twitch.tv/{login_l}",
                        )
                    )
                if ch_id is not None:
                    allowed_ids.append(str(ch_id))

        rewards: list[DropReward] = []
        for drop_raw in raw.get("timeBasedDrops") or []:
            if not isinstance(drop_raw, dict):
                continue
            benefits = drop_raw.get("benefitEdges") or []
            benefit_names: list[str] = []
            first_img: str | None = None
            has_badge_emote = False
            benefit_ids: list[str] = []
            for edge in benefits:
                b = (edge or {}).get("benefit") or {}
                if not b:
                    continue
                b_id = b.get("id")
                if b_id:
                    benefit_ids.append(str(b_id))
                if b.get("name"):
                    benefit_names.append(str(b["name"]))
                if not first_img and b.get("imageAssetURL"):
                    first_img = str(b["imageAssetURL"])
                dist = str(b.get("distributionType") or "").upper()
                if dist in ("BADGE", "EMOTE", "DIRECT_ENTITLEMENT"):
                    if dist in ("BADGE", "EMOTE"):
                        has_badge_emote = True

            drop_self = drop_raw.get("self") or {}
            claim_id = drop_self.get("dropInstanceID") or None
            is_claimed = bool(drop_self.get("isClaimed", False))
            d_start = _parse_iso(drop_raw.get("startAt"))
            d_end = _parse_iso(drop_raw.get("endAt"))
            if not is_claimed and benefit_ids and d_start and d_end:
                if all(
                    (dt := claimed_benefits.get(bid)) is not None and d_start <= dt < d_end
                    for bid in benefit_ids
                ):
                    is_claimed = True

            req_min = int(drop_raw.get("requiredMinutesWatched") or 0)
            cur_min = req_min if is_claimed else int(drop_self.get("currentMinutesWatched") or 0)
            if not claim_id and not is_claimed and req_min > 0 and cur_min >= req_min and self.account.user_id:
                claim_id = f"{self.account.user_id}#{raw['id']}#{drop_raw['id']}"

            pre_ids = [str(p["id"]) for p in (drop_raw.get("preconditionDrops") or []) if isinstance(p, dict) and p.get("id")]
            label = ", ".join(benefit_names) if benefit_names else str(drop_raw.get("name") or "Ödül")
            rewards.append(
                DropReward(
                    id=str(drop_raw["id"]),
                    campaign_id=str(raw["id"]),
                    platform=self.name,
                    name=label,
                    image_url=first_img,
                    required_minutes=req_min,
                    current_minutes=min(cur_min, req_min) if req_min > 0 else cur_min,
                    is_claimed=is_claimed,
                    claim_id=str(claim_id) if claim_id else None,
                    is_badge_or_emote=has_badge_emote,
                    precondition_ids=pre_ids,
                    starts_at=drop_raw.get("startAt"),
                    ends_at=drop_raw.get("endAt"),
                )
            )

        if not rewards and status != CampaignStatus.UPCOMING:
            return None

        # Rozet/emote kampanyaları oyun hesabı bağlantısı gerektirmez
        if rewards and all(r.is_badge_or_emote for r in rewards):
            is_linked = True

        game_name = str(game.get("displayName") or game.get("name") or "Bilinmeyen Oyun")
        game_slug = str(game.get("slug") or slugify_game(game_name))
        return DropCampaign(
            id=str(raw["id"]),
            platform=self.name,
            name=str(raw.get("name") or game_name),
            game_name=game_name,
            game_id=str(game["id"]),
            game_slug=game_slug,
            image_url=_clean_box_art(game.get("boxArtURL")),
            status=status,
            starts_at=starts_at_str,
            ends_at=ends_at_str,
            is_account_linked=is_linked,
            account_link_url=link_url,
            is_general=len(allowed_logins) == 0,
            any_game=str(game["id"]) in _SPECIAL_GAME_IDS,
            allowed_channel_logins=allowed_logins,
            allowed_channel_ids=allowed_ids,
            allowed_channels=allowed_channels,
            rewards=rewards,
        )

    def _parse_reward_campaign(self, raw: dict[str, Any], now: datetime) -> SubRewardReminder | None:
        if not isinstance(raw, dict) or not raw.get("id"):
            return None
        starts_str = raw.get("startsAt") or raw.get("startAt")
        ends_str = raw.get("endsAt") or raw.get("endAt")
        starts_at = _parse_iso(starts_str)
        ends_at = _parse_iso(ends_str)
        raw_status = str(raw.get("status") or "").upper()
        if raw_status == "EXPIRED" or (ends_at is not None and ends_at <= now):
            return None
        status = CampaignStatus.UPCOMING if (starts_at is not None and starts_at > now) else CampaignStatus.ACTIVE

        game = raw.get("game") if isinstance(raw.get("game"), dict) else {}
        brand = str(raw.get("brand") or "").strip()
        game_name = str(game.get("displayName") or game.get("name") or brand or "").strip()
        name = str(raw.get("name") or game_name or "Twitch Ödül Kampanyası").strip()
        summary = str(raw.get("summary") or raw.get("instructions") or "").strip()

        img_node = raw.get("image")
        image_url: str | None = None
        if isinstance(img_node, dict):
            image_url = img_node.get("image1xURL") or img_node.get("image2xURL") or img_node.get("url")
        elif isinstance(img_node, str):
            image_url = img_node
        if not image_url:
            image_url = raw.get("imageURL") or _clean_box_art(game.get("boxArtURL"))

        unlock = raw.get("unlockRequirements") if isinstance(raw.get("unlockRequirements"), dict) else {}
        req_subs = int(
            unlock.get("subsGoal")
            or raw.get("subsGoal")
            or raw.get("requiredCount")
            or raw.get("threshold")
            or 0
        )

        reward_names: list[str] = []
        for rw in raw.get("rewards") or []:
            if isinstance(rw, dict) and rw.get("name"):
                reward_names.append(str(rw["name"]))
                if not image_url and isinstance(rw.get("image"), dict):
                    image_url = rw["image"].get("image1xURL") or rw["image"].get("url")
                if not req_subs and rw.get("subsGoal"):
                    req_subs = int(rw.get("subsGoal") or 0)
        for edge in raw.get("benefitEdges") or []:
            b = (edge or {}).get("benefit") or {}
            if b.get("name"):
                reward_names.append(str(b["name"]))

        lower_blob = f"{name} {summary}".lower()
        if "gift" in lower_blob or "hediye" in lower_blob:
            rule_type = "gift_sub"
            rule_label = f"{req_subs} Hediye Abonelik" if req_subs > 0 else "Hediye Abonelik / Abonelik"
        elif "sub" in lower_blob or "abone" in lower_blob or req_subs > 0:
            rule_type = "support_streamer"
            rule_label = f"{req_subs} Abonelik (Support a Streamer)" if req_subs > 0 else "Abonelik / Support a Streamer"
        else:
            rule_type = "support_streamer"
            rule_label = "Ödül Kampanyası (Abonelik / Etkinlik)"

        return SubRewardReminder(
            id=f"twitch:{raw['id']}",
            platform=self.name,
            name=name,
            game_name=game_name or brand or "Twitch",
            brand=brand,
            summary=summary[:400],
            image_url=str(image_url) if image_url else None,
            rule_type=rule_type,
            rule_label=rule_label,
            required_subs=req_subs,
            reward_names=list(dict.fromkeys(reward_names)),
            status=status,
            starts_at=str(starts_str) if starts_str else None,
            ends_at=str(ends_str) if ends_str else None,
            external_url=raw.get("externalURL") or "https://www.twitch.tv/drops/campaigns",
            about_url=raw.get("aboutURL") or None,
            is_sitewide=bool(raw.get("isSitewide", False)),
        )

    def _note_streams(self, edges: list[Any], seen: set[str]) -> int:
        """Yayınlardaki kampanyaları kaydeder; daha önce görülmemiş yayın sayısını döndürür."""
        fresh = 0
        for edge in edges:
            node = (edge or {}).get("node") or {}
            caster = node.get("broadcaster") or {}
            channel_id = str(caster.get("id") or "")
            if not channel_id.isdigit() or node.get("id") in seen:
                continue
            seen.add(node["id"])
            fresh += 1
            for camp in (caster.get("channel") or {}).get("viewerDropCampaigns") or []:
                if camp.get("id") and camp.get("game"):  # oyunsuz olanlar yayıncıya özel abonelik kampanyalarıdır
                    self._scan.found_on[str(camp["id"])] = channel_id
        return fresh

    async def _scan_streams(self, sort: str, seen: set[str]) -> None:
        after: str | None = None
        for _ in range(_SCAN_MAX_PAGES):
            resp = await self._gql_request({"query": _SCAN_QUERY, "variables": {"after": after, "sort": sort}})
            streams = (resp.get("data") or {}).get("streams") or {}
            edges = streams.get("edges") or []
            fresh = self._note_streams(edges, seen)
            after = edges[-1].get("cursor") if edges else None
            # Hiç yeni yayın yoksa öbür uçtan gelen taramayla buluşulmuştur
            if not fresh or not after or not (streams.get("pageInfo") or {}).get("hasNextPage"):
                return

    async def _scan_games(self, names: list[str], seen: set[str]) -> None:
        """Kullanıcının seçtiği oyunlara ayrıca bakar; az izlenen yayınları genel tarama kaçırabilir."""
        for batch in _chunked(names, 10):
            params = ",".join(f"$g{i}:String!" for i in range(len(batch)))
            body = " ".join(
                f"g{i}:game(name:$g{i}){{streams(first:10,options:{{systemFilters:[DROPS_ENABLED]}}){{edges{{node{{{_SCAN_NODE}}}}}}}}}"
                for i in range(len(batch))
            )
            resp = await self._gql_request(
                {"query": f"query({params}){{{body}}}", "variables": {f"g{i}": name for i, name in enumerate(batch)}}
            )
            for game in (resp.get("data") or {}).values():
                self._note_streams(((game or {}).get("streams") or {}).get("edges") or [], seen)

    async def _read_found_campaigns(self, channel_ids: list[str]) -> None:
        body = " ".join(
            f'c{i}:channel(id:"{cid}"){{viewerDropCampaigns{{{_SCAN_CAMPAIGN_FIELDS}}}}}' for i, cid in enumerate(channel_ids)
        )
        resp = await self._gql_request({"query": f"query{{{body}}}"})
        for channel in (resp.get("data") or {}).values():
            for camp in (channel or {}).get("viewerDropCampaigns") or []:
                if camp.get("id") and camp.get("game"):
                    self._found_raw[str(camp["id"])] = camp

    async def _run_discovery(self, jobs: list[Any]) -> bool:
        """İşleri birlikte yürütür. Bir kısmı aksarsa bulunanlarla devam edilir, oturum sorunları yukarı iletilir."""
        errors = [r for r in await asyncio.gather(*jobs, return_exceptions=True) if isinstance(r, BaseException)]
        for exc in errors:
            if isinstance(exc, (AuthRequiredError, ChallengeRequiredError)) or not isinstance(exc, Exception):
                raise exc
        if errors:
            self.log("WARNING", f"Twitch kampanya taraması eksik kaldı: {errors[0]}")
            if not self._scan.found_on:
                raise errors[0]
        return not errors

    async def _discover_campaigns(self) -> list[dict[str, Any]]:
        scan = self._scan
        async with scan.lock:  # aynı anda isteyen ikinci hesap yeni tarama başlatmaz, sonucu bekler
            if time.monotonic() >= scan.due:
                seen: set[str] = set()
                games = [g for g in self.config.priority_games if g.strip()]
                complete = await self._run_discovery(
                    [self._scan_streams("VIEWER_COUNT", seen), self._scan_streams("VIEWER_COUNT_ASC", seen), self._scan_games(games, seen)]
                )
                scan.due = time.monotonic() + (_SCAN_SECONDS if complete else _SCAN_RETRY_SECONDS)
                scan.runs += 1
        if self._read_run != scan.runs or time.monotonic() >= self._scan_details_due:
            channels = list(dict.fromkeys(scan.found_on.values()))
            await self._run_discovery([self._read_found_campaigns(batch) for batch in _chunked(channels, 15)])
            self._read_run = scan.runs
            self._scan_details_due = time.monotonic() + _SCAN_DETAILS_SECONDS
        for cid, camp in self.remembered.items():
            self._found_raw.setdefault(cid, camp)
        now = datetime.now(timezone.utc)
        for cid, camp in list(self._found_raw.items()):
            ends_at = _parse_iso(camp.get("endAt"))
            if ends_at is not None and ends_at <= now:
                del self._found_raw[cid]
                scan.found_on.pop(cid, None)
        self.remembered = {cid: self._to_remember(camp) for cid, camp in self._found_raw.items() if (camp.get("allow") or {}).get("channels")}
        return copy.deepcopy(list(self._found_raw.values()))

    @staticmethod
    def _to_remember(camp: dict[str, Any]) -> dict[str, Any]:
        """Twitch kanala özel kampanyayı yalnızca yayıncı canlıyken bildirir; program kapanıp açılınca bu kayıt kullanılır.

        İlerleme saklanmaz, her zaman envanterden okunur.
        """
        drops = [{k: v for k, v in d.items() if k != "self"} for d in camp.get("timeBasedDrops") or [] if isinstance(d, dict)]
        return {**camp, "timeBasedDrops": drops}

    async def fetch_campaigns(self) -> list[DropCampaign]:
        if not self.account.authenticated:
            await self.validate_session()
        if not self.account.authenticated:
            raise AuthRequiredError("Twitch kampanyaları için giriş yapmalısınız.")

        fetch_rw = bool(getattr(self.config, "remind_sub_rewards", True))
        try:
            inv_resp, camp_resp = await asyncio.gather(
                self._gql_request(_build_gql("Inventory", {"fetchRewardCampaigns": fetch_rw})),
                self._gql_request(_build_gql("Campaigns", {"fetchRewardCampaigns": fetch_rw})),
            )
        except ProviderError:
            if not fetch_rw:
                raise
            inv_resp, camp_resp = await asyncio.gather(
                self._gql_request(_build_gql("Inventory", {"fetchRewardCampaigns": False})),
                self._gql_request(_build_gql("Campaigns", {"fetchRewardCampaigns": False})),
            )

        current_user_inv = (inv_resp.get("data") or {}).get("currentUser") or {}
        inventory = current_user_inv.get("inventory") or {}
        ongoing = inventory.get("dropCampaignsInProgress") or []
        claimed_benefits: dict[str, datetime | None] = {}
        for b in inventory.get("gameEventDrops") or []:
            if isinstance(b, dict) and b.get("id"):
                claimed_benefits[str(b["id"])] = _parse_iso(b.get("lastAwardedAt"))

        merged_raw: dict[str, dict[str, Any]] = {}
        for c in ongoing:
            if isinstance(c, dict) and c.get("id"):
                merged_raw[str(c["id"])] = c

        current_user_camp = (camp_resp.get("data") or {}).get("currentUser") or {}
        now_sub = datetime.now(timezone.utc)
        sub_map: dict[str, SubRewardReminder] = {}
        raw_reward_camps: list[Any] = []
        raw_reward_camps.extend(current_user_camp.get("rewardCampaignsAvailableToUser") or [])
        raw_reward_camps.extend(current_user_inv.get("rewardCampaignsAvailableToUser") or [])
        raw_reward_camps.extend(inventory.get("rewardCampaigns") or [])
        raw_reward_camps.extend(inventory.get("availableRewards") or [])
        for rc in raw_reward_camps:
            parsed_rc = self._parse_reward_campaign(rc, now_sub)
            if parsed_rc is not None:
                sub_map[parsed_rc.id] = parsed_rc
        self.last_sub_rewards = list(sub_map.values())
        available_list = current_user_camp.get("dropCampaigns") or []
        available_map: dict[str, dict[str, Any]] = {}
        expired_added = 0
        for c in available_list:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            cid = str(c["id"])
            st = str(c.get("status") or "").upper()
            if st in ("ACTIVE", "UPCOMING"):
                available_map[cid] = c
            elif cid not in merged_raw and expired_added < 30 and c.get("game"):
                # Süresi dolmuş/pasif kampanyaları da ek GQL yükü yaratmadan listeye dahil et
                merged_raw[cid] = c
                expired_added += 1

        details: list[Any] = []
        if current_user_camp and current_user_camp.get("dropCampaigns") is None:
            details = await self._discover_campaigns()
        channel_login_var = str(self.account.user_id or self.account.username or "")
        for batch_ids in _chunked(list(available_map.keys()), 20):
            ops = [
                _build_gql("CampaignDetails", {"channelLogin": channel_login_var, "dropID": cid})
                for cid in batch_ids
            ]
            try:
                details_list = await self._gql_request(ops)
            except ProviderError as exc:
                self.log("WARNING", f"Bazı Twitch kampanya detayları alınamadı: {exc}")
                continue
            for item in details_list if isinstance(details_list, list) else [details_list]:
                details.append(((item.get("data") or {}).get("user") or {}).get("dropCampaign"))

        for dc in details:
            if not isinstance(dc, dict) or not dc.get("id"):
                continue
            cid = str(dc["id"])
            combined = _deep_merge(available_map.get(cid, {}), dc)
            if cid not in merged_raw:
                merged_raw[cid] = combined
                continue
            # Ödüllerin self (ilerleme/claim) alanlarını koru
            existing_drops = {
                str(d["id"]): d
                for d in (merged_raw[cid].get("timeBasedDrops") or [])
                if isinstance(d, dict) and d.get("id")
            }
            new_drops = []
            for d in combined.get("timeBasedDrops") or []:
                did = str(d.get("id") or "")
                new_drops.append(_deep_merge(existing_drops[did], d) if did in existing_drops else d)
            merged_raw[cid] = _deep_merge(merged_raw[cid], combined)
            if new_drops:
                merged_raw[cid]["timeBasedDrops"] = new_drops

        # Details sorgusu atlanan/boş dönen UPCOMING kampanyalar da kaybolmasın
        for cid, raw_c in available_map.items():
            if cid not in merged_raw and raw_c.get("game"):
                merged_raw[cid] = raw_c

        now = datetime.now(timezone.utc)
        campaigns: list[DropCampaign] = []
        for raw in merged_raw.values():
            parsed = self._parse_campaign(raw, claimed_benefits, now)
            if parsed is None and raw.get("game") and str(raw.get("status") or "").upper() == "EXPIRED":
                g = raw.get("game") or {}
                if isinstance(g, dict) and g.get("id"):
                    gname = str(g.get("displayName") or g.get("name") or "Twitch")
                    campaigns.append(
                        DropCampaign(
                            id=str(raw["id"]),
                            platform=self.name,
                            name=str(raw.get("name") or gname),
                            game_name=gname,
                            game_id=str(g["id"]),
                            image_url=_clean_box_art(g.get("boxArtURL")),
                            status=CampaignStatus.EXPIRED,
                            starts_at=raw.get("startAt"),
                            ends_at=raw.get("endAt"),
                            is_account_linked=bool((raw.get("self") or {}).get("isAccountConnected", False)),
                            account_link_url=raw.get("accountLinkURL") or None,
                            rewards=[],
                        )
                    )
                continue
            if parsed is not None:
                campaigns.append(parsed)

        campaigns.sort(
            key=lambda c: (
                0 if c.status == CampaignStatus.ACTIVE else (1 if c.status == CampaignStatus.UPCOMING else 2),
                0 if c.is_account_linked else 1,
                c.ends_at or "9999",
            )
        )
        return campaigns

    async def _bulk_stream_info(self, logins: list[str], limit: int = 60) -> list[LiveChannel]:
        live: list[LiveChannel] = []
        for batch in _chunked(logins[:limit], 20):
            ops = [_build_gql("GetStreamInfo", {"channel": login}) for login in batch]
            try:
                results = await self._gql_request(ops)
            except BLOCKING_ERRORS:
                raise
            except ProviderError as exc:
                self.log("WARNING", f"Kanal durumu toplu sorgusu başarısız: {exc}")
                continue
            res_list = results if isinstance(results, list) else [results]
            for req_login, item in zip(batch, res_list):
                user = (item.get("data") or {}).get("user")
                if not isinstance(user, dict) or not user.get("stream"):
                    continue
                stream = user["stream"]
                settings = user.get("broadcastSettings") or {}
                game = settings.get("game") or {}
                login = str(user.get("login") or req_login or "").lower()
                uid = user.get("id")
                if not login or not uid:
                    continue
                live.append(
                    LiveChannel(
                        platform=self.name,
                        id=str(uid),
                        login=login,
                        display_name=str(user.get("displayName") or login),
                        title=str(settings.get("title") or ""),
                        game_name=str(game.get("displayName") or game.get("name") or ""),
                        game_id=str(game["id"]) if game.get("id") else None,
                        viewers=int(stream.get("viewersCount") or 0),
                        is_live=True,
                        drops_enabled=True,
                        url=f"https://www.twitch.tv/{login}",
                        stream_id=str(stream["id"]) if stream.get("id") else None,
                    )
                )
        live.sort(key=lambda c: c.viewers, reverse=True)
        return live

    async def _listed_live(self, campaign: DropCampaign) -> list[LiveChannel]:
        """Kampanyanın yayıncı listesinin tamamında şu an yayında olanlar; kampanyanın oyununu yayınlayanlar önde."""
        cached = self._scan.live.get(campaign.id)
        if cached is None or time.monotonic() - cached[0] > _ACL_LIVE_SECONDS:
            rows = await self._read_listed(campaign)
            rows.sort(key=lambda c: (not campaign.progresses_on(c), -c.viewers))
            cached = self._scan.live[campaign.id] = (time.monotonic(), rows)
        return [c.model_copy(deep=True) for c in cached[1]]

    async def _read_listed(self, campaign: DropCampaign) -> list[LiveChannel]:
        ids = [p.id for p in campaign.allowed_channels if p.id]
        if len(ids) < len(campaign.allowed_channel_logins):
            return await self._bulk_stream_info(campaign.allowed_channel_logins, _ACL_LIMIT)
        answers = await asyncio.gather(
            *(self._gql_request({"query": _LIVE_QUERY, "variables": {"ids": part}}) for part in _chunked(ids, 100)),
            return_exceptions=True,
        )
        failed = [a for a in answers if isinstance(a, BaseException)]
        for exc in failed:
            if isinstance(exc, BLOCKING_ERRORS) or not isinstance(exc, ProviderError):
                raise exc
        if len(failed) == len(answers):  # Twitch toplu sorguyu kabul etmedi; kanallar eski yolla tek tek sorulur
            return await self._bulk_stream_info(campaign.allowed_channel_logins, _ACL_LIMIT)
        if failed:
            self.log("DEBUG", f"{campaign.name}: yayıncı listesinin bir kısmına bakılamadı: {failed[0]}")
        rows: list[LiveChannel] = []
        for answer in answers:
            if isinstance(answer, BaseException):
                continue
            for user in (answer.get("data") or {}).get("users") or []:
                stream = (user or {}).get("stream")
                if not stream or not user.get("login"):
                    continue
                login, game = str(user["login"]).lower(), stream.get("game") or {}
                rows.append(
                    LiveChannel(
                        platform=self.name,
                        id=str(user["id"]),
                        login=login,
                        display_name=str(user.get("displayName") or login),
                        title=str((user.get("broadcastSettings") or {}).get("title") or ""),
                        game_name=str(game.get("displayName") or game.get("name") or ""),
                        game_id=str(game["id"]) if game.get("id") else None,
                        viewers=int(stream.get("viewersCount") or 0),
                        url=f"https://www.twitch.tv/{login}",
                        stream_id=str(stream["id"]) if stream.get("id") else None,
                        acl_based=True,
                    )
                )
        return rows

    async def _resolve_slug(self, game_name: str, fallback_slug: str) -> str:
        try:
            resp = await self._gql_request(_build_gql("SlugRedirect", {"name": game_name}))
            game = (resp.get("data") or {}).get("game")
            if isinstance(game, dict) and game.get("slug"):
                return str(game["slug"])
        except ProviderError:
            pass
        return fallback_slug

    async def _filter_by_available_drops(
        self, channels: list[LiveChannel], campaign: DropCampaign
    ) -> list[LiveChannel]:
        """DropsHighlightService_AvailableDrops ile kanalın gerçekten bu kampanyayı verdiğini doğrular."""
        if not channels:
            return []
        verified: list[LiveChannel] = []
        for batch in _chunked(channels[:30], 15):
            ops = [_build_gql("AvailableDrops", {"channelID": str(ch.id)}) for ch in batch]
            try:
                results = await self._gql_request(ops)
            except ProviderError:
                return channels
            res_list = results if isinstance(results, list) else [results]
            for ch, item in zip(batch, res_list):
                v_camps = (((item.get("data") or {}).get("channel") or {}).get("viewerDropCampaigns")) or []
                ids = {str(vc.get("id") or "") for vc in v_camps if isinstance(vc, dict)}
                if campaign.id in ids:
                    ch.drops_enabled = True
                    verified.append(ch)
                elif not ids:
                    ch.drops_enabled = False
        return verified

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        if not campaign.is_general and campaign.allowed_channel_logins:
            channels = [
                c
                for c in await self._listed_live(campaign)
                if campaign.any_game or not campaign.game_id or c.game_id == campaign.game_id
            ]
            if getattr(self.config, "available_drops_check", False) and channels:
                verified = await self._filter_by_available_drops(channels, campaign)
                if verified:
                    return verified
            return channels

        slug = campaign.game_slug or slugify_game(campaign.game_name)
        cq = int(getattr(self.config, "connection_quality", 1) or 1)
        limit = min(80, max(24, cq * 16))
        pref_langs = [str(x).upper() for x in (getattr(self.config, "broadcaster_languages", None) or []) if str(x).strip()]
        lang_attempts = [pref_langs, []] if pref_langs else [[]]

        for langs in lang_attempts:
            for filters in (["DROPS_ENABLED"], []):
                resp = await self._gql_request(
                    _build_gql(
                        "GameDirectory",
                        {
                            "limit": limit,
                            "slug": slug,
                            "options": {"systemFilters": filters, "broadcasterLanguages": langs},
                        },
                    )
                )
                game_node = (resp.get("data") or {}).get("game")
                if game_node is None and filters == ["DROPS_ENABLED"] and not langs:
                    resolved = await self._resolve_slug(campaign.game_name, slug)
                    if resolved != slug:
                        slug = resolved
                        continue
                    return []
                if not isinstance(game_node, dict):
                    continue
                edges = ((game_node.get("streams") or {}).get("edges")) or []
                channels = []
                for edge in edges:
                    node = (edge or {}).get("node") or {}
                    broadcaster = node.get("broadcaster") or {}
                    if not broadcaster or not broadcaster.get("login"):
                        continue
                    login = str(broadcaster["login"]).lower()
                    g = node.get("game") or {}
                    channels.append(
                        LiveChannel(
                            platform=self.name,
                            id=str(broadcaster["id"]),
                            login=login,
                            display_name=str(broadcaster.get("displayName") or login),
                            title=str(node.get("title") or ""),
                            game_name=str(g.get("displayName") or g.get("name") or campaign.game_name),
                            game_id=str(g["id"]) if g.get("id") else campaign.game_id,
                            viewers=int(node.get("viewersCount") or 0),
                            is_live=True,
                            drops_enabled=bool(filters),
                            url=f"https://www.twitch.tv/{login}",
                            stream_id=str(node["id"]) if node.get("id") else None,
                        )
                    )
                if channels:
                    if getattr(self.config, "available_drops_check", False):
                        verified = await self._filter_by_available_drops(channels, campaign)
                        if verified:
                            return verified
                        continue
                    return channels
        return []

    async def list_campaign_channels(self, campaign: DropCampaign, limit: int) -> list[LiveChannel]:
        if campaign.is_general or not campaign.allowed_channel_logins:
            return (await self.find_live_channels(campaign))[:limit]
        live = await self._listed_live(campaign)
        seen = {c.login for c in live}
        for ch in live:
            ch.acl_based = True
        # Çevrimdışı yayıncılar da dinlenir; yayın açtıkları anda haber gelir
        offline = [
            LiveChannel(
                platform=self.name,
                id=p.id,
                login=p.login,
                display_name=p.display_name,
                game_id=campaign.game_id,
                is_live=False,
                acl_based=True,
                avatar_url=p.avatar_url,
                url=p.url,
            )
            for p in campaign.allowed_channels
            if p.id and p.login not in seen
        ]
        return (live + offline)[:limit]

    # --- Canlı bildirimler (PubSub) ---

    async def start_realtime(self) -> None:
        if self._realtime is not None or not self.account.user_id:
            return
        self._realtime = TwitchRealtime(
            token_getter=self._access_token,
            on_message=self._on_realtime_message,
            log=self.log,
            on_status=lambda: self.emit("realtime_status"),
            on_traffic=lambda sent, received: self.bandwidth.record_ws(
                self.name, bytes_sent=sent, bytes_received=received
            ),
            proxy=str(self.config.proxy_url or "").strip(),
        )
        self._realtime.start()
        await self._sync_topics()

    async def stop_realtime(self) -> None:
        client, self._realtime = self._realtime, None
        self._tracked_ids = []
        if client is not None:
            await client.stop()

    async def track_channels(self, channel_ids: list[str]) -> None:
        self._tracked_ids = list(dict.fromkeys(channel_ids))[: self.max_tracked_channels]
        await self._sync_topics()

    async def _sync_topics(self) -> None:
        if self._realtime is None:
            return
        uid = self.account.user_id
        topics = [f"{name}.{uid}" for name in _USER_TOPICS]
        topics += [f"raid.{view.channel.id}" for view in (self._view, self._side_view) if view is not None]
        topics += [f"{name}.{cid}" for cid in self._tracked_ids for name in _CHANNEL_TOPICS]
        await self._realtime.set_topics(topics)

    def realtime_status(self) -> dict[str, Any] | None:
        return self._realtime.status() if self._realtime is not None else None

    def _is_listening(self, name: str) -> bool:
        return self._realtime is not None and self._realtime.is_listening(f"{name}.{self.account.user_id}")

    def is_realtime_active(self) -> bool:
        return self._is_listening("user-drop-events")

    def _on_realtime_message(self, name: str, target: str, message: dict[str, Any]) -> None:
        kind = str(message.get("type") or "")
        data = message.get("data") if isinstance(message.get("data"), dict) else {}
        if name == "user-drop-events":
            drop_id = str(data.get("drop_id") or "")
            if kind == "drop-progress" and drop_id:
                self.emit("drop_progress", reward_id=drop_id, minutes=int(data.get("current_progress_min") or 0))
            elif kind == "drop-claim" and drop_id:
                self.emit("drop_claim", reward_id=drop_id, claim_id=str(data.get("drop_instance_id") or ""))
        elif name == "onsite-notifications":
            note = data.get("notification") or {}
            if kind == "create-notification" and note.get("type") in _INVENTORY_NOTIFICATIONS:
                self.emit("inventory_changed")
            elif kind == "create-notification" and str(note.get("type") or "").endswith("_earned_code"):
                self.emit("codes_changed")
        elif name == "raid":
            raid = message.get("raid") or {}
            if kind.startswith("raid_update") and raid.get("id") and raid.get("target_login"):
                self.emit("raid", raid_id=str(raid["id"]), target_login=str(raid["target_login"]))
        elif name == "community-points-user-v1":
            if kind == "points-earned":
                gain = data.get("point_gain") or {}
                self.emit(
                    "points_earned",
                    channel_id=str(data.get("channel_id") or ""),
                    points=int(gain.get("total_points") or 0),
                    balance=(data.get("balance") or {}).get("balance"),
                    reason=str(gain.get("reason_code") or ""),
                )
            elif kind == "claim-available":
                claim = data.get("claim") or {}
                if claim.get("id") and claim.get("channel_id"):
                    self.emit("points_claimable", channel_id=str(claim["channel_id"]), claim_id=str(claim["id"]))
        elif name == "video-playback-by-id":
            if kind == "viewcount":
                self.emit("viewers", channel_id=target, viewers=int(message.get("viewers") or 0))
            elif kind == "stream-up":
                self.emit("stream_up", channel_id=target)
            elif kind == "stream-down":
                self.emit("stream_down", channel_id=target)
        elif name == "broadcast-settings-update":
            self.emit(
                "channel_updated",
                channel_id=target,
                title=str(message.get("status") or ""),
                game_name=str(message.get("game") or ""),
                game_id=str(message.get("game_id") or ""),
            )

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        cleaned = login.strip().lower().removeprefix("https://www.twitch.tv/").removeprefix("https://twitch.tv/").strip("/")
        if not cleaned:
            return None
        found = await self._bulk_stream_info([cleaned])
        return found[0] if found else None

    async def _video_source(self, channel: LiveChannel) -> str | None:
        resp = await self._gql_request(_build_gql("PlaybackAccessToken", {"login": channel.login}))
        token_data = (resp.get("data") or {}).get("streamPlaybackAccessToken")
        if not isinstance(token_data, dict):
            return None
        value = quote(str(token_data.get("value") or ""), safe="")
        sig = quote(str(token_data.get("signature") or ""), safe="")
        if not value or not sig:
            return None
        return (
            f"https://usher.ttvnw.net/api/channel/hls/{channel.login}.m3u8"
            f"?sig={sig}&token={value}&p={random.randint(100000, 999999)}"
        )

    async def _fetch_variant_playlist(self, channel: LiveChannel) -> str | None:
        master_url = await self._video_source(channel)
        if master_url is None:
            return None
        m_resp = await self.http_request(
            "GET",
            master_url,
            headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
            check_challenge=False,
        )
        if m_resp.status_code >= 400:
            return None
        lines = [line.strip() for line in m_resp.text.splitlines() if line.strip() and line.strip().startswith("http")]
        if not lines:
            return None
        # Son URL genellikle en düşük bant genişliğine sahip akıştır (audio_only / 160p)
        return lines[-1]

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        self._view = await self._open_view(channel)
        if self._view is None:
            return False
        self._current_channel = channel
        self._current_campaign = campaign
        await self._sync_topics()
        return True

    async def _open_view(self, channel: LiveChannel) -> _StreamView | None:
        url = await self._fetch_variant_playlist(channel)
        return _StreamView(channel, url, time.monotonic()) if url else None

    def can_watch_two(self) -> bool:
        return True

    async def start_side_watch(self, channel: LiveChannel, campaign: DropCampaign | None = None) -> bool:
        self._side_view = await self._open_view(channel)
        await self._sync_topics()
        return self._side_view is not None

    async def tick_side_watch(self) -> tuple[bool, str | None]:
        return await self._tick_view(self._side_view) if self._side_view is not None else (False, None)

    async def stop_side_watch(self) -> None:
        self._side_view = None
        await self._sync_topics()

    async def _send_spade_gql(self, channel: LiveChannel) -> None:
        if not channel.stream_id or not self.account.user_id:
            return
        payload = [
            {
                "event": "minute-watched",
                "properties": {
                    "broadcast_id": str(channel.stream_id),
                    "channel_id": str(channel.id),
                    "channel": channel.login,
                    "client_time": iso_now(),
                    "game": channel.game_name or "",
                    "game_id": str(channel.game_id or ""),
                    "hidden": False,
                    "is_live": True,
                    "live": True,
                    "logged_in": True,
                    "minutes_logged": 1,
                    "muted": False,
                    "player": "site",
                    "user_id": self.account.user_id,
                },
            }
        ]
        compressed = gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        b64_data = base64.b64encode(compressed).decode("ascii")
        op = {
            "query": (
                "mutation SendEvents($input: SendSpadeEventsInput!) "
                "{ sendSpadeEvents(input: $input) { statusCode } }"
            ),
            "variables": {
                "input": {
                    "data": b64_data,
                    "repository": "twilight",
                    "encoding": "GZIP_B64",
                }
            },
        }
        try:
            await self._gql_request(op)
        except ProviderError as exc:
            self.log("DEBUG", f"Spade GQL sinyali atlandı: {exc}")

    async def tick_watch(self) -> tuple[bool, str | None]:
        if self._view is None:
            return False, "Aktif kanal yok."
        return await self._tick_view(self._view)

    async def _tick_view(self, view: _StreamView) -> tuple[bool, str | None]:
        channel = view.channel
        if view is self._view and self.play_video(channel):  # ikinci kanalın videosu indirilmez
            await self._report_minute(view)
            return True, None

        # 12 dakikada bir veya yoksa HLS variant URL'sini yenile
        if not view.playlist_url or (time.monotonic() - view.fetched_at) > 720:
            refreshed = await self._fetch_variant_playlist(channel)
            if not refreshed:
                return False, f"{channel.display_name} yayını kapalı veya erişilemiyor."
            view.playlist_url = refreshed
            view.fetched_at = time.monotonic()

        pl_resp = await self.http_request(
            "GET",
            view.playlist_url,
            headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
            check_challenge=False,
        )
        if pl_resp.status_code in (401, 403):
            refreshed = await self._fetch_variant_playlist(channel)
            if not refreshed:
                return False, "HLS oynatma belirteci yenilenemedi."
            view.playlist_url = refreshed
            view.fetched_at = time.monotonic()
            pl_resp = await self.http_request(
                "GET",
                view.playlist_url,
                headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
                check_challenge=False,
            )

        if pl_resp.status_code >= 400:
            view.playlist_url = None
            return False, f"Yayın akışı yanıt vermedi (HTTP {pl_resp.status_code})."

        chunks = [
            line.strip()
            for line in pl_resp.text.splitlines()
            if line.strip().startswith("http")
        ]
        if not chunks:
            return False, "HLS parça listesi boş."

        # Yeni parçaların hepsini iste; yoksa son parçayı yokla. Yalnızca son parçayı (ve bağlantıyı açık tutarak)
        # istemek 28.12.2026'da gerçek hesapta denendi: 7 dakika boyunca drop ilerlemesi gelmedi.
        new_chunks = [c for c in chunks if c not in view.seen_chunks]
        targets = new_chunks if new_chunks else chunks[-1:]
        succeeded = 0
        for chunk_url in targets:
            h_resp = await self.http_request(
                "HEAD",
                chunk_url,
                headers={"User-Agent": self._profile().user_agent},
                check_challenge=False,
            )
            if h_resp.status_code != 200:
                if h_resp.status_code == 404:
                    continue
                return False, f"HLS HEAD hatası (HTTP {h_resp.status_code})."
            view.seen_chunks.add(chunk_url)
            succeeded += 1

        if succeeded == 0:
            view.playlist_url = None
            return False, "HLS parçalarının tamamı 404 döndü (yayın kesilmiş olabilir)."

        if len(view.seen_chunks) > 120:
            view.seen_chunks = set(chunks[-40:])

        await self._report_minute(view)
        return True, None

    async def _report_minute(self, view: _StreamView) -> None:
        now_m = time.monotonic()
        # Drop'lar için HLS isteği yetiyor; kanal puanı ise yalnızca izlenen dakika bildirilince işliyor
        reports = self.points_enabled() or self.config.twitch_watch_mode == TwitchWatchMode.HLS_HEAD_AND_SPADE
        if reports and (now_m - view.last_spade_at) >= 55:
            await self._send_spade_gql(view.channel)
            view.last_spade_at = now_m

    async def stop_watch(self) -> None:
        self.stop_video()
        self._current_channel = None
        self._current_campaign = None
        self._view = None

    async def refresh_progress(
        self,
        campaigns: list[DropCampaign],
        channel: LiveChannel | None = None,
    ) -> tuple[bool, dict[str, int]]:
        updates: dict[str, int] = {}
        target = channel or self._current_channel
        if target is not None:
            try:
                ctx = await self._gql_request(_build_gql("CurrentDrop", {"channelID": str(target.id)}))
                session = ((ctx.get("data") or {}).get("currentUser") or {}).get("dropCurrentSession")
                if isinstance(session, dict) and session.get("dropID"):
                    did = str(session["dropID"])
                    mins = int(session.get("currentMinutesWatched") or 0)
                    updates[did] = mins
                    return True, updates
            except BLOCKING_ERRORS:
                raise
            except ProviderError:
                pass

        try:
            inv = await self._gql_request(_build_gql("Inventory"))
            ongoing = (((inv.get("data") or {}).get("currentUser") or {}).get("inventory") or {}).get(
                "dropCampaignsInProgress"
            ) or []
            reward_map = {r.id: r for c in campaigns for r in c.rewards}
            for camp in ongoing:
                for d in (camp or {}).get("timeBasedDrops") or []:
                    did = str((d or {}).get("id") or "")
                    self_edge = (d or {}).get("self") or {}
                    if did:
                        mins = int(self_edge.get("currentMinutesWatched") or 0)
                        updates[did] = mins
                        rw = reward_map.get(did)
                        if rw is not None:
                            if self_edge.get("dropInstanceID"):
                                rw.claim_id = str(self_edge["dropInstanceID"])
                            if self_edge.get("isClaimed"):
                                rw.is_claimed = True
            return True, updates
        except BLOCKING_ERRORS:
            raise
        except ProviderError:
            return False, updates

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        if reward.is_claimed:
            return True, "Ödül zaten alınmış."
        claim_id = reward.claim_id
        if not claim_id and self.account.user_id:
            claim_id = f"{self.account.user_id}#{campaign.id}#{reward.id}"
        if not claim_id:
            return False, "Drop talep kimliği (claim_id) bulunamadı."

        resp = await self._gql_request(
            _build_gql("ClaimDrop", {"input": {"dropInstanceID": claim_id}})
        )
        if resp.get("errors"):
            return False, str(resp["errors"])
        data = resp.get("data") or {}
        if data.get("errors"):
            return False, str(data["errors"])
        result = data.get("claimDropRewards") or {}
        status = str(result.get("status") or "")
        if status not in ("ELIGIBLE_FOR_ALL", "DROP_INSTANCE_ALREADY_CLAIMED"):
            return False, f"Twitch talep yanıtı: {status or 'bilinmiyor'}"
        # Oyun hesabı bağlı değilken Twitch "tamam" deyip ödülü vermeyebilir (kodla verilen ödüller hariç)
        if campaign.needs_link and not await self._is_really_claimed(reward.id):
            return False, "Oyun hesabı bağlı olmadığı için Twitch ödülü vermedi. Önce hesabınızı bağlayın."
        return True, "Ödül başarıyla alındı."

    async def _is_really_claimed(self, drop_id: str) -> bool:
        inventory = ((await self._gql_request(_build_gql("Inventory"))).get("data") or {}).get("currentUser") or {}
        for camp in (inventory.get("inventory") or {}).get("dropCampaignsInProgress") or []:
            for drop in (camp or {}).get("timeBasedDrops") or []:
                if str((drop or {}).get("id")) == drop_id:
                    return bool((drop.get("self") or {}).get("isClaimed"))
        return True  # kampanya tamamlanınca devam edenler listesinden çıkar

    async def check_and_claim_channel_points(self, channel: LiveChannel) -> int:
        if not self.account.authenticated or not getattr(self.config, "auto_claim_channel_points", True):
            return 0
        try:
            ctx = await self._gql_request(_build_gql("ChannelPointsContext", {"channelLogin": channel.login}))
        except ProviderError:
            return 0
        community = (ctx.get("data") or {}).get("community") or {}
        ch_node = community.get("channel") or {}
        cp = (ch_node.get("self") or {}).get("communityPoints") or {}
        if isinstance(cp.get("balance"), int):
            self.emit("points_balance", channel_id=channel.id, balance=cp["balance"])
        avail = cp.get("availableClaim")
        if not isinstance(avail, dict) or not avail.get("id"):
            return 0
        ch_id = str(community.get("id") or ch_node.get("id") or channel.id)
        if not ch_id or not await self.claim_channel_points(ch_id, str(avail["id"])):
            return 0
        self.log("INFO", f"Bonus kanal puanı toplandı ({channel.display_name}).")
        return 1

    async def followed_live(self) -> list[LiveChannel]:
        fetched_at, logins = self._follow_cache
        if not logins or time.monotonic() - fetched_at > _FOLLOWS_SECONDS:
            logins, page = [], {"limit": 100, "order": "DESC"}
            while len(logins) < _FOLLOWS_LIMIT:
                resp = await self._gql_request(_build_gql("ChannelFollows", page))
                follows = ((resp.get("data") or {}).get("user") or {}).get("follows") or {}
                edges = follows.get("edges") or []
                logins += [str(e["node"]["login"]).lower() for e in edges if ((e or {}).get("node") or {}).get("login")]
                cursor = (edges[-1] or {}).get("cursor") if edges else None
                if not cursor or not (follows.get("pageInfo") or {}).get("hasNextPage"):
                    break
                page = {**page, "cursor": cursor}
            self._follow_cache = (time.monotonic(), logins)
        return await self._bulk_stream_info(logins, limit=_FOLLOWS_LIMIT) if logins else []

    async def fetch_points_balances(self, logins: list[str]) -> dict[str, int]:
        found: dict[str, int] = {}
        for part in _chunked([x.lower() for x in logins if _LOGIN_RE.fullmatch(x.lower())], 30):
            query = " ".join(
                f'c{i}:channel(name:"{login}"){{self{{communityPoints{{balance}}}}}}' for i, login in enumerate(part)
            )
            data = (await self._gql_request({"query": f"query{{{query}}}"})).get("data") or {}
            for i, login in enumerate(part):
                points = ((data.get(f"c{i}") or {}).get("self") or {}).get("communityPoints") or {}
                if isinstance(points.get("balance"), int):
                    found[login] = points["balance"]
        return found

    async def join_raid(self, raid_id: str) -> bool:
        query = "mutation($input:JoinRaidInput!){joinRaid(input:$input){raidID}}"
        try:
            resp = await self._gql_request({"query": query, "variables": {"input": {"raidID": raid_id}}})
        except ProviderError as exc:
            self.log("DEBUG", f"Baskına katılınamadı: {exc}")
            return False
        return bool(((resp.get("data") or {}).get("joinRaid") or {}).get("raidID"))

    async def fetch_reward_codes(self) -> list[RewardCode]:
        """Twitch, kodla verilen ödülleri hesabın bildirimlerine yazar."""
        query = (
            "query{currentUser{notifications(first:50){edges{node{id type body createdAt actions{url}}}}}}"
        )
        user = ((await self._gql_request({"query": query})).get("data") or {}).get("currentUser") or {}
        codes: list[RewardCode] = []
        for edge in (user.get("notifications") or {}).get("edges") or []:
            note = (edge or {}).get("node") or {}
            if not str(note.get("type") or "").endswith("_earned_code"):
                continue
            body = str(note.get("body") or "")
            code = _REWARD_CODE_RE.search(body)
            if code is None:
                continue
            title = _REWARD_TITLE_RE.search(body)
            urls = [a["url"] for a in note.get("actions") or [] if str((a or {}).get("url") or "").startswith("https://")]
            codes.append(
                RewardCode(
                    id=str(note["id"]),
                    platform=self.name,
                    title=title[1].strip() if title else "Twitch ödülü",
                    code=code[1],
                    url=urls[0] if urls else None,
                    created_at=str(note.get("createdAt") or iso_now()),
                )
            )
        return codes

    async def claim_channel_points(self, channel_id: str, claim_id: str) -> bool:
        try:
            res = await self._gql_request(
                _build_gql("ClaimCommunityPoints", {"input": {"claimID": claim_id, "channelID": channel_id}})
            )
        except ProviderError:
            return False
        err = ((res.get("data") or {}).get("claimCommunityPoints") or {}).get("error")
        return not res.get("errors") and not err
