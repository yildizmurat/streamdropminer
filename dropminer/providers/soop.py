from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    RewardCode,
    iso_now,
    utc_now,
)
from .base import BLOCKING_ERRORS, AuthRequiredError, PlatformProvider, ProviderError

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_WATCHLIST_GAME = "SOOP (Takip)"
_DROPS_SITE = "https://drops.sooplive.com"
_INVENTORY_PAGE = f"{_DROPS_SITE}/inventory"
_IN_GAME, _LINK = "4", "2"  # envanterdeki ödül türü: bağlı oyun hesabına gider / internet adresi verir; diğerleri kod


def _number(value: str) -> int | str:
    return int(value) if value.isdigit() else value


def _korean_time(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone(timedelta(hours=9)))


class SoopProvider(PlatformProvider):
    """
    SOOP (eski AfreecaTV) Drop sağlayıcısı.
    - `live.sooplive.com` genel listesinden `is_drops = 1` etiketli canlı yayınları
      otomatik tarayıp oyun/kategori bazında listeler.
    - SOOP çerezleriyle (`AuthTicket` / `PdboxTicket` / Cookie başlığı) oturum kurar;
      düşük kotalı yayın yoklamasıyla izler.
    - Kazanılan ödüller SOOP Drops envanterinde bekler: `POST /api/get_drops_list.php` ile okunur,
      `POST /api/get_drops_use_info.php` ile alınır. Kod veren ödüllerin kodu saklanır.
    """

    name = "soop"
    display_name = "SOOP"
    accent_color = "#3B82F6"
    supports_public_campaigns = True
    capabilities = ["drops_live_discovery", "hls_head", "auto_claim", "public_campaigns", "browser_login", "token_login", "lowest_quality"]
    video_headers = {"User-Agent": USER_AGENT, "Origin": "https://play.sooplive.com", "Referer": "https://play.sooplive.com/"}
    tier = "drops_live"
    tagline = "SOOP (eski AfreecaTV) — [Drops] etiketli yayınları izler, kazanılan ödülleri envanterden alır."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_drops_by_cat: dict[str, list[LiveChannel]] = {}
        self._inventory_problem = ""

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "cookie_header", "label": "SOOP Cookie Başlığı", "placeholder": "sooplive.com tam Cookie başlığı (AuthTicket=... vb.)"},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap'a tıklayıp SOOP hesabınıza giriş yapın.",
                "Ekransız cihazda Chrome/Firefox eklentisinden tek tıkla gönderebilirsiniz.",
                "Not: SOOP [Drops] etiketli yayınlar otomatik keşfedilir; kazanılan ödüller SOOP Drops envanterinden otomatik alınır.",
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
        return f"Canlı Yoklama ({self._video_note()})"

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
                if page == 1:  # boş liste döndürmek "drop yok" gibi görünürdü
                    raise ProviderError(f"SOOP yayın listesi alınamadı (HTTP {resp.status_code}).")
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
            try:
                channel = await self._open_channel(raw_uid)
            except BLOCKING_ERRORS:
                raise
            except Exception:
                continue
            if channel is not None:
                grouped[_WATCHLIST_GAME].append(channel.model_copy(update={"game_name": _WATCHLIST_GAME}))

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
                    account_link_url=_INVENTORY_PAGE,
                    is_general=False,
                    from_watchlist=cat_name == _WATCHLIST_GAME,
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
        return campaigns + await self._waiting_rewards()

    # --- Envanter ---

    async def _drops_api(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        resp = await self.http_request(
            "POST",
            f"{_DROPS_SITE}/api/{path}",
            headers={**self._headers(authenticated=True), "Origin": _DROPS_SITE, "Referer": _INVENTORY_PAGE},
            json_body=body,
            check_challenge=False,
        )
        if resp.status_code == 401:
            raise AuthRequiredError("SOOP oturumunun süresi dolmuş. Yeniden giriş yapın.")
        data = resp.json() if resp.text.strip().startswith("{") else {}
        if resp.status_code != 200 or str(data.get("result")) != "1":
            raise ProviderError(str(data.get("message") or f"HTTP {resp.status_code}"))
        return data

    async def _waiting_rewards(self) -> list[DropCampaign]:
        """Kazanılmış ama alınmamış ödüller, oyun başına bir kampanya olarak. Okunamazsa izleme etkilenmez."""
        if not self.account.authenticated:
            return []
        items: list[dict[str, Any]] = []
        try:
            for page in range(1, 6):
                data = await self._drops_api("get_drops_list.php", {"pageNo": page, "prePageNo": 20, "division": None})
                rows = [r for r in data.get("data") or [] if isinstance(r, dict)]
                items += rows
                if len(rows) < 20 or len(items) >= int(data.get("totalCount") or 10**6):
                    break
            self._inventory_problem = ""
        except Exception as exc:
            if str(exc) != self._inventory_problem:  # her taramada aynı satırı yazmasın
                self._inventory_problem = str(exc)
                self.log("WARNING", f"SOOP envanteri okunamadı, ödüller şimdilik otomatik alınamıyor: {exc}")
        campaigns: dict[str, DropCampaign] = {}
        for item in items:
            expires = _korean_time(item.get("expDate")) if item.get("expFlag") == "Y" else None
            # `renewFlag`: stok bitmiş, SOOP ödülü sonra yeniden dağıtacak
            if item.get("itemCodeIdx") is None or item.get("useFlag") == "Y" or item.get("renewFlag") == "Y" or (expires and expires <= utc_now()):
                continue
            ref = f"{item.get('itemCodeIdx')}:{item.get('itemIdx')}"
            linked = str(item.get("itemType")) != _IN_GAME or item.get("acctConn") is not False
            game = str(item.get("gameTitle") or "SOOP Envanteri")
            cid = f"soop-storage-{game.lower().replace(' ', '-')[:40]}{'' if linked else '-link'}"
            camp = campaigns.setdefault(cid, DropCampaign(
                id=cid,
                platform=self.name,
                name="SOOP Envanteri",
                game_name=game,
                image_url=item.get("image") or None,
                is_account_linked=linked,
                account_link_url=_INVENTORY_PAGE,
            ))
            camp.rewards.append(DropReward(
                id=f"soop-{ref}",
                campaign_id=cid,
                platform=self.name,
                name=str(item.get("itemName") or "SOOP Drops"),
                image_url=item.get("image") or None,
                claim_id=ref,
                ends_at=expires.isoformat() if expires else None,
            ))
        return list(campaigns.values())

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        return list(self._cached_drops_by_cat.get(campaign.game_name) or [])

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        uid = login.strip().rstrip("/").split("/")[-1]
        if not uid:
            return None
        for name, chans in self._cached_drops_by_cat.items():
            if name == _WATCHLIST_GAME:
                continue
            for c in chans:
                if c.login.lower() == uid.lower():
                    return c
        return await self._open_channel(uid)

    async def _open_channel(self, raw: str) -> LiveChannel | None:
        """Kanal yayındaysa döndürür."""
        uid = str(raw).strip().rstrip("/").split("/")[-1]
        info = await self._player_api(uid) if uid else {}
        if int(info.get("RESULT") or 0) != 1:
            return None
        return LiveChannel(
            platform=self.name,
            id=uid,
            login=uid,
            display_name=str(info.get("BJNICK") or uid),
            title=str(info.get("TITLE") or ""),
            url=f"https://play.sooplive.com/{uid}",
            stream_id=str(info.get("BNO") or ""),
        )

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        self._current_channel = channel
        return True

    async def _player_api(self, login: str, stream_id: str = "", **extra: str) -> dict[str, Any]:
        resp = await self.http_request(
            "POST",
            "https://live.sooplive.com/afreeca/player_live_api.php",
            headers=self._headers(authenticated=True),
            data={"bid": login, "bno": stream_id, "type": "live", "player_type": "html5", **extra},
            check_challenge=False,
        )
        if resp.status_code != 200:
            raise ProviderError(f"SOOP yayın kontrolü başarısız (HTTP {resp.status_code}).")
        body = resp.json() if resp.text.strip().startswith("{") else {}
        return body.get("CHANNEL") or {}

    async def _video_source(self, channel: LiveChannel) -> str | None:
        ids = (channel.login, channel.stream_id or "")
        info = await self._player_api(*ids)
        presets = [p for p in info.get("VIEWPRESET") or [] if p.get("name") not in (None, "auto")]
        if not presets or not info.get("RMD") or not info.get("BNO"):
            return None
        quality = min(presets, key=lambda p: int(p.get("bps") or 0) or 10**9)["name"]
        key = (await self._player_api(*ids, type="aid", quality=quality, pwd="", stream_type="common", mode="landing")).get("AID")
        cdn = str(info.get("CDN") or "")
        resp = await self.http_request(
            "GET",
            f"{info['RMD']}/broad_stream_assign.html",
            headers=self.video_headers,
            params={
                "return_type": {"gs_cdn": "gs_cdn_pc_web", "lg_cdn": "lg_cdn_pc_web"}.get(cdn, cdn),
                "broad_key": f"{info['BNO']}-common-{quality}-hls",
            },
            check_challenge=False,
        )
        url = resp.json().get("view_url") if resp.status_code == 200 else None
        return f"{url}?aid={key}" if url and key else None

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif SOOP kanalı yok."
        # Oturumlu düşük boyutlu kanal durumu/oynatıcı metadata isteği (video gövdesi yok)
        info = await self._player_api(ch.login, ch.stream_id or "")
        result = int(info.get("RESULT") or 0)
        if result != 1:
            return False, f"{ch.display_name} yayını çevrimdışı veya kısıtlı (kod: {result})."
        self.play_video(ch)
        return True, None

    async def stop_watch(self) -> None:
        self.stop_video()
        self._current_channel = None

    async def refresh_progress(
        self, campaigns: list[DropCampaign], channel: LiveChannel | None = None
    ) -> tuple[bool, dict[str, int]]:
        return False, {}  # izlenen süre yalnızca SOOP Drops sayfasında görünür

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        if not reward.claim_id:
            return False, f"Kazanılan ödül {_INVENTORY_PAGE} sayfasına düşünce otomatik alınır."
        if campaign.needs_link:
            return False, f"Önce oyun hesabınızı {_INVENTORY_PAGE} sayfasından bağlayın."
        code_id, _, item_id = reward.claim_id.partition(":")
        data = await self._drops_api("get_drops_use_info.php", {"itemCodeIdx": _number(code_id), "itemIdx": _number(item_id)})
        info = data.get("data")
        if not isinstance(info, dict):
            return False, str(data.get("message") or "SOOP ödülü vermedi.")
        if info.get("renewFlag") == "Y":
            return False, "Ödülün stoğu bitmiş; SOOP yeniden dağıtınca alınacak."
        kind, code = str(info.get("itemType")), str(info.get("itemCode") or "")
        if kind != _IN_GAME and code:
            self.claimed_codes.append(RewardCode(
                id=f"{self.name}:{reward.claim_id}",
                platform=self.name,
                title=str(info.get("itemName") or reward.name),
                code=code,
                url=code if kind == _LINK else _INVENTORY_PAGE,
            ))
            return True, "Ödül alındı; kodu Envanter > Kodlar bölümünde."
        return True, "Ödül alındı; bağlı oyun hesabınıza gönderildi."
