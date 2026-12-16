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
from .base import AuthRequiredError, PlatformProvider

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_BLOG_URL_RE = re.compile(r'"blogUrl"\s*:\s*"([a-zA-Z0-9_\-]+)"')


def _normalize_slug(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if "://" in text:
        parts = [p for p in urlparse(text).path.split("/") if p]
        return parts[0] if parts else ""
    return text.lstrip("@").strip("/")


class VkVideoProvider(PlatformProvider):
    """
    VK Video Live (eski VK Play Live — live.vkvideo.ru) sağlayıcısı.
    - `api.live.vkvideo.ru/v1/blog/{slug}/public_video_stream` üzerinden gerçek canlı
      yayın durumu ve HLS oynatma listesini alır.
    - Ana sayfadaki başlığında `drops` / `дропс` geçen yayınları ve kullanıcının
      `vkvideo_watch_channels` takip listesini izler.
    - Video indirmeden en düşük kalite HLS parçasına HTTP HEAD gönderir.
    """

    name = "vkvideo"
    display_name = "VK Video Live"
    accent_color = "#FF4400"
    supports_public_campaigns = True
    capabilities = ["hls_head", "public_campaigns", "browser_login", "token_login"]
    tier = "drops_live"
    tagline = "VK Video Live (Rust/Warface/WoT drops) — canlı yayın keşfi + HLS HEAD."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_channels: dict[str, LiveChannel] = {}
        self._last_check_at: float = 0.0
        self._last_hls_at: float = 0.0

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "token", "label": "Access Token (isteğe bağlı)", "placeholder": "Bearer token veya boş bırakın"},
                {"name": "cookie_header", "label": "Cookie Başlığı", "placeholder": "live.vkvideo.ru Cookie başlığı"},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap ile live.vkvideo.ru hesabınıza giriş yapın.",
                "Alternatif olarak Chrome/Firefox eklentisi veya cookies.txt ile aktarın.",
                "Ayarlar'dan takip etmek istediğiniz kanal adlarını ekleyebilirsiniz (başlığında Drops geçen ana sayfa yayınları da taranır).",
            ],
            "cookie_domains": ["live.vkvideo.ru", "vkvideo.ru"],
            "login_url": "https://live.vkvideo.ru/",
        }

    def _cookie_header(self) -> str:
        raw = str(self.session_data.get("cookie_header") or "").strip()
        if raw:
            return raw
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list):
            return "; ".join(f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name"))
        return ""

    def _token(self) -> str:
        tok = str(self.session_data.get("token") or self.session_data.get("access_token") or "").strip()
        return tok[7:].strip() if tok.lower().startswith("bearer ") else tok

    def _headers(self, *, authenticated: bool = False) -> dict[str, str]:
        hdr = {
            "Accept": "application/json",
            "Origin": "https://live.vkvideo.ru",
            "Referer": "https://live.vkvideo.ru/",
            "User-Agent": USER_AGENT,
        }
        if authenticated:
            ck = self._cookie_header()
            if ck:
                hdr["Cookie"] = ck
            tok = self._token()
            if tok:
                hdr["Authorization"] = f"Bearer {tok}"
        return hdr

    def get_watch_mode_label(self) -> str:
        return "HLS HEAD (Sıfır Video)"

    def get_watch_interval_seconds(self) -> int:
        return 35

    def has_saved_credentials(self) -> bool:
        return bool(self._token() or self._cookie_header())

    async def validate_session(self) -> PlatformAccount:
        if not self.has_saved_credentials():
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        resp = await self.http_request(
            "GET",
            "https://api.live.vkvideo.ru/v1/user/current",
            headers=self._headers(authenticated=True),
            timeout=12.0,
        )
        if resp.status_code == 401:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="VK Video Live oturumu geçersiz veya süresi dolmuş (HTTP 401).",
            )
            return self.account
        if resp.status_code == 200:
            data = resp.json() if resp.text.strip() else {}
            if isinstance(data, dict) and (data.get("id") or data.get("nick") or data.get("displayName")):
                uname = str(data.get("displayName") or data.get("nick") or data.get("id"))
                self.account = PlatformAccount(
                    platform=self.name,
                    authenticated=True,
                    user_id=str(data.get("id") or ""),
                    username=uname,
                    display_name=uname,
                    avatar_url=data.get("avatarUrl") or None,
                    last_verified_at=iso_now(),
                )
                return self.account
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=False,
            error=f"VK Video Live kullanıcı doğrulanamadı (HTTP {resp.status_code}).",
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        tok = str(payload.get("token") or payload.get("access_token") or "").strip()
        ck = str(payload.get("cookie_header") or "").strip()
        cookies = payload.get("cookies") if isinstance(payload.get("cookies"), list) else None
        if cookies and not ck:
            ck = "; ".join(f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name"))
        if not (tok or ck):
            raise AuthRequiredError("VK Video Live token veya çerez başlığı boş.")
        backup = dict(self.session_data)
        self.session_data = {}
        if tok:
            self.session_data["token"] = tok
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
            raise AuthRequiredError(acc.error or "VK Video Live girişi doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"VK Video Live girişi başarılı: {acc.username}.")
        return acc

    def _parse_stream(self, slug: str, raw: dict[str, Any]) -> LiveChannel | None:
        if not isinstance(raw, dict) or not raw.get("isOnline"):
            return None
        user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        cat = raw.get("category") if isinstance(raw.get("category"), dict) else {}
        count = raw.get("count") if isinstance(raw.get("count"), dict) else {}
        hls_url: str | None = None
        for d in raw.get("data") or []:
            if not isinstance(d, dict):
                continue
            for pu in d.get("playerUrls") or []:
                if not isinstance(pu, dict):
                    continue
                ptype = str(pu.get("type") or "")
                url = str(pu.get("url") or "").strip()
                if url and ptype in ("live_playback_hls", "live_ondemand_hls", "hls"):
                    hls_url = url
                    break
            if hls_url:
                break
        return LiveChannel(
            platform=self.name,
            id=str(user.get("id") or slug),
            login=slug,
            display_name=str(user.get("displayName") or user.get("nick") or slug),
            title=str(raw.get("title") or ""),
            game_name=str(cat.get("title") or "VK Video Live"),
            game_id=str(cat["id"]) if cat.get("id") is not None else None,
            viewers=int(count.get("viewers") or 0),
            is_live=True,
            drops_enabled=("drop" in str(raw.get("title") or "").lower() or "дроп" in str(raw.get("title") or "").lower()),
            url=f"https://live.vkvideo.ru/{slug}",
            avatar_url=user.get("avatarUrl") or None,
            stream_id=str(raw.get("id") or ""),
            playback_url=hls_url,
        )

    async def _fetch_blog_stream(self, slug: str) -> LiveChannel | None:
        clean = _normalize_slug(slug)
        if not clean:
            return None
        resp = await self.http_request(
            "GET",
            f"https://api.live.vkvideo.ru/v1/blog/{clean}/public_video_stream",
            headers=self._headers(),
            timeout=10.0,
        )
        if resp.status_code != 200:
            return None
        return self._parse_stream(clean, resp.json())

    async def fetch_campaigns(self) -> list[DropCampaign]:
        self._cached_channels.clear()
        watch_slugs = list(
            dict.fromkeys(_normalize_slug(s) for s in getattr(self.config, "vkvideo_watch_channels", []) if _normalize_slug(s))
        )
        watch_set = {s.lower() for s in watch_slugs}
        discovered: list[str] = []
        try:
            home = await self.http_request("GET", "https://live.vkvideo.ru/", headers={"User-Agent": USER_AGENT}, timeout=12.0)
            if home.status_code == 200:
                discovered = list(dict.fromkeys(_BLOG_URL_RE.findall(home.text)))[:16]
        except Exception:
            discovered = []

        all_slugs = list(dict.fromkeys([*watch_slugs, *discovered]))[:24]
        sem = asyncio.Semaphore(5)
        results: dict[str, LiveChannel | None] = {}

        async def _probe(s: str) -> None:
            async with sem:
                try:
                    results[s] = await self._fetch_blog_stream(s)
                except Exception:
                    results[s] = None

        await asyncio.gather(*[_probe(s) for s in all_slugs])
        campaigns: list[DropCampaign] = []
        for s in all_slugs:
            ch = results.get(s)
            in_watch = s.lower() in watch_set
            if ch is not None:
                self._cached_channels[s.lower()] = ch
                if not in_watch and not ch.drops_enabled:
                    continue
                campaigns.append(
                    DropCampaign(
                        id=f"vk-{s.lower()}",
                        platform=self.name,
                        name=ch.title[:80] or ch.display_name,
                        game_name=ch.game_name or ch.display_name,
                        image_url=ch.avatar_url,
                        status=CampaignStatus.ACTIVE,
                        is_account_linked=True,
                        account_link_url="https://live.vkvideo.ru/app/drops",
                        is_general=False,
                        allowed_channel_logins=[s.lower()],
                        rewards=[
                            DropReward(
                                id=f"vkr-{s.lower()}",
                                campaign_id=f"vk-{s.lower()}",
                                platform=self.name,
                                name="Canlı yayın izleme (VK Drops)",
                                required_minutes=60,
                            )
                        ],
                    )
                )
            elif in_watch:
                campaigns.append(
                    DropCampaign(
                        id=f"vk-{s.lower()}",
                        platform=self.name,
                        name=f"{s} (Çevrimdışı)",
                        game_name=s,
                        status=CampaignStatus.UPCOMING,
                        is_account_linked=True,
                        account_link_url="https://live.vkvideo.ru/app/drops",
                        is_general=False,
                        allowed_channel_logins=[s.lower()],
                        rewards=[
                            DropReward(
                                id=f"vkr-{s.lower()}",
                                campaign_id=f"vk-{s.lower()}",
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
            ch = self._cached_channels.get(lg.lower()) or await self._fetch_blog_stream(lg)
            if ch is not None and ch.is_live:
                out.append(ch)
        return out

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        return await self._fetch_blog_stream(login)

    async def _hls_head(self, channel: LiveChannel) -> None:
        if not channel.playback_url:
            return
        m = await self.http_request("GET", channel.playback_url, headers={"User-Agent": USER_AGENT}, check_challenge=False)
        if m.status_code >= 400:
            return
        lines = [urljoin(channel.playback_url, ln.strip()) for ln in m.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            return
        target = lines[-1]
        if ".m3u8" in target.split("?", 1)[0]:
            v = await self.http_request("GET", target, headers={"User-Agent": USER_AGENT}, check_challenge=False)
            if v.status_code < 400:
                segs = [urljoin(target, ln.strip()) for ln in v.text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
                if segs:
                    await self.http_request("HEAD", segs[-1], headers={"User-Agent": USER_AGENT}, check_challenge=False)
        else:
            await self.http_request("HEAD", target, headers={"User-Agent": USER_AGENT}, check_challenge=False)

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        detailed = await self._fetch_blog_stream(channel.login)
        if detailed is None:
            return False
        self._current_channel = detailed
        self._last_check_at = time.monotonic()
        self._last_hls_at = 0.0
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif VK Video Live kanalı yok."
        now_m = time.monotonic()
        if (now_m - self._last_check_at) >= 75:
            refreshed = await self._fetch_blog_stream(ch.login)
            self._last_check_at = now_m
            if refreshed is None:
                return False, f"{ch.display_name} yayını sona erdi."
            self._current_channel = refreshed
            ch = refreshed
        if (now_m - self._last_hls_at) >= 55:
            self._last_hls_at = now_m
            try:
                await self._hls_head(ch)
            except Exception:
                pass
        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None

    async def refresh_progress(self, campaigns: list[DropCampaign], channel: LiveChannel | None = None) -> tuple[bool, dict[str, int]]:
        return True, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return False, "VK Video Live ödülleri https://live.vkvideo.ru/app/drops sayfasından alınır."
