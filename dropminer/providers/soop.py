from __future__ import annotations

import time
from collections import defaultdict
from typing import Any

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


class SoopProvider(PlatformProvider):
    """
    SOOP (eski AfreecaTV) Drop sağlayıcısı.
    - `live.sooplive.com` genel listesinden `is_drops = 1` etiketli canlı yayınları
      otomatik tarayıp oyun/kategori bazında listeler.
    - SOOP çerezleriyle (`AuthTicket` / `PdboxTicket` / Cookie başlığı) oturum kurar;
      düşük kotalı yayın yoklamasıyla izler (ödül talebi SOOP Inventory üzerinden).
    """

    name = "soop"
    display_name = "SOOP"
    accent_color = "#3B82F6"
    supports_public_campaigns = True
    capabilities = ["drops_live_discovery", "hls_head", "public_campaigns", "browser_login", "token_login"]
    tier = "drops_live"
    tagline = "SOOP (eski AfreecaTV) — [Drops] etiketli canlı yayınları otomatik bulup izler."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_drops_by_cat: dict[str, list[LiveChannel]] = {}
        self._last_check_at: float = 0.0

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "cookie_header", "label": "SOOP Cookie Başlığı", "placeholder": "sooplive.com tam Cookie başlığı (AuthTicket=... vb.)"},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap'a tıklayıp SOOP hesabınıza giriş yapın.",
                "Ekransız cihazda Chrome/Firefox eklentisinden tek tıkla gönderebilirsiniz.",
                "Not: SOOP [Drops] etiketli yayınlar otomatik keşfedilir; kazanılan ödüller SOOP Drops Envanteri'nden teslim alınır.",
            ],
            "cookie_domains": ["sooplive.com", "sooplive.co.kr"],
            "login_url": "https://www.sooplive.com",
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
        hdr = {"User-Agent": USER_AGENT, "Accept": "application/json", "Referer": "https://www.sooplive.com/"}
        if authenticated:
            ck = self._cookie_header()
            if ck:
                hdr["Cookie"] = ck
        return hdr

    def get_watch_mode_label(self) -> str:
        return "Canlı Yoklama (Sıfır Video)"

    def get_watch_interval_seconds(self) -> int:
        return 45

    def has_saved_credentials(self) -> bool:
        return bool(self._cookie_header())

    async def validate_session(self) -> PlatformAccount:
        ck = self._cookie_header()
        if not ck:
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        # Çerez içinde temel SOOP oturum anahtarları var mı kontrol et
        lower = ck.lower()
        has_ticket = any(k in lower for k in ("authticket=", "pdboxticket=", "soop_", "session", "userid="))
        if not has_ticket:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="SOOP oturum çerezi bulunamadı (AuthTicket/PdboxTicket eksik).",
            )
            return self.account
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            username="SOOP Hesabı (Çerez)",
            display_name="SOOP Hesabı",
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        ck = str(payload.get("cookie_header") or payload.get("token") or "").strip()
        cookies = payload.get("cookies") if isinstance(payload.get("cookies"), list) and payload["cookies"] else None
        if cookies and not ck:
            ck = "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))
        if not ck:
            raise AuthRequiredError("SOOP çerez başlığı boş.")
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
            raise AuthRequiredError(acc.error or "SOOP çerezi geçersiz.")
        self.persist_session()
        self.log("INFO", "SOOP çerez oturumu kaydedildi.")
        return acc

    async def fetch_campaigns(self) -> list[DropCampaign]:
        grouped: dict[str, list[LiveChannel]] = defaultdict(list)
        thumbs: dict[str, str] = {}

        for page in range(1, 4):
            url = (
                "https://live.sooplive.com/api/main_broad_list_api.php"
                f"?selectType=action&selectValue=all&orderType=view_cnt&pageNo={page}&lang=en_US"
            )
            resp = await self.http_request("GET", url, headers=self._headers())
            if resp.status_code != 200:
                break
            rows = (resp.json() or {}).get("broad") or []
            if not rows:
                break
            for b in rows:
                is_drops = str(b.get("is_drops") or "0").lower() in ("1", "true")
                if not is_drops:
                    continue
                uid = str(b.get("user_id") or "")
                if not uid:
                    continue
                cat_name = str(b.get("category_name") or (b.get("category_tags") or ["SOOP Drops"])[0])
                thumb = str(b.get("broad_thumb") or "")
                if thumb.startswith("//"):
                    thumb = "https:" + thumb
                if cat_name not in thumbs and thumb:
                    thumbs[cat_name] = thumb
                grouped[cat_name].append(
                    LiveChannel(
                        platform=self.name,
                        id=uid,
                        login=uid,
                        display_name=str(b.get("user_nick") or uid),
                        title=str(b.get("broad_title_translate") or b.get("broad_title") or ""),
                        game_name=cat_name,
                        game_id=str(b.get("broad_cate_no") or ""),
                        viewers=int(str(b.get("total_view_cnt") or "0").replace(",", "") or 0),
                        is_live=True,
                        drops_enabled=True,
                        url=f"https://play.sooplive.com/{uid}",
                        stream_id=str(b.get("broad_no") or ""),
                    )
                )

        # Kullanıcının takip listesindeki SOOP kanallarını ekle
        for raw_uid in self.config.soop_watch_channels:
            uid = str(raw_uid).strip().rstrip("/").split("/")[-1]
            if not uid:
                continue
            try:
                rp = await self.http_request(
                    "POST",
                    "https://live.sooplive.com/afreeca/player_live_api.php",
                    headers=self._headers(authenticated=self.account.authenticated),
                    data={"bid": uid, "bno": "", "type": "live", "player_type": "html5"},
                    check_challenge=False,
                )
                ch_obj = (rp.json() if rp.text.strip().startswith("{") else {}).get("CHANNEL") or {}
                is_live = int(ch_obj.get("RESULT") or 0) == 1
                if is_live:
                    grouped["SOOP (Takip)"].append(
                        LiveChannel(
                            platform=self.name,
                            id=uid,
                            login=uid,
                            display_name=str(ch_obj.get("BJNICK") or uid),
                            title=str(ch_obj.get("TITLE") or ""),
                            game_name="SOOP (Takip)",
                            is_live=True,
                            url=f"https://play.sooplive.com/{uid}",
                            stream_id=str(ch_obj.get("BNO") or ""),
                        )
                    )
            except Exception:
                continue

        self._cached_drops_by_cat = dict(grouped)
        campaigns: list[DropCampaign] = []
        for cat_name, chans in grouped.items():
            chans.sort(key=lambda c: c.viewers, reverse=True)
            cid = f"soop-drops-{cat_name.lower().replace(' ', '-')[:40]}"
            campaigns.append(
                DropCampaign(
                    id=cid,
                    platform=self.name,
                    name=f"[Drops] {cat_name} ({len(chans)} canlı yayın)",
                    game_name=cat_name,
                    game_id=chans[0].game_id,
                    image_url=thumbs.get(cat_name),
                    status=CampaignStatus.ACTIVE,
                    is_account_linked=True,
                    account_link_url="https://www.sooplive.com/drops",
                    is_general=False,
                    allowed_channel_logins=[c.login for c in chans],
                    rewards=[
                        DropReward(
                            id=f"rw-{cid}",
                            campaign_id=cid,
                            platform=self.name,
                            name="SOOP [Drops] İzleme Görevi (süre SOOP Envanteri'nde)",
                            required_minutes=60,
                            current_minutes=0,
                            is_claimed=False,
                        )
                    ],
                )
            )
        campaigns.sort(key=lambda c: len(c.allowed_channel_logins), reverse=True)
        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        return list(self._cached_drops_by_cat.get(campaign.game_name) or [])

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        uid = login.strip().rstrip("/").split("/")[-1]
        if not uid:
            return None
        for chans in self._cached_drops_by_cat.values():
            for c in chans:
                if c.login.lower() == uid.lower():
                    return c
        return LiveChannel(
            platform=self.name,
            id=uid,
            login=uid,
            display_name=uid,
            url=f"https://play.sooplive.com/{uid}",
            is_live=True,
        )

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        self._current_channel = channel
        self._last_check_at = 0.0
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif SOOP kanalı yok."
        # Oturumlu düşük boyutlu kanal durumu/oynatıcı metadata isteği (video gövdesi yok)
        resp = await self.http_request(
            "POST",
            "https://live.sooplive.com/afreeca/player_live_api.php",
            headers=self._headers(authenticated=True),
            data={"bid": ch.login, "bno": ch.stream_id or "", "type": "live", "player_type": "html5"},
            check_challenge=False,
        )
        if resp.status_code != 200:
            return False, f"SOOP yayın kontrolü başarısız (HTTP {resp.status_code})."
        self._last_check_at = time.monotonic()
        body = resp.json() if resp.text.strip().startswith("{") else {}
        result = int(((body.get("CHANNEL") or {}).get("RESULT")) or 0)
        if result != 1:
            return False, f"{ch.display_name} yayını çevrimdışı veya kısıtlı (kod: {result})."
        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None

    async def refresh_progress(
        self, campaigns: list[DropCampaign], channel: LiveChannel | None = None
    ) -> tuple[bool, dict[str, int]]:
        # SOOP ilerlemesi SOOP Drops Envanteri sayfasında takip edilir; motor duraklamasını önlemek için False döneriz.
        return False, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return False, "SOOP ödüllerini https://www.sooplive.com/drops sayfasından teslim alabilirsiniz."
