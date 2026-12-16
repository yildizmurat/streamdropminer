from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from urllib.parse import unquote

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
STEAMID_RE = re.compile(r"\b(7656119\d{10})\b")


def _extract_cookie(payload: dict[str, Any], name: str) -> str:
    alt = {"steamLoginSecure": "steam_login_secure", "sessionid": "sessionid"}.get(name, name)
    for key in (name, alt, name.lower()):
        val = str(payload.get(key) or "").strip()
        if val:
            return val
    cookies = payload.get("cookies")
    if isinstance(cookies, list):
        for c in cookies:
            if isinstance(c, dict) and str(c.get("name") or "") == name and c.get("value"):
                return str(c["value"]).strip()
    hdr = str(payload.get("cookie_header") or "")
    for part in hdr.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            if k.strip() == name:
                return v.strip()
    return ""


class SteamProvider(PlatformProvider):
    """
    Steam Broadcast (SteamTV / Etkinlik Yayınları) sağlayıcısı.
    - Steam Next Fest, Steam Ödülleri, The Game Awards, Dota 2 / CS2 gibi resmi
      etkinlik yayınlarını video indirmeden `getbroadcastmpd` + `heartbeat` +
      HLS HEAD ile izleyerek çıkartma / avatar çerçevesi drop'larını kazandırır.
    - Takip edilecek SteamID64 listesi Ayarlar veya `.env` (`SDM_STEAM_WATCH_IDS`) ile
      eklenebilir; ayrıca güncel trend Steam yayınları da keşfedilir.
    """

    name = "steam"
    display_name = "Steam Yayın"
    accent_color = "#66C0F4"
    supports_public_campaigns = True
    capabilities = ["broadcast_heartbeat", "hls_head", "public_campaigns", "browser_login", "token_login"]
    tier = "watchlist"
    tagline = "Steam etkinlik yayınları (Next Fest, Ödüller vb.) — otomatik envanter drop'u."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._broadcast_id: str = "0"
        self._viewer_token: str = "0"
        self._heartbeat_interval: int = 30
        self._last_mpd_at: float = 0.0
        self._cached_channels: dict[str, LiveChannel] = {}

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "steam_login_secure", "label": "steamLoginSecure", "placeholder": "steamcommunity.com steamLoginSecure çerezi"},
                {"name": "sessionid", "label": "sessionid", "placeholder": "steamcommunity.com sessionid çerezi"},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap'a tıklayıp Steam hesabınıza giriş yapın.",
                "Ekransız cihazda Chrome/Firefox eklentisinden tek tıkla gönderebilirsiniz.",
                "Manuel: steamcommunity.com → F12 → Application → Cookies → steamLoginSecure ve sessionid değerlerini kopyalayın.",
                "Steam etkinlik drop'ları ~10-15 dk izleme sonunda Steam Envanterinize otomatik düşer (claim gerekmez).",
            ],
            "cookie_domains": ["steamcommunity.com"],
            "login_url": "https://steamcommunity.com/login/home/",
        }

    def _cookie_header(self) -> str:
        raw = str(self.session_data.get("cookie_header") or "").strip()
        if raw:
            return raw
        sec = _extract_cookie(self.session_data, "steamLoginSecure")
        sid = _extract_cookie(self.session_data, "sessionid")
        parts: list[str] = []
        if sec:
            parts.append(f"steamLoginSecure={sec}")
        if sid:
            parts.append(f"sessionid={sid}")
        return "; ".join(parts)

    def _headers(self, *, authenticated: bool = False) -> dict[str, str]:
        hdr = {"User-Agent": USER_AGENT, "Referer": "https://steamcommunity.com/"}
        if authenticated:
            ck = self._cookie_header()
            if ck:
                hdr["Cookie"] = ck
        return hdr

    def get_watch_mode_label(self) -> str:
        return "MPD Heartbeat + HLS HEAD"

    def get_watch_interval_seconds(self) -> int:
        return max(20, min(self._heartbeat_interval, 60))

    def has_saved_credentials(self) -> bool:
        return bool(_extract_cookie(self.session_data, "steamLoginSecure"))

    async def validate_session(self) -> PlatformAccount:
        sec = _extract_cookie(self.session_data, "steamLoginSecure")
        if not sec:
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        decoded = unquote(sec)
        m = STEAMID_RE.search(decoded)
        steam_id = m.group(1) if m else None
        if not steam_id:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="steamLoginSecure çerezi geçerli bir SteamID64 içermiyor.",
            )
            return self.account
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=steam_id,
            username=f"Steam ({steam_id})",
            display_name=f"Steam ({steam_id[-6:]})",
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        sec = _extract_cookie(payload, "steamLoginSecure")
        sid = _extract_cookie(payload, "sessionid")
        if not sec:
            raise AuthRequiredError("Steam için steamLoginSecure çerezi gereklidir.")
        backup = dict(self.session_data)
        self.session_data = {"steam_login_secure": sec, "sessionid": sid}
        parts = [f"steamLoginSecure={sec}"]
        if sid:
            parts.append(f"sessionid={sid}")
        self.session_data["cookie_header"] = "; ".join(parts)
        try:
            acc = await self.validate_session()
        except Exception:
            self.session_data = backup
            raise
        if not acc.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(acc.error or "Steam oturumu doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"Steam oturumu kaydedildi (SteamID64: {acc.user_id}).")
        return acc

    async def _get_mpd(self, steam_id: str, broadcast_id: str = "0", viewer_token: str = "0") -> dict[str, Any]:
        url = (
            "https://steamcommunity.com/broadcast/getbroadcastmpd/"
            f"?steamid={steam_id}&broadcastid={broadcast_id}&viewertoken={viewer_token}&l=turkish"
        )
        resp = await self.http_request("GET", url, headers=self._headers(authenticated=self.account.authenticated))
        if resp.status_code != 200:
            return {}
        return resp.json() if resp.text.strip().startswith("{") else {}

    async def fetch_campaigns(self) -> list[DropCampaign]:
        campaigns: list[DropCampaign] = []
        self._cached_channels.clear()

        # 1) Kullanıcının takip listesindeki Steam etkinlik yayıncıları
        watch_ids: list[str] = []
        for raw in self.config.steam_watch_ids:
            m = STEAMID_RE.search(str(raw))
            if m and m.group(1) not in watch_ids:
                watch_ids.append(m.group(1))

        for sid in watch_ids:
            mpd = await self._get_mpd(sid)
            is_live = mpd.get("success") == "ready" and bool(mpd.get("broadcastid"))
            if is_live:
                ch = LiveChannel(
                    platform=self.name,
                    id=sid,
                    login=sid,
                    display_name=f"Steam #{sid[-6:]}",
                    title=str(mpd.get("title") or "Steam Etkinlik Yayını"),
                    game_name="Steam Etkinlik",
                    viewers=int(mpd.get("num_viewers") or 0),
                    is_live=True,
                    url=f"https://steamcommunity.com/broadcast/watch/{sid}",
                    stream_id=str(mpd.get("broadcastid") or ""),
                    playback_url=str(mpd.get("hls_url") or "") or None,
                )
                self._cached_channels[sid] = ch
            campaigns.append(
                DropCampaign(
                    id=f"steam-watch-{sid}",
                    platform=self.name,
                    name=str(mpd.get("title") or f"Takip Edilen Steam Yayını ({sid})"),
                    game_name="Steam Etkinlik (Takip)",
                    status=CampaignStatus.ACTIVE if is_live else CampaignStatus.UPCOMING,
                    is_account_linked=True,
                    is_general=False,
                    allowed_channel_logins=[sid],
                    rewards=[
                        DropReward(
                            id=f"rw-steam-{sid}",
                            campaign_id=f"steam-watch-{sid}",
                            platform=self.name,
                            name="Otomatik Steam Etkinlik Drop'u (~15 dk)",
                            required_minutes=15,
                            current_minutes=0,
                        )
                    ],
                )
            )

        # 2) Trend Steam yayınlarını keşfet (en üstteki 6 canlı yayın)
        try:
            dir_resp = await self.http_request(
                "GET",
                "https://steamcommunity.com/apps/allcontenthome/?p=1&numperpage=12&appHubSubSection=13&browsefilter=trend",
                headers=self._headers(),
            )
            if dir_resp.status_code == 200:
                found_ids = [
                    sid
                    for sid in dict.fromkeys(re.findall(r"/broadcast/watch/(\d{17})", dir_resp.text))
                    if sid not in watch_ids
                ][:6]
                sem = asyncio.Semaphore(4)

                async def _load_trend(sid: str) -> None:
                    async with sem:
                        mpd = await self._get_mpd(sid)
                        if mpd.get("success") != "ready" or not mpd.get("broadcastid"):
                            return
                        title = str(mpd.get("title") or f"Steam Yayını {sid[-6:]}")
                        self._cached_channels[sid] = LiveChannel(
                            platform=self.name,
                            id=sid,
                            login=sid,
                            display_name=title[:32],
                            title=title,
                            game_name="Steam Broadcast",
                            viewers=int(mpd.get("num_viewers") or 0),
                            is_live=True,
                            url=f"https://steamcommunity.com/broadcast/watch/{sid}",
                            stream_id=str(mpd.get("broadcastid") or ""),
                            playback_url=str(mpd.get("hls_url") or "") or None,
                        )
                        campaigns.append(
                            DropCampaign(
                                id=f"steam-live-{sid}",
                                platform=self.name,
                                name=title,
                                game_name="Steam Broadcast (Trend)",
                                status=CampaignStatus.ACTIVE,
                                is_account_linked=True,
                                is_general=False,
                                allowed_channel_logins=[sid],
                                rewards=[
                                    DropReward(
                                        id=f"rw-steam-{sid}",
                                        campaign_id=f"steam-live-{sid}",
                                        platform=self.name,
                                        name="Steam Yayın İzleme (drop varsa otomatik düşer)",
                                        required_minutes=15,
                                        current_minutes=0,
                                    )
                                ],
                            )
                        )

                await asyncio.gather(*[_load_trend(sid) for sid in found_ids])
        except Exception:
            pass

        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        out: list[LiveChannel] = []
        for sid in campaign.allowed_channel_logins:
            if sid in self._cached_channels:
                out.append(self._cached_channels[sid])
        return out

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        m = STEAMID_RE.search(login.strip())
        if not m:
            return None
        sid = m.group(1)
        mpd = await self._get_mpd(sid)
        if mpd.get("success") != "ready" or not mpd.get("broadcastid"):
            return None
        title = str(mpd.get("title") or f"Steam {sid[-6:]}")
        return LiveChannel(
            platform=self.name,
            id=sid,
            login=sid,
            display_name=title[:32],
            title=title,
            game_name="Steam Broadcast",
            viewers=int(mpd.get("num_viewers") or 0),
            is_live=True,
            url=f"https://steamcommunity.com/broadcast/watch/{sid}",
            stream_id=str(mpd.get("broadcastid") or ""),
            playback_url=str(mpd.get("hls_url") or "") or None,
        )

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        mpd = await self._get_mpd(channel.id)
        if mpd.get("success") != "ready" or not mpd.get("broadcastid"):
            return False
        self._broadcast_id = str(mpd.get("broadcastid"))
        self._viewer_token = str(mpd.get("viewertoken") or "0")
        self._heartbeat_interval = int(mpd.get("heartbeat_interval") or 30)
        self._current_channel = channel.model_copy(
            update={"stream_id": self._broadcast_id, "playback_url": str(mpd.get("hls_url") or "") or None}
        )
        self._last_mpd_at = time.monotonic()
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif Steam yayını yok."
        now_m = time.monotonic()
        if (now_m - self._last_mpd_at) >= 120:
            mpd = await self._get_mpd(ch.id, self._broadcast_id, self._viewer_token)
            self._last_mpd_at = now_m
            if mpd.get("success") != "ready":
                return False, "Steam yayını sona erdi."
            if mpd.get("viewertoken"):
                self._viewer_token = str(mpd["viewertoken"])

        resp = await self.http_request(
            "POST",
            "https://steamcommunity.com/broadcast/heartbeat/",
            headers=self._headers(authenticated=True),
            data={
                "steamid": ch.id,
                "broadcastid": self._broadcast_id,
                "viewertoken": self._viewer_token,
                "sessionid": _extract_cookie(self.session_data, "sessionid"),
            },
            check_challenge=False,
        )
        if resp.status_code == 400:
            mpd = await self._get_mpd(ch.id)
            if mpd.get("success") != "ready" or not mpd.get("broadcastid"):
                return False, "Steam yayını kapandı veya viewer token reddedildi."
            self._broadcast_id = str(mpd["broadcastid"])
            self._viewer_token = str(mpd.get("viewertoken") or "0")
            self._last_mpd_at = now_m
            return True, None
        if resp.status_code >= 500:
            return False, f"Steam heartbeat HTTP {resp.status_code}"
        if ch.playback_url:
            await self.http_request("HEAD", ch.playback_url, headers={"User-Agent": USER_AGENT}, check_challenge=False)
        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None
        self._broadcast_id = "0"
        self._viewer_token = "0"

    async def refresh_progress(
        self, campaigns: list[DropCampaign], channel: LiveChannel | None = None
    ) -> tuple[bool, dict[str, int]]:
        return False, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return True, "Steam etkinlik drop'ları otomatik olarak Steam Envanterinize eklenir."
