from __future__ import annotations

import json
import random
import re
import string
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    iso_now,
)
from .base import AuthRequiredError, PlatformProvider

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
PLAYER_RE = re.compile(r"ytInitialPlayerResponse\s*=\s*(\{.+?\})\s*;\s*(?:var\s|</script>)", re.DOTALL)


def _normalize_handle(raw: str) -> str:
    text = raw.strip()
    if text.startswith(("http://", "https://")):
        parsed = urlparse(text)
        host = parsed.netloc.lower()
        p = parsed.path.strip("/")
        if host in ("youtu.be", "www.youtu.be") and p:
            vid = p.split("/", 1)[0]
            return f"watch?v={vid}"
        if p == "watch":
            qs = dict(parse_qsl(parsed.query))
            vid = qs.get("v", "").strip()
            return f"watch?v={vid}" if vid else ""
        if p.startswith("live/"):
            vid = p.split("/", 2)[1].strip()
            return f"watch?v={vid}" if vid else ""
        if p.endswith("/live"):
            p = p[:-5].strip("/")
        return p
    return text.strip("/")


def _channel_live_url(handle: str) -> str:
    if handle.startswith("watch?"):
        return f"https://www.youtube.com/{handle}"
    if handle.startswith(("channel/", "c/", "user/", "@")):
        return f"https://www.youtube.com/{handle}/live"
    return f"https://www.youtube.com/@{handle}/live"


def _make_cpn() -> str:
    alphabet = string.ascii_letters + string.digits + "_-"
    return "".join(random.choice(alphabet) for _ in range(16))


def _with_params(base_url: str, extra: dict[str, Any]) -> str:
    parsed = urlparse(base_url)
    qs = dict(parse_qsl(parsed.query, keep_blank_values=True))
    for k, v in extra.items():
        qs[str(k)] = str(v)
    return urlunparse(parsed._replace(query=urlencode(qs)))


