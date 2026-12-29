from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    iso_now,
)
from .base import BLOCKING_ERRORS, NEVER, AuthRequiredError, PlatformProvider, ProviderError

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
_BLOG_URL_RE = re.compile(r'"blogUrl"\s*:\s*"([a-zA-Z0-9_\-]+)"')
_API = "https://api.live.vkvideo.ru"
_DROPS_PAGE = "https://live.vkvideo.ru/app/drops"
_CLAIM_SENT = ("new", "done")  # ödül isteği alındı / ödül teslim edildi


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _iso(ts: int) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts > 0 else None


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
    - `/v8/drop_campaign/relevant` ile resmî kampanyaları, `/v8/drop_campaign/{id}` ile hesabın
      ilerlemesini okur; süre dolunca `PUT /v1/drop_campaign/{id}/products_request` ile ödülü ister.
    - `/v1/blog/{slug}/public_video_stream` üzerinden gerçek canlı yayın durumu ve HLS
      oynatma listesini alır; sitenin gönderdiği izleme sinyalini (`heartbeat`) gönderir.
    - Kampanyası olmayan oyunlarda başlığında `drops` / `дропс` geçen ana sayfa yayınlarını,
      ayrıca kullanıcının `vkvideo_watch_channels` takip listesini izler.
    """

    name = "vkvideo"
    display_name = "VK Video Live"
    accent_color = "#FF4400"
    supports_public_campaigns = True
    capabilities = ["hls_head", "auto_claim", "public_campaigns", "browser_login", "token_login", "lowest_quality"]
    video_headers = {"User-Agent": USER_AGENT}
    tier = "drops_live"
    tagline = "VK Video Live — resmî kampanyalar, ilerleme takibi ve otomatik ödül alma."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._cached_channels: dict[str, LiveChannel] = {}
        self._last_check_at: float = 0.0
        self._last_hls_at: float = NEVER
        self._heartbeat_due: float = 0.0
        self._heartbeat_failed = False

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
                "Süresi dolan kampanya ödülleri otomatik istenir; ürün VK Play envanterinize gelir.",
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
        if tok:
            return tok[7:].strip() if tok.lower().startswith("bearer ") else tok
        # Site, istek belirtecini `auth` çerezindeki JSON'dan alıp Authorization başlığına yazar
        for part in self._cookie_header().split(";"):
            key, _, value = part.strip().partition("=")
            if key == "auth":
                try:
                    return str(json.loads(unquote(value)).get("accessToken") or "")
                except (ValueError, AttributeError):
                    return ""
        return ""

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
        return f"HLS{'' if self.lowest_quality() else ' HEAD'} ({self._video_note()})"

    def get_watch_interval_seconds(self) -> int:
        return 30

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
        if resp.status_code not in (200, 401, 403):  # oturum değil, sunucu sorunu: hesap çıkış yapmış sayılmaz
            raise ProviderError(f"VK Video Live oturumu denetlenemedi (HTTP {resp.status_code}).")
        if resp.status_code != 200:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error=f"VK Video Live oturumu geçersiz veya süresi dolmuş (HTTP {resp.status_code}).",
            )
            return self.account
        data = resp.json() if resp.text.strip() else {}
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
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
            platform=self.name, authenticated=False, error="VK Video Live oturumu geçersiz veya süresi dolmuş."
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

    # --- Resmî kampanyalar ---

    async def _drops_get(self, path: str) -> dict[str, Any]:
        resp = await self.http_request(
            "GET", f"{_API}/v8/drop_campaign/{path}", headers=self._headers(authenticated=self.account.authenticated), timeout=12.0
        )
        if resp.status_code != 200:
            raise ProviderError(f"VK Video Live kampanyaları okunamadı (HTTP {resp.status_code}).")
        body = resp.json()
        return body if isinstance(body, dict) else {}

    def _parse_campaign(
        self, raw: dict[str, Any], categories: dict[str, Any], account: dict[str, Any] | None = None
    ) -> DropCampaign | None:
        """`account`: kampanya ayrıntısındaki `data`; hesabın ilerlemesi ve ödül isteğinin durumu."""
        info, refs = raw.get("data") or {}, raw.get("refs") or {}
        vk_id = str(info.get("id") or "")
        rules, points = refs.get("dropCampaignRules") or {}, refs.get("dropCampaignSchedulePoints") or {}
        rule_ids = [str(i) for i in info.get("ruleIds") or [] if str(i) in rules]
        if not vk_id or not rule_ids:
            return None

        now = int(time.time())
        starts, stops = _int(info.get("startAt")), _int(info.get("stopAt"))
        windows = sorted(
            (_int(p.get("startAt")), _int(p.get("stopAt"))) for p in (points.get(str(i)) for i in info.get("schedulePointsIds") or []) if p
        )
        window = next((w for w in windows if now < w[1]), None)  # süren ya da sıradaki yayın saati
        if window:
            starts, stops = window
        status = {"in_progress": CampaignStatus.ACTIVE, "upcoming": CampaignStatus.UPCOMING}.get(
            str(info.get("state")), CampaignStatus.EXPIRED
        )
        if status is CampaignStatus.ACTIVE and starts > now:
            status = CampaignStatus.UPCOMING
        elif 0 < stops <= now:
            status = CampaignStatus.EXPIRED

        progress = (account or {}).get("dropCampaignProgress") or {}
        request = str((account or {}).get("productRequestState") or "")
        current = str(progress.get("currentRuleId") or "")
        at = rule_ids.index(current) if current in rule_ids else 0
        mode = str(info.get("rulesMode") or "one_time")
        cid = f"vkc-{vk_id}"
        rewards: list[DropReward] = []
        for index, rule_id in enumerate(rule_ids):
            rule = rules[rule_id]
            data, products = rule.get("data") or {}, (rule.get("refs") or {}).get("dropCampaignProducts") or {}
            items = [products[str(i)] for i in data.get("productIds") or [] if str(i) in products]
            reward = DropReward(
                id=f"{cid}-{rule_id}",
                campaign_id=cid,
                platform=self.name,
                name=" + ".join(str(p.get("title") or "") for p in items if p.get("title")) or "VK Drops",
                image_url=next((p["logoUrl"] for p in items if p.get("logoUrl")), None),
                required_minutes=max(1, -(-_int(data.get("watchingDuration")) // 60)),
                is_claimed=index < at,
                repeatable=mode == "loop" or (mode == "loop_last" and index == len(rule_ids) - 1),
                precondition_ids=[rewards[-1].id] if rewards else [],
            )
            if index == at and account is not None:
                self._apply_account(reward, progress, request, vk_id)
            rewards.append(reward)

        category = categories.get(str(info.get("categoryId"))) or {}
        return DropCampaign(
            id=cid,
            platform=self.name,
            name=str(info.get("title") or "VK Drops").strip(),
            game_name=str(category.get("title") or "VK Video Live"),
            game_id=str(info["categoryId"]) if info.get("categoryId") else None,
            image_url=info.get("logoUrl") or None,
            status=status,
            starts_at=_iso(starts),
            ends_at=_iso(stops),
            account_link_url=_DROPS_PAGE,
            reports_progress=account is not None,
            any_game=str(info.get("type")) == "platform",
            rewards=rewards,
            extra={"vk_id": vk_id},
        )

    @staticmethod
    def _apply_account(reward: DropReward, progress: dict[str, Any], request: str, vk_id: str) -> None:
        """Sitedeki kural: süre dolduysa ve istek gönderilmediyse (ya da gönderim başarısızsa) ödül istenebilir."""
        reached = bool(progress.get("goalReached"))
        if request in _CLAIM_SENT and (reached or not progress):
            # Yinelenen kampanyada teslim edilen ödülden sonra sayaç baştan başlar
            reward.is_claimed = request == "new" or not reward.repeatable
        elif reached:
            reward.current_minutes, reward.claim_id = reward.required_minutes, vk_id
        else:
            reward.current_minutes = min(_int(progress.get("currentWatchingDuration")) // 60, reward.required_minutes - 1)

    async def _load_campaign(self, vk_id: str) -> DropCampaign | None:
        """Kampanyayı hesabın ilerlemesiyle okur."""
        body = await self._drops_get(vk_id)
        data, refs = body.get("data") or {}, body.get("refs") or {}
        raw = (refs.get("dropCampaigns") or {}).get(vk_id)
        return self._parse_campaign(raw, refs.get("categories") or {}, data) if raw else None

    async def _official_campaigns(self) -> list[DropCampaign]:
        body = await self._drops_get("relevant")
        data, refs = body.get("data") or {}, body.get("refs") or {}
        raws, categories = refs.get("dropCampaigns") or {}, refs.get("categories") or {}
        groups = {"activeIds": 20, "availableIds": 20, "upcomingIds": 10, "finishedIds": 5}
        ids = list(dict.fromkeys(str(i) for group, limit in groups.items() for i in (data.get(group) or [])[:limit]))
        campaigns: list[DropCampaign] = []
        for vk_id in ids:
            camp: DropCampaign | None = None
            if self.account.authenticated:
                try:
                    camp = await self._load_campaign(vk_id)
                except BLOCKING_ERRORS:
                    raise
                except Exception as exc:
                    self.log("DEBUG", f"VK kampanya ilerlemesi okunamadı ({vk_id}): {exc}")
            if camp is None and vk_id in raws:
                camp = self._parse_campaign(raws[vk_id], categories)
            if camp is not None:
                campaigns.append(camp)
        return campaigns

    async def fetch_campaigns(self) -> list[DropCampaign]:
        try:
            official = await self._official_campaigns()
        except BLOCKING_ERRORS:
            raise
        except Exception as exc:  # yayın taraması yine de işe yarar
            self.log("WARNING", f"VK Video Live resmî kampanyaları alınamadı: {exc}")
            official = []
        covered = {c.game_id for c in official if c.game_id and c.status is CampaignStatus.ACTIVE}
        return official + await self._stream_campaigns(covered)

    async def _stream_campaigns(self, covered: set[str]) -> list[DropCampaign]:
        """Takip listesindeki kanallar ve resmî kampanyası olmayan oyunların "drops" başlıklı yayınları."""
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
                if not in_watch and (not ch.drops_enabled or ch.game_id in covered):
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
                        account_link_url=_DROPS_PAGE,
                        is_general=False,
                        from_watchlist=in_watch,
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
                        account_link_url=_DROPS_PAGE,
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

    async def _campaign_channels(self, vk_id: str) -> list[LiveChannel]:
        """Kampanyayı açık tutan yayınlar. Site tam liste vermez, her soruşta birini söyler; birkaç kez sorulur."""
        found: dict[str, LiveChannel | None] = {}
        for _ in range(3):
            resp = await self.http_request(
                "GET", f"{_API}/v8/drop_campaign/{vk_id}/random_channel", headers=self._headers(), timeout=10.0
            )
            slug = str(((resp.json() or {}).get("data") or {}).get("channelUrl") or "") if resp.status_code == 200 else ""
            if not slug or slug in found:
                break
            found[slug] = await self._fetch_blog_stream(slug)
        return sorted((c for c in found.values() if c is not None), key=lambda c: -c.viewers)

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        if campaign.extra.get("vk_id"):
            return await self._campaign_channels(str(campaign.extra["vk_id"]))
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
        self._last_hls_at, self._heartbeat_due = NEVER, 0.0
        self._heartbeat_failed = False
        return True

    async def _heartbeat(self, channel: LiveChannel) -> None:
        """Sitenin oynatıcı açıkken gönderdiği izleme sinyali; drop süresini bu ilerletir."""
        self._heartbeat_due = time.monotonic() + 60.0
        resp = await self.http_request(
            "PUT",
            f"{_API}/v8/channel/{channel.login}/stream/{channel.stream_id}/heartbeat",
            headers=self._headers(authenticated=True),
            params={"isStop": "false", "isAutoplay": "false"},
            timeout=10.0,
        )
        if resp.status_code == 401:
            raise AuthRequiredError("VK Video Live oturumunun süresi dolmuş. Yeniden giriş yapın.")
        if resp.status_code != 200:
            raise ProviderError(f"HTTP {resp.status_code}")
        wait = _int(((resp.json() or {}).get("data") or {}).get("nextRequestInterval")) or 60
        self._heartbeat_due = time.monotonic() + min(300, max(20, wait))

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
        if ch.stream_id and now_m >= self._heartbeat_due - 3.0:
            try:
                await self._heartbeat(ch)
                self._heartbeat_failed = False
            except BLOCKING_ERRORS:
                raise
            except Exception as exc:
                if not self._heartbeat_failed:  # sorun sürerken her dakika yazılmaz
                    self.log("WARNING", f"{ch.display_name}: izleme sinyali gönderilemedi, yeniden denenecek: {exc}")
                self._heartbeat_failed = True
        if not self.play_video(ch) and (now_m - self._last_hls_at) >= 55:
            self._last_hls_at = now_m
            try:
                await self._hls_head(ch)
            except Exception:
                pass
        return True, None

    async def stop_watch(self) -> None:
        self.stop_video()
        self._current_channel = None

    async def refresh_progress(self, campaigns: list[DropCampaign], channel: LiveChannel | None = None) -> tuple[bool, dict[str, int]]:
        if not self.account.authenticated:
            return False, {}
        updates: dict[str, int] = {}
        followed = [
            c for c in campaigns
            if c.reports_progress and c.status is CampaignStatus.ACTIVE and not c.is_finished and (channel is None or c.can_watch_on(channel))
        ]
        for camp in followed[:5]:
            fresh = await self._load_campaign(str(camp.extra["vk_id"]))
            latest = {r.id: r for r in fresh.rewards} if fresh else {}
            for reward in camp.rewards:
                if (new := latest.get(reward.id)) is None:
                    continue
                reward.is_claimed, reward.claim_id = new.is_claimed, new.claim_id
                if not new.is_claimed:
                    updates[reward.id] = new.current_minutes
        return bool(updates), updates

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        vk_id = str(campaign.extra.get("vk_id") or "")
        if not vk_id:
            return False, f"Bu ödül {_DROPS_PAGE} sayfasından alınır."
        if not self.account.authenticated:
            return False, "Ödül almak için VK Video Live hesabına giriş yapmalısınız."
        resp = await self.http_request(
            "PUT", f"{_API}/v1/drop_campaign/{vk_id}/products_request", headers=self._headers(authenticated=True), timeout=15.0
        )
        if resp.status_code == 401:
            raise AuthRequiredError("VK Video Live oturumunun süresi dolmuş. Yeniden giriş yapın.")
        body = resp.json() if resp.text.strip().startswith("{") else {}
        if resp.status_code != 200:
            detail = body.get("error_description") or body.get("errorDescription") or f"HTTP {resp.status_code}"
            return False, f"VK Video Live ödülü vermedi: {detail}"
        rule = (((body.get("data") or {}).get("dropProgress") or {}).get("currentRule")) or {}
        if (rule.get("request") or {}).get("state") == "send_error":
            return False, "VK Video Live ödülü gönderemedi, yeniden denenecek."
        return True, "Ödül istendi; VK Play envanterinize gelir."
