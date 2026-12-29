from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from urllib.parse import urlparse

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


class DouyuProvider(PlatformProvider):
    """
    Douyu (douyu.com) sağlayıcısı.
    - Resmi açık JSON uç noktası `open.douyucdn.cn/api/RoomApi/room/{id}` ile canlı
      oda durumu (`room_status == "1"`), kategori ve izleyici sayısını alır.
    - Kullanıcının `douyu_watch_rooms` takip listesini izler ve düşük kotalı yoklama yapar.
    """

    name = "douyu"
    display_name = "Douyu"
    accent_color = "#FF7700"
    supports_public_campaigns = True
    capabilities = ["public_campaigns", "watchlist", "browser_login", "token_login"]
    tier = "watchlist"
    tagline = "Douyu (LoL/Genshin/PUBG/CS2 etkinlikleri) — açık RoomApi oda takip listesi."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_channels: dict[str, LiveChannel] = {}
        self._last_check_at: float = 0.0

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "cookie_header", "label": "Douyu Cookie Başlığı", "placeholder": "acf_auth=...; acf_uid=..."},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap ile douyu.com hesabınıza giriş yapın (veya eklenti / cookies.txt ile aktarın).",
                "Ayarlar'dan takip etmek istediğiniz Douyu oda numaralarını (örn. 138243) ekleyin.",
            ],
            "cookie_domains": ["douyu.com", "www.douyu.com"],
            "login_url": "https://www.douyu.com/",
        }

    def _cookie_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list):
            for c in cookies:
                if isinstance(c, dict) and c.get("name"):
                    out[str(c["name"])] = str(c.get("value") or "")
        hdr = str(self.session_data.get("cookie_header") or "")
        for part in hdr.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k.strip():
                    out[k.strip()] = v.strip()
        return out

    def get_watch_mode_label(self) -> str:
        return "Canlı Yoklama (Sıfır Video)"

    def get_watch_interval_seconds(self) -> int:
        return 45

    def has_saved_credentials(self) -> bool:
        cm = self._cookie_map()
        return bool(cm.get("acf_auth") or cm.get("acf_uid") or cm.get("acf_username"))

    async def validate_session(self) -> PlatformAccount:
        cm = self._cookie_map()
        if not (cm.get("acf_auth") or cm.get("acf_uid") or cm.get("acf_username")):
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Douyu oturum çerezleri (acf_auth / acf_uid) bulunamadı." if cm else None,
            )
            return self.account
        uname = cm.get("acf_nickname") or cm.get("acf_username") or cm.get("acf_uid") or "Douyu"
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=cm.get("acf_uid") or "",
            username=uname,
            display_name=uname,
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        ck = str(payload.get("cookie_header") or payload.get("token") or "").strip()
        cookies = payload.get("cookies") if isinstance(payload.get("cookies"), list) else None
        if cookies and not ck:
            ck = "; ".join(f"{c['name']}={c['value']}" for c in cookies if isinstance(c, dict) and c.get("name"))
        if not ck:
            raise AuthRequiredError("Douyu çerez başlığı boş.")
        backup = dict(self.session_data)
        self.session_data = {"cookie_header": ck}
        if cookies:
            self.session_data["cookies"] = cookies
        acc = await self.validate_session()
        if not acc.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(acc.error or "Douyu çerezleri doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"Douyu oturum çerezleri kaydedildi ({acc.username}).")
        return acc

    async def _fetch_room(self, room_id: str) -> LiveChannel | None:
        rid = _normalize_room_id(room_id)
        if not rid:
            return None
        resp = await self.http_request(
            "GET",
            f"https://open.douyucdn.cn/api/RoomApi/room/{rid}",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=10.0,
        )
        if resp.status_code != 200:
            return None
        body = resp.json()
        if body.get("error") != 0:
            return None
        d = body.get("data") or {}
        if str(d.get("room_status") or "") != "1":
            return None
        real_id = str(d.get("room_id") or rid)
        return LiveChannel(
            platform=self.name,
            id=real_id,
            login=real_id,
            display_name=str(d.get("owner_name") or f"Oda #{real_id}"),
            title=str(d.get("room_name") or ""),
            game_name=str(d.get("cate_name") or "Douyu"),
            viewers=int(d.get("online") or d.get("hn") or 0),
            is_live=True,
            drops_enabled=True,
            url=f"https://www.douyu.com/{real_id}",
            avatar_url=d.get("avatar") or d.get("room_thumb") or None,
        )

    async def fetch_campaigns(self) -> list[DropCampaign]:
        self._cached_channels.clear()
        rooms = list(
            dict.fromkeys(_normalize_room_id(r) for r in getattr(self.config, "douyu_watch_rooms", []) if _normalize_room_id(r))
        )
        sem = asyncio.Semaphore(5)

        async def _probe(rid: str) -> tuple[str, LiveChannel | None]:
            async with sem:
                try:
                    return rid, await self._fetch_room(rid)
                except Exception:
                    return rid, None

        campaigns: list[DropCampaign] = []
        for rid, ch in await asyncio.gather(*[_probe(r) for r in rooms[:20]]):
            if ch is not None:
                self._cached_channels[ch.id] = ch
                campaigns.append(
                    DropCampaign(
                        id=f"douyu-{rid}",
                        platform=self.name,
                        name=ch.title[:80] or ch.display_name,
                        game_name=ch.game_name,
                        image_url=ch.avatar_url,
                        status=CampaignStatus.ACTIVE,
                        is_account_linked=True,
                        account_link_url=ch.url,
                        is_general=False,
                        from_watchlist=True,
                        allowed_channel_logins=[ch.id],  # kısa oda numarası gerçek kimlikten farklı olabilir
                        rewards=[
                            DropReward(
                                id=f"douyur-{rid}",
                                campaign_id=f"douyu-{rid}",
                                platform=self.name,
                                name="Canlı oda izleme (Douyu)",
                                required_minutes=60,
                            )
                        ],
                    )
                )
            else:
                campaigns.append(
                    DropCampaign(
                        id=f"douyu-{rid}",
                        platform=self.name,
                        name=f"Oda #{rid} (Çevrimdışı)",
                        game_name=f"Douyu #{rid}",
                        status=CampaignStatus.UPCOMING,
                        is_account_linked=True,
                        is_general=False,
                        allowed_channel_logins=[rid],
                        rewards=[
                            DropReward(
                                id=f"douyur-{rid}",
                                campaign_id=f"douyu-{rid}",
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

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        detailed = await self._fetch_room(channel.login)
        if detailed is None:
            return False
        self._current_channel = detailed
        self._last_check_at = time.monotonic()
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif Douyu odası yok."
        now_m = time.monotonic()
        if (now_m - self._last_check_at) >= 85:
            refreshed = await self._fetch_room(ch.id)
            self._last_check_at = now_m
            if refreshed is None:
                return False, f"Douyu oda #{ch.id} çevrimdışı."
            self._current_channel = refreshed
        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None

    async def refresh_progress(self, campaigns: list[DropCampaign], channel: LiveChannel | None = None) -> tuple[bool, dict[str, int]]:
        return True, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return False, "Douyu etkinlik ödülleri ilgili Douyu etkinlik sayfasından talep edilir."