class YouTubeProvider(PlatformProvider):
    """
    YouTube Gaming / Espor Drop sağlayıcısı.
    YouTube'un merkezi bir drop listesi olmadığı için kullanıcının eklediği resmi
    espor/oyun kanallarını (`@valorantesports`, `@BrawlStarsEsports` vb.) takip eder;
    yayın açıldığında video indirmeden `api/stats/playback` ve `api/stats/watchtime`
    sinyalleriyle (ve HLS manifest HEAD yoklamasıyla) bağlı hesap üzerinden izler.
    """

    name = "youtube"
    display_name = "YouTube"
    accent_color = "#FF0033"
    supports_public_campaigns = True
    capabilities = ["watchtime_ping", "hls_head", "watchlist", "browser_login", "token_login"]
    tier = "watchlist"
    tagline = "YouTube espor/oyun kanalları takip listesi — yayın açılınca sıfır video izler."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_channels: dict[str, LiveChannel] = {}
        self._cpn: str = ""
        self._watchtime_url: str | None = None
        self._started_mono: float = 0.0
        self._last_et: int = 0
        self._last_live_check: float = 0.0

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "cookie_header", "label": "YouTube Cookie Başlığı", "placeholder": "youtube.com Cookie başlığı (SID/SAPISID/SSID içeren)"},
            ],
            "steps": [
                "Önce YouTube Ayarlar → Bağlı Uygulamalar bölümünden oyun hesabınızı (Riot, Supercell, PUBG vb.) bağlayın.",
                "Ayarlar'da veya .env dosyasında (SDM_YOUTUBE_WATCH_CHANNELS) takip edilecek kanalları ekleyin (örn. @valorantesports).",
                "Önemli: Google güvenlik politikası gereği gömülü tarayıcı girişini engelleyebilir; Chrome/Firefox eklentisiyle tek tıkla aktarım önerilir.",
                "Ödüller YouTube tarafından bağlı oyun hesabınıza otomatik gönderilir (claim gerekmez).",
            ],
            "cookie_domains": ["youtube.com"],
            "login_url": "https://www.youtube.com/account_sharing",
        }

    def _cookie_header(self) -> str:
        raw = str(self.session_data.get("cookie_header") or "").strip()
        if raw:
            return raw
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list):
            return "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name") and c.get("value") is not None)
        return ""

    def _headers(self, *, authenticated: bool = False) -> dict[str, str]:
        hdr = {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.youtube.com/",
        }
        if authenticated:
            ck = self._cookie_header()
            if ck:
                hdr["Cookie"] = ck
        return hdr

    def get_watch_mode_label(self) -> str:
        return "Watchtime Ping (Sıfır Video)"

    def get_watch_interval_seconds(self) -> int:
        return 40

    def has_saved_credentials(self) -> bool:
        return bool(self._cookie_header())

    async def validate_session(self) -> PlatformAccount:
        ck = self._cookie_header()
        if not ck:
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        has_auth = any(k in ck for k in ("SAPISID=", "SID=", "__Secure-3PAPISID=", "__Secure-3PSID="))
        if not has_auth:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="YouTube oturum çerezleri (SID/SAPISID) bulunamadı.",
            )
            return self.account
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            username="YouTube Hesabı (Çerez)",
            display_name="YouTube Hesabı",
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        ck = str(payload.get("cookie_header") or payload.get("token") or "").strip()
        cookies = payload.get("cookies") if isinstance(payload.get("cookies"), list) and payload["cookies"] else None
        if cookies and not ck:
            ck = "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))
        if not ck:
            raise AuthRequiredError("YouTube çerez başlığı boş.")
        backup = dict(self.session_data)
        self.session_data = {"cookie_header": ck}
        if cookies:
            self.session_data["cookies"] = cookies
        try:
            acc = await self.validate_session()
        except Exception:
            self.session_data = backup
            raise
        if not acc.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(acc.error or "YouTube çerezleri geçersiz.")
        self.persist_session()
        self.log("INFO", "YouTube oturum çerezleri kaydedildi.")
        return acc

    def _parse_player_response(self, html: str) -> dict[str, Any]:
        # String içinde "}; var " olsa bile kırılmaması için JSONDecoder.raw_decode kullan
        marker = "ytInitialPlayerResponse"
        idx = html.find(marker)
        while idx != -1:
            eq = html.find("=", idx + len(marker))
            brace = html.find("{", eq + 1) if eq != -1 else -1
            if brace != -1 and brace - eq < 20:
                try:
                    obj, _ = json.JSONDecoder().raw_decode(html, brace)
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    pass
            idx = html.find(marker, idx + len(marker))
        m = PLAYER_RE.search(html)
        if not m:
            return {}
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return {}

    async def _probe_live(self, handle: str) -> LiveChannel | None:
        url = _channel_live_url(handle)
        resp = await self.http_request(
            "GET",
            url,
            headers=self._headers(authenticated=self.account.authenticated),
            timeout=15.0,
        )
        if resp.status_code != 200 or "consent.youtube.com" in str(resp.url):
            return None
        pr = self._parse_player_response(resp.text)
        vd = pr.get("videoDetails") or {}
        if not vd.get("isLive") or not vd.get("videoId"):
            return None
        tracking = pr.get("playbackTracking") or {}
        pb_url = ((tracking.get("videostatsPlaybackUrl") or {}).get("baseUrl")) or None
        wt_url = ((tracking.get("videostatsWatchtimeUrl") or {}).get("baseUrl")) or None
        hls_url = (pr.get("streamingData") or {}).get("hlsManifestUrl") or None
        vid = str(vd["videoId"])
        author = str(vd.get("author") or handle)
        return LiveChannel(
            platform=self.name,
            id=str(vd.get("channelId") or handle),
            login=handle,
            display_name=author,
            title=str(vd.get("title") or ""),
            game_name=author,
            viewers=int(str(vd.get("viewCount") or "0").replace(",", "") or 0) if str(vd.get("viewCount") or "0").replace(",", "").isdigit() else 0,
            is_live=True,
            drops_enabled=True,
            url=f"https://www.youtube.com/watch?v={vid}",
            stream_id=vid,
            playback_url=str(hls_url) if hls_url else None,
            extra={"playback_ping_url": pb_url, "watchtime_ping_url": wt_url},
        )

    async def fetch_campaigns(self) -> list[DropCampaign]:
        self._cached_channels.clear()
        handles = list(dict.fromkeys(_normalize_handle(h) for h in self.config.youtube_watch_channels if _normalize_handle(h)))
        campaigns: list[DropCampaign] = []
        for handle in handles[:15]:
            try:
                ch = await self._probe_live(handle)
            except Exception:
                ch = None
            is_live = ch is not None
            if ch is not None:
                self._cached_channels[handle] = ch
            campaigns.append(
                DropCampaign(
                    id=f"yt-{handle}",
                    platform=self.name,
                    name=ch.title if ch else f"{handle} (Çevrimdışı — yayın bekleniyor)",
                    game_name=ch.display_name if ch else handle,
                    status=CampaignStatus.ACTIVE if is_live else CampaignStatus.UPCOMING,
                    is_account_linked=True,
                    account_link_url="https://www.youtube.com/account_sharing",
                    is_general=False,
                    from_watchlist=True,
                    allowed_channel_logins=[handle],
                    rewards=[
                        DropReward(
                            id=f"rw-yt-{handle}",
                            campaign_id=f"yt-{handle}",
                            platform=self.name,
                            name="Bağlı Hesap Espor Drop'u (otomatik gönderilir)",
                            required_minutes=60,
                            current_minutes=0,
                        )
                    ],
                )
            )
        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        return [self._cached_channels[h] for h in campaign.allowed_channel_logins if h in self._cached_channels]

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        handle = _normalize_handle(login)
        if not handle:
            return None
        return await self._probe_live(handle)

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        fresh = await self._probe_live(channel.login) if not channel.extra.get("watchtime_ping_url") else channel
        if fresh is None:
            return False
        self._current_channel = fresh
        self._cpn = _make_cpn()
        self._watchtime_url = fresh.extra.get("watchtime_ping_url")
        self._started_mono = time.monotonic()
        self._last_et = 0
        self._last_live_check = self._started_mono

        pb_url = fresh.extra.get("playback_ping_url")
        if pb_url:
            ping = _with_params(pb_url, {"cpn": self._cpn, "ver": 2, "ns": "yt", "c": "WEB", "final": 0})
            await self.http_request("GET", ping, headers=self._headers(authenticated=True), check_challenge=False)
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif YouTube kanalı yok."
        now_m = time.monotonic()
        elapsed = int(now_m - self._started_mono)
        if self._watchtime_url and elapsed > self._last_et:
            ping = _with_params(
                self._watchtime_url,
                {
                    "cpn": self._cpn,
                    "ver": 2,
                    "ns": "yt",
                    "c": "WEB",
                    "state": "playing",
                    "muted": 1,
                    "st": self._last_et,
                    "et": elapsed,
                    "cmt": elapsed,
                    "rt": elapsed,
                    "final": 0,
                },
            )
            resp = await self.http_request("GET", ping, headers=self._headers(authenticated=True), check_challenge=False)
            if resp.status_code >= 500:
                return False, f"YouTube watchtime HTTP {resp.status_code}"
            self._last_et = elapsed

        if ch.playback_url:
            h = await self.http_request("HEAD", ch.playback_url, headers={"User-Agent": USER_AGENT}, check_challenge=False)
            if h.status_code == 404:
                return False, "YouTube canlı yayını sona erdi."

        # Yayın sayfası büyüktür (birkaç yüz KB); HLS adresi varsa bitişi yukarıdaki küçük yoklama zaten haber verir
        if (now_m - self._last_live_check) >= (600 if ch.playback_url else 300):
            self._last_live_check = now_m
            check = await self._probe_live(ch.login)
            if check is None:
                return False, f"{ch.display_name} yayını kapandı."
        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None
        self._watchtime_url = None
        self._cpn = ""

    async def refresh_progress(
        self, campaigns: list[DropCampaign], channel: LiveChannel | None = None
    ) -> tuple[bool, dict[str, int]]:
        return False, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return True, "YouTube espor ödülleri bağlı oyun hesabınıza otomatik gönderilir."
