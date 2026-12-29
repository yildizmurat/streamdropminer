from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    iso_now,
)
from .base import NEVER, AuthRequiredError, PlatformProvider, ProviderError

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def _normalize_room_id(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if "://" in text:
        parts = [p for p in urlparse(text).path.split("/") if p]
        for p in reversed(parts):
            if p.isdigit():
                return p
    m = re.search(r"(\d{1,12})", text)
    return m.group(1) if m else ""


class BilibiliProvider(PlatformProvider):
    """
    Bilibili Live (live.bilibili.com) sağlayıcısı.
    - `api.bilibili.com/x/web-interface/nav` ile `SESSDATA` oturum doğrulaması.
    - `api.live.bilibili.com/room/v1/Room/get_info` ile canlı oda kontrolü.
    - `api.live.bilibili.com/room/v1/Room/playUrl?platform=h5&qn=80` ile en düşük
      kalite HLS oynatma listesine sıfır-video HTTP HEAD yoklaması.
    """

    name = "bilibili"
    display_name = "Bilibili Live"
    accent_color = "#00A1D6"
    supports_public_campaigns = True
    capabilities = ["hls_head", "public_campaigns", "watchlist", "browser_login", "token_login", "lowest_quality"]
    video_headers = {"User-Agent": USER_AGENT, "Referer": "https://live.bilibili.com/"}
    tier = "watchlist"
    tagline = "Bilibili Live (Genshin/HSR/Valorant etkinlikleri) — oda takip listesi + HLS HEAD."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_channels: dict[str, LiveChannel] = {}
        self._last_check_at: float = 0.0
        self._last_hls_at: float = NEVER

    def get_site_url(self) -> str | None:
        return "https://live.bilibili.com/"

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "sessdata", "label": "SESSDATA", "placeholder": "bilibili.com SESSDATA çerez değeri"},
                {"name": "bili_jct", "label": "bili_jct (isteğe bağlı)", "placeholder": "bili_jct çerez değeri"},
                {"name": "cookie_header", "label": "Cookie Başlığı (isteğe bağlı)", "placeholder": "SESSDATA=...; DedeUserID=..."},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap ile bilibili.com hesabınıza giriş yapın.",
                "Alternatif: Chrome/Firefox eklentisi veya cookies.txt ile aktarın.",
                "Ayarlar'dan takip etmek istediğiniz Bilibili oda numaralarını (örn. 6 veya live.bilibili.com/6) ekleyin.",
            ],
            "cookie_domains": ["bilibili.com", "live.bilibili.com"],
            "login_url": "https://passport.bilibili.com/login",
        }

    def _cookie_header(self) -> str:
        raw = str(self.session_data.get("cookie_header") or "").strip()
        if raw:
            return raw
        parts: list[str] = []
        if self.session_data.get("sessdata"):
            parts.append(f"SESSDATA={self.session_data['sessdata']}")
        if self.session_data.get("bili_jct"):
            parts.append(f"bili_jct={self.session_data['bili_jct']}")
        return "; ".join(parts)

    def _headers(self, *, authenticated: bool = False) -> dict[str, str]:
        hdr = {
            "Accept": "application/json",
            "Referer": "https://live.bilibili.com/",
            "Origin": "https://live.bilibili.com",
            "User-Agent": USER_AGENT,
        }
        if authenticated:
            ck = self._cookie_header()
            if ck:
                hdr["Cookie"] = ck
        return hdr

    def get_watch_mode_label(self) -> str:
        return f"HLS{'' if self.lowest_quality() else ' HEAD'} ({self._video_note()})"

    def get_watch_interval_seconds(self) -> int:
        return 40

    def has_saved_credentials(self) -> bool:
        return bool(self._cookie_header())

    async def validate_session(self) -> PlatformAccount:
        if not self.has_saved_credentials():
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        resp = await self.http_request(
            "GET",
            "https://api.bilibili.com/x/web-interface/nav",
            headers=self._headers(authenticated=True),
            timeout=12.0,
        )
        if resp.status_code != 200:  # oturum geçersizse de 200 döner; burası geçici sunucu sorunudur
            raise ProviderError(f"Bilibili oturumu denetlenemedi (HTTP {resp.status_code}).")
        body = resp.json() if resp.text.strip() else {}
        data = body.get("data") if isinstance(body, dict) else {}
        if body.get("code") == 0 and isinstance(data, dict) and data.get("isLogin"):
            uname = str(data.get("uname") or data.get("mid"))
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=True,
                user_id=str(data.get("mid") or ""),
                username=uname,
                display_name=uname,
                avatar_url=data.get("face") or None,
                last_verified_at=iso_now(),
            )
            return self.account
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=False,
            error="Bilibili SESSDATA çerezi geçersiz veya süresi dolmuş.",
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        sess = str(payload.get("sessdata") or payload.get("SESSDATA") or payload.get("token") or "").strip()
        jct = str(payload.get("bili_jct") or "").strip()
        ck = str(payload.get("cookie_header") or "").strip()
        cookies = payload.get("cookies") if isinstance(payload.get("cookies"), list) else None
        if cookies and not ck:
            ck = "; ".join(f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name"))
        if not (sess or ck):
            raise AuthRequiredError("Bilibili SESSDATA veya çerez başlığı boş.")
        backup = dict(self.session_data)
        self.session_data = {}
        if sess:
            self.session_data["sessdata"] = sess
        if jct:
            self.session_data["bili_jct"] = jct
        if ck:
            self.session_data["cookie_header"] = ck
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
            raise AuthRequiredError(acc.error or "Bilibili girişi doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"Bilibili girişi başarılı: {acc.username}.")
        return acc

    async def _fetch_room(self, room_id: str) -> LiveChannel | None:
        rid = _normalize_room_id(room_id)
        if not rid:
            return None
        resp = await self.http_request(
            "GET",
            f"https://api.live.bilibili.com/room/v1/Room/get_info?room_id={rid}",
            headers=self._headers(),
            timeout=10.0,
        )
        if resp.status_code != 200:
            return None
        body = resp.json()
        if body.get("code") != 0:
            return None
        d = body.get("data") or {}
        if int(d.get("live_status") or 0) != 1:
            return None
        real_id = str(d.get("room_id") or rid)
        return LiveChannel(
            platform=self.name,
            id=real_id,
            login=real_id,
            display_name=f"Oda #{real_id}",
            title=str(d.get("title") or ""),
            game_name=str(d.get("area_name") or d.get("parent_area_name") or "Bilibili Live"),
            viewers=int(d.get("online") or 0),
            is_live=True,
            drops_enabled=True,
            url=f"https://live.bilibili.com/{real_id}",
            avatar_url=d.get("user_cover") or d.get("keyframe") or None,
        )

    async def fetch_campaigns(self) -> list[DropCampaign]:
        self._cached_channels.clear()
        rooms = list(
            dict.fromkeys(_normalize_room_id(r) for r in getattr(self.config, "bilibili_watch_rooms", []) if _normalize_room_id(r))
        )
        sem = asyncio.Semaphore(5)
        campaigns: list[DropCampaign] = []

        async def _probe(rid: str) -> tuple[str, LiveChannel | None]:
            async with sem:
                try:
                    return rid, await self._fetch_room(rid)
                except Exception:
                    return rid, None

        for rid, ch in await asyncio.gather(*[_probe(r) for r in rooms[:20]]):
            if ch is not None:
                self._cached_channels[rid] = ch
                self._cached_channels[ch.id] = ch
                campaigns.append(
                    DropCampaign(
                        id=f"bili-{rid}",
                        platform=self.name,
                        name=ch.title[:80] or ch.display_name,
                        game_name=ch.game_name,
                        image_url=ch.avatar_url,
                        status=CampaignStatus.ACTIVE,
                        is_account_linked=True,
                        account_link_url="https://live.bilibili.com/",
                        is_general=False,
                        from_watchlist=True,
                        allowed_channel_logins=[ch.id],
                        rewards=[
                            DropReward(
                                id=f"bilir-{rid}",
                                campaign_id=f"bili-{rid}",
                                platform=self.name,
                                name="Canlı oda izleme (Bilibili)",
                                required_minutes=60,
                            )
                        ],
                    )
                )
            else:
                campaigns.append(
                    DropCampaign(
                        id=f"bili-{rid}",
                        platform=self.name,
                        name=f"Oda #{rid} (Çevrimdışı)",
                        game_name=f"Bilibili #{rid}",
                        status=CampaignStatus.UPCOMING,
                        is_account_linked=True,
                        is_general=False,
                        allowed_channel_logins=[rid],
                        rewards=[
                            DropReward(
                                id=f"bilir-{rid}",
                                campaign_id=f"bili-{rid}",
                                platform=self.name,
                                name="Yayın açılınca izlenecek",
                                required_minutes=60,
                            )
                        ],
                    )
                )
        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        out: list[LiveChannel] = []
        for lg in campaign.allowed_channel_logins:
            ch = self._cached_channels.get(lg) or await self._fetch_room(lg)
            if ch is not None and ch.is_live:
                out.append(ch)
        return out

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        return await self._fetch_room(login)

    async def _stream_url(self, room_id: str) -> str | None:
        r = await self.http_request(
            "GET",
            f"https://api.live.bilibili.com/room/v1/Room/playUrl?cid={room_id}&qn=80&platform=h5",
            headers=self._headers(authenticated=self.account.authenticated),
            check_challenge=False,
        )
        if r.status_code != 200:
            return None
        durl = (r.json().get("data") or {}).get("durl") or []
        return str(durl[0].get("url") or "") or None if durl else None

    async def _video_source(self, channel: LiveChannel) -> str | None:
        url = await self._stream_url(channel.id)
        return url if url and ".m3u8" in url.split("?", 1)[0] else None  # FLV tek parça akar, bölünerek izlenemez

    async def _hls_head(self, room_id: str) -> None:
        url = await self._stream_url(room_id)
        if not url:
            return
        if ".m3u8" in url.split("?", 1)[0]:
            m = await self.http_request("GET", url, headers={"User-Agent": USER_AGENT, "Referer": "https://live.bilibili.com/"}, check_challenge=False)
            if m.status_code < 400:
                segs = [urljoin(url, ln.strip()) for ln in m.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
                if segs:
                    await self.http_request("HEAD", segs[-1], headers={"User-Agent": USER_AGENT, "Referer": "https://live.bilibili.com/"}, check_challenge=False)
        else:
            await self.http_request("HEAD", url, headers={"User-Agent": USER_AGENT, "Referer": "https://live.bilibili.com/"}, check_challenge=False)

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        detailed = await self._fetch_room(channel.login)
        if detailed is None:
            return False
        self._current_channel = detailed
        self._last_check_at = time.monotonic()
        self._last_hls_at = NEVER
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif Bilibili odası yok."
        now_m = time.monotonic()
        if (now_m - self._last_check_at) >= 80:
            refreshed = await self._fetch_room(ch.id)
            self._last_check_at = now_m
            if refreshed is None:
                return False, f"Bilibili oda #{ch.id} çevrimdışı."
            self._current_channel = refreshed
            ch = refreshed
        if not self.play_video(ch) and (now_m - self._last_hls_at) >= 60:
            self._last_hls_at = now_m
            try:
                await self._hls_head(ch.id)
            except Exception:
                pass
        return True, None

    async def stop_watch(self) -> None:
        self.stop_video()
        self._current_channel = None

    async def refresh_progress(self, campaigns: list[DropCampaign], channel: LiveChannel | None = None) -> tuple[bool, dict[str, int]]:
        return True, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return False, "Bilibili Live etkinlik ödülleri ilgili Bilibili etkinlik sayfasından talep edilir."
