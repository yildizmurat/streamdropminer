from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin

import websockets

from ..desktop import open_helper
from ..models import (
    CampaignStatus,
    ChannelPreview,
    DropCampaign,
    DropReward,
    KickWatchMode,
    LiveChannel,
    PlatformAccount,
    SubRewardReminder,
    iso_now,
)
from .base import (
    NEVER,
    BLOCKING_ERRORS,
    AuthRequiredError,
    PlatformProvider,
    ProviderError,
)

# Kick web istemcisinin viewer token uç noktasında beklediği genel istemci başlığı
KICK_PUBLIC_CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"
KICK_CDN_PREFIX = "https://ext.cdn.kick.com/"
_ACL_BATCH = 24  # özel yayıncı listesinden bir aramada sorgulanan kanal sayısı
_GAMIFICATION_URL = "https://web.kick.com/api/v1/gamification"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            return datetime.fromtimestamp(float(text), tz=timezone.utc)
        except ValueError:
            return None


_SUB_RULE_KEYWORDS = ("sub", "gift", "abone", "hediye", "paid", "buy", "purchase", "support", "sponsor")


def _is_non_watch_rule(rule: Any) -> bool:
    if not isinstance(rule, dict):
        return False
    rid = rule.get("id")
    rname = str(rule.get("name") or "").strip().lower()
    if any(k in rname for k in _SUB_RULE_KEYWORDS):
        return True
    if rid is not None and str(rid) != "1" and "watch" not in rname and "izle" not in rname:
        return True
    return False


def _cdn_url(path: str | None) -> str | None:
    if not path:
        return None
    text = str(path).strip()
    if text.startswith(("http://", "https://")):
        return text
    return KICK_CDN_PREFIX + text.lstrip("/")


class KickProvider(PlatformProvider):
    """
    Kick Drop sağlayıcısı.
    - `ws_hls` (varsayılan): Video indirmeden Kick Viewer WebSocket + kanal durumu +
      en düşük kalite HLS HEAD yoklamasıyla ultra düşük kotada izler.
    - `browser_lite` (isteğe bağlı yedek): PyQt6-WebEngine ile sessiz ve medya
      parçaları (.ts/.m4s/.mp4 vb.) engellenmiş gerçek sayfa oturumu açar.
    """

    name = "kick"
    display_name = "Kick"
    accent_color = "#53FC18"
    supports_public_campaigns = True
    capabilities = ["ws_hls", "browser_lite", "auto_claim", "public_campaigns", "browser_login", "token_login",
                    "channel_points", "daily_reward", "lowest_quality"]
    video_headers = {"Origin": "https://kick.com", "Referer": "https://kick.com/", "User-Agent": USER_AGENT}
    tier = "full"
    tagline = "Canlı kampanya keşfi, otomatik ödül alma ve WebSocket/Tarayıcı Lite modu."

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "token", "label": "Kick session_token", "placeholder": "session_token çerez değeri"},
                {"name": "cookie_header", "label": "Cookie Başlığı (isteğe bağlı)", "placeholder": "session_token=...; XSRF-TOKEN=..."},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap'a tıklayıp Kick'e giriş yapın.",
                "Ekransız cihazda Chrome/Firefox eklentisinden tek tıkla gönderebilirsiniz.",
                "Manuel: kick.com → F12 → Application → Cookies → session_token değerini kopyalayın.",
            ],
            "cookie_domains": ["kick.com"],
            "login_url": "https://kick.com",
        }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._current_campaign: DropCampaign | None = None
        self._points_read_at = NEVER
        self._ws: Any = None
        self._last_live_check_at: float = 0.0
        self._last_user_event_at: float = NEVER
        self._last_hls_head_at: float = NEVER
        self._ws_failures: int = 0
        self._acl_cursor: dict[str, int] = {}  # kampanya -> yayıncı listesinde kalınan yer
        self._browser_proc: asyncio.subprocess.Process | None = None
        self._browser_reader_task: asyncio.Task[None] | None = None
        self._browser_cookie_file: Path | None = None
        self._browser_last_error: str | None = None
        self._twin: KickProvider | None = None  # ikinci kanal; aynı oturumu kullanan ayrı bir bağlantı

    def _session_token(self) -> str:
        raw = str(self.session_data.get("session_token") or "").strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        return unquote(raw) if "%" in raw else raw

    def _cookie_header(self) -> str:
        raw_header = str(self.session_data.get("cookie_header") or "").strip()
        if raw_header:
            return raw_header
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list) and cookies:
            return "; ".join(
                f"{c['name']}={c['value']}"
                for c in cookies
                if isinstance(c, dict) and c.get("name") and c.get("value") is not None
            )
        token = self._session_token()
        if token:
            return f"session_token={token}"
        return ""

    def _xsrf_token(self) -> str | None:
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list):
            for c in cookies:
                if isinstance(c, dict) and str(c.get("name") or "").upper() == "XSRF-TOKEN":
                    return unquote(str(c.get("value") or ""))
        hdr = str(self.session_data.get("cookie_header") or "")
        for part in hdr.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k.strip().upper() == "XSRF-TOKEN":
                    return unquote(v.strip())
        return None

    def _headers(self, *, authenticated: bool = False, extra: dict[str, str] | None = None) -> dict[str, str]:
        hdr = {
            "Accept": "application/json",
            "Origin": "https://kick.com",
            "Referer": "https://kick.com/",
            "User-Agent": USER_AGENT,
        }
        if authenticated:
            cookie_hdr = self._cookie_header()
            if cookie_hdr:
                hdr["Cookie"] = cookie_hdr
            token = self._session_token()
            if token:
                hdr["Authorization"] = f"Bearer {token}"
        if extra:
            hdr.update(extra)
        return hdr

    def get_watch_mode_label(self) -> str:
        if self.config.kick_watch_mode == KickWatchMode.BROWSER_LITE:
            return f"Tarayıcı Lite{' + HLS' if self.lowest_quality() else ''} ({self._video_note()})"
        return f"WebSocket + HLS ({self._video_note()})"

    def get_watch_interval_seconds(self) -> int:
        return self.config.kick_heartbeat_interval_seconds

    def has_saved_credentials(self) -> bool:
        return bool(self._session_token() or self.session_data.get("cookies") or self.session_data.get("cookie_header"))

    async def validate_session(self) -> PlatformAccount:
        if not self.has_saved_credentials():
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account

        resp = await self.http_request(
            "GET",
            "https://kick.com/api/v1/user",
            headers=self._headers(authenticated=True),
        )
        if resp.status_code == 401:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Kick oturumu geçersiz veya süresi dolmuş.",
            )
            return self.account
        if resp.status_code != 200:
            raise ProviderError(f"Kick kullanıcı doğrulama hatası (HTTP {resp.status_code}).")

        data = resp.json() if resp.text.strip() else {}
        if not isinstance(data, dict) or not data.get("id"):
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Kick oturumu aktif değil (token/çerez geçersiz).",
            )
            return self.account

        username = str(data.get("username") or data.get("name") or "")
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=str(data["id"]),
            username=username,
            display_name=username,
            avatar_url=data.get("profilepic") or data.get("profile_pic") or None,
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        token = str(payload.get("token") or payload.get("session_token") or "").strip()
        cookies = payload.get("cookies")
        cookie_header = str(payload.get("cookie_header") or "").strip()

        backup = dict(self.session_data)
        fresh: dict[str, Any] = {}
        if isinstance(cookies, list) and cookies:
            fresh["cookies"] = cookies
            if not token:
                for c in cookies:
                    if isinstance(c, dict) and c.get("name") == "session_token" and c.get("value"):
                        token = str(c["value"])
                        break
        if cookie_header:
            fresh["cookie_header"] = cookie_header
            if not token:
                for part in cookie_header.split(";"):
                    if "=" in part:
                        k, v = part.strip().split("=", 1)
                        if k.strip() == "session_token":
                            token = v.strip()
                            break
        if token:
            fresh["session_token"] = token

        if not fresh:
            raise AuthRequiredError("Geçerli bir Kick session_token veya çerez girmelisiniz.")

        self.session_data = fresh
        try:
            account = await self.validate_session()
        except Exception:
            self.session_data = backup
            raise
        if not account.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(account.error or "Kick oturumu doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"Giriş başarılı: {account.username}.")
        return account

    def _parse_campaign(self, raw: dict[str, Any], now: datetime) -> DropCampaign | None:
        cid = str(raw.get("id") or "")
        if not cid:
            return None
        category = raw.get("category") if isinstance(raw.get("category"), dict) else None
        org = raw.get("organization") if isinstance(raw.get("organization"), dict) else {}

        starts_at_str = raw.get("starts_at")
        ends_at_str = raw.get("ends_at")
        starts_at = _parse_dt(starts_at_str)
        ends_at = _parse_dt(ends_at_str)
        raw_status = str(raw.get("status") or "").lower()
        if raw_status == "expired" or (ends_at is not None and ends_at <= now):
            status = CampaignStatus.EXPIRED
        elif raw_status in ("upcoming", "scheduled") or (starts_at is not None and starts_at > now):
            status = CampaignStatus.UPCOMING
        elif raw_status == "active":
            status = CampaignStatus.ACTIVE
        else:
            status = CampaignStatus.EXPIRED

        if _is_non_watch_rule(raw.get("rule")):
            return None

        rewards: list[DropReward] = []
        for r in raw.get("rewards") or []:
            if not isinstance(r, dict) or not r.get("id"):
                continue
            r_name = str(r.get("name") or "Ödül")
            in_app_type = str(r.get("in_app_reward_type") or "none").lower()
            is_badge_emote = in_app_type in ("emote", "badge") or "emote" in r_name.lower() or "badge" in r_name.lower()
            rewards.append(
                DropReward(
                    id=str(r["id"]),
                    campaign_id=cid,
                    platform=self.name,
                    name=r_name,
                    image_url=_cdn_url(r.get("image_url")),
                    required_minutes=int(r.get("required_units") or 0),
                    current_minutes=0,
                    is_claimed=False,
                    is_badge_or_emote=is_badge_emote,
                )
            )
        if not rewards and status != CampaignStatus.UPCOMING:
            return None

        allowed_logins: list[str] = []
        allowed_ids: list[str] = []
        allowed_channels: list[ChannelPreview] = []
        seen_logins: set[str] = set()
        for ch in raw.get("channels") or []:
            if not isinstance(ch, dict):
                continue
            user = ch.get("user") if isinstance(ch.get("user"), dict) else {}
            slug = ch.get("slug") or user.get("username")
            if slug:
                slug_l = str(slug).lower()
                if slug_l not in seen_logins:
                    seen_logins.add(slug_l)
                    allowed_logins.append(slug_l)
                    allowed_channels.append(
                        ChannelPreview(
                            id=str(ch["id"]) if ch.get("id") is not None else "",
                            login=slug_l,
                            display_name=str(user.get("username") or slug),
                            avatar_url=_cdn_url(user.get("profile_picture") or user.get("profile_pic")),
                            url=f"https://kick.com/{slug_l}",
                        )
                    )
            if ch.get("id") is not None:
                allowed_ids.append(str(ch["id"]))

        if category:
            game_name = str(category.get("name") or "Kick")
            game_id = str(category["id"]) if category.get("id") is not None else None
            game_slug = str(category.get("slug") or "")
            image_url = _cdn_url(category.get("image_url") or category.get("banner_image_url"))
        else:
            game_name = str(org.get("name") or "Kick")
            game_id = None
            game_slug = ""
            image_url = _cdn_url(org.get("logo_url"))

        connect_url = str(raw.get("connect_url") or "").strip() or None
        return DropCampaign(
            id=cid,
            platform=self.name,
            name=str(raw.get("name") or game_name),
            game_name=game_name,
            game_id=game_id,
            game_slug=game_slug,
            image_url=image_url,
            status=status,
            starts_at=str(starts_at_str) if starts_at_str else None,
            ends_at=str(ends_at_str) if ends_at_str else None,
            is_account_linked=True,
            account_link_url=connect_url,
            is_general=len(allowed_logins) == 0,
            allowed_channel_logins=list(dict.fromkeys(allowed_logins)),
            allowed_channel_ids=list(dict.fromkeys(allowed_ids)),
            allowed_channels=allowed_channels,
            rewards=rewards,
        )

    def _parse_sub_reward(self, raw: dict[str, Any], now: datetime) -> SubRewardReminder | None:
        rule = raw.get("rule")
        if not _is_non_watch_rule(rule):
            return None
        cid = str(raw.get("id") or "")
        if not cid:
            return None
        ends_at = _parse_dt(raw.get("ends_at"))
        starts_at = _parse_dt(raw.get("starts_at"))
        raw_status = str(raw.get("status") or "").lower()
        if raw_status == "expired" or (ends_at is not None and ends_at <= now):
            return None
        status = CampaignStatus.UPCOMING if (raw_status in ("upcoming", "scheduled") or (starts_at and starts_at > now)) else CampaignStatus.ACTIVE
        cat = raw.get("category") if isinstance(raw.get("category"), dict) else {}
        org = raw.get("organization") if isinstance(raw.get("organization"), dict) else {}
        game_name = str(cat.get("name") or org.get("name") or "Kick")
        rule_name = str((rule or {}).get("name") or "Abonelik / Özel Kural").strip()
        r_names = [str(r.get("name")) for r in (raw.get("rewards") or []) if isinstance(r, dict) and r.get("name")]
        req_units = max((int(r.get("required_units") or 0) for r in (raw.get("rewards") or []) if isinstance(r, dict)), default=0)
        rl = rule_name.lower()
        rtype = "gift_sub" if "gift" in rl else ("subscribe" if "sub" in rl else "paid")
        return SubRewardReminder(
            id=f"kick:{cid}",
            platform=self.name,
            name=str(raw.get("name") or game_name),
            game_name=game_name,
            brand=str(org.get("name") or ""),
            summary=f"Kural: {rule_name}" + (f" ({req_units} adet)" if req_units > 0 else ""),
            image_url=_cdn_url(cat.get("image_url") or cat.get("banner_image_url") or org.get("logo_url")),
            rule_type=rtype,
            rule_label=rule_name,
            required_subs=req_units if rtype in ("subscribe", "gift_sub") else 0,
            reward_names=r_names,
            status=status,
            starts_at=str(raw.get("starts_at")) if raw.get("starts_at") else None,
            ends_at=str(raw.get("ends_at")) if raw.get("ends_at") else None,
            external_url=str(raw.get("url") or raw.get("connect_url") or "https://kick.com/drops/campaigns"),
        )

    async def _fetch_progress_raw(self) -> list[dict[str, Any]]:
        if not self.account.authenticated:
            return []
        resp = await self.http_request(
            "GET",
            "https://web.kick.com/api/v1/drops/progress",
            headers=self._headers(authenticated=True, extra={"x-app-platform": "web"}),
        )
        if resp.status_code == 401:
            self.account.authenticated = False
            raise AuthRequiredError("Kick oturumu süresi doldu (HTTP 401).")
        if resp.status_code != 200:
            return []
        body = resp.json()
        data = body.get("data") if isinstance(body, dict) else []
        return data if isinstance(data, list) else []

    def _apply_progress(self, campaigns: list[DropCampaign], progress_items: list[dict[str, Any]]) -> dict[str, int]:
        by_id = {c.id: c for c in campaigns}
        updates: dict[str, int] = {}
        for item in progress_items:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "")
            camp = by_id.get(cid)
            if camp is None:
                continue
            connect_url = str(item.get("connect_url") or camp.account_link_url or "").strip() or None
            if connect_url:
                camp.account_link_url = connect_url
            if connect_url and item.get("user_app_connected") is False:
                camp.is_account_linked = False
            elif item.get("user_app_connected") is True:
                camp.is_account_linked = True

            progress_units = int(item.get("progress_units") or 0)
            reward_map = {r.id: r for r in camp.rewards}
            for r_item in item.get("rewards") or []:
                if not isinstance(r_item, dict):
                    continue
                rid = str(r_item.get("id") or "")
                reward = reward_map.get(rid)
                if reward is None:
                    continue
                claimed = bool(r_item.get("claimed", False))
                r_units = int(r_item.get("progress_units", progress_units) or 0)
                reward.is_claimed = claimed
                if claimed:
                    reward.current_minutes = reward.required_minutes
                elif reward.required_minutes > 0:
                    reward.current_minutes = min(r_units, reward.required_minutes)
                else:
                    reward.current_minutes = r_units
                updates[rid] = reward.current_minutes
        return updates

    async def fetch_campaigns(self) -> list[DropCampaign]:
        resp = await self.http_request(
            "GET",
            "https://web.kick.com/api/v1/drops/campaigns",
            headers=self._headers(authenticated=False),
        )
        if resp.status_code != 200:
            raise ProviderError(f"Kick kampanyaları alınamadı (HTTP {resp.status_code}).")
        body = resp.json()
        raw_list = body.get("data") if isinstance(body, dict) else []
        now = datetime.now(timezone.utc)
        campaigns: list[DropCampaign] = []
        sub_rewards: list[SubRewardReminder] = []
        for raw in raw_list if isinstance(raw_list, list) else []:
            if not isinstance(raw, dict):
                continue
            sub_item = self._parse_sub_reward(raw, now)
            if sub_item is not None:
                sub_rewards.append(sub_item)
                continue
            parsed = self._parse_campaign(raw, now)
            if parsed is not None:
                campaigns.append(parsed)
        self.last_sub_rewards = sub_rewards

        if self.account.authenticated:
            try:
                progress = await self._fetch_progress_raw()
                self._apply_progress(campaigns, progress)
            except AuthRequiredError:
                raise
            except ProviderError as exc:
                self.log("WARNING", f"Kick ilerleme bilgisi alınamadı: {exc}")

        campaigns.sort(
            key=lambda c: (
                0 if c.status == CampaignStatus.ACTIVE else (1 if c.status == CampaignStatus.UPCOMING else 2),
                0 if c.is_account_linked else 1,
                c.ends_at or "9999",
            )
        )
        return campaigns

    async def _fetch_channel_v2(self, slug: str) -> LiveChannel | None:
        resp = await self.http_request(
            "GET",
            f"https://kick.com/api/v2/channels/{slug}",
            headers=self._headers(authenticated=False),
            timeout=10.0,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None
        ls = data.get("livestream")
        if not isinstance(ls, dict) or not ls.get("is_live"):
            return None
        user = data.get("user") or {}
        cats = ls.get("categories") or []
        first_cat = cats[0] if isinstance(cats, list) and cats and isinstance(cats[0], dict) else {}
        ch_slug = str(data.get("slug") or slug).lower()
        return LiveChannel(
            platform=self.name,
            id=str(data.get("id") or ""),
            login=ch_slug,
            display_name=str(user.get("username") or ch_slug),
            title=str(ls.get("session_title") or ls.get("title") or ""),
            game_name=str(first_cat.get("name") or ""),
            game_id=str(first_cat["id"]) if first_cat.get("id") is not None else None,
            viewers=int(ls.get("viewer_count") or 0),
            is_live=True,
            drops_enabled=True,
            url=f"https://kick.com/{ch_slug}",
            avatar_url=user.get("profile_pic") or None,
            stream_id=str(ls.get("id") or ""),
            playback_url=str(data.get("playback_url") or "") or None,
        )

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        cleaned = login.strip().lower().removeprefix("https://kick.com/").removeprefix("https://www.kick.com/").strip("/")
        if not cleaned:
            return None
        return await self._fetch_channel_v2(cleaned)

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        if not campaign.is_general and campaign.allowed_channel_logins:
            sem = asyncio.Semaphore(6)
            found: list[LiveChannel] = []

            async def _check(slug: str) -> None:
                async with sem:
                    try:
                        ch = await self._fetch_channel_v2(slug)
                    except BLOCKING_ERRORS:
                        raise
                    except Exception:
                        return
                    if ch is not None and (not campaign.game_id or ch.game_id in (None, campaign.game_id)):
                        found.append(ch)

            # Kick kanalları tek tek sordurur; uzun listede her aramada sıradaki dilime bakılır
            logins = campaign.allowed_channel_logins
            start = self._acl_cursor.get(campaign.id, 0) % len(logins)
            await asyncio.gather(*[_check(s) for s in (logins[start:] + logins[:start])[:_ACL_BATCH]])
            if not found:
                self._acl_cursor[campaign.id] = start + _ACL_BATCH if len(logins) > _ACL_BATCH else 0
            found.sort(key=lambda c: c.viewers, reverse=True)
            return found

        params: dict[str, Any] = {"limit": 24, "sort": "viewer_count_desc"}
        if campaign.game_id:
            params["category_id"] = campaign.game_id
        resp = await self.http_request(
            "GET",
            "https://web.kick.com/api/v1/livestreams",
            headers=self._headers(authenticated=False),
            params=params,
        )
        if resp.status_code != 200:
            return []
        body = resp.json()
        data_obj = body.get("data") if isinstance(body, dict) else {}
        streams = data_obj.get("livestreams") if isinstance(data_obj, dict) else data_obj
        channels: list[LiveChannel] = []
        for st in streams if isinstance(streams, list) else []:
            if not isinstance(st, dict):
                continue
            ch = st.get("channel") or {}
            slug = str(ch.get("slug") or "").lower()
            if not slug:
                continue
            cat = st.get("category") or {}
            channels.append(
                LiveChannel(
                    platform=self.name,
                    id=str(ch.get("id") or ""),
                    login=slug,
                    display_name=str(ch.get("username") or slug),
                    title=str(st.get("title") or ""),
                    game_name=str(cat.get("name") or campaign.game_name),
                    game_id=str(cat["id"]) if cat.get("id") is not None else campaign.game_id,
                    viewers=int(st.get("viewer_count") or 0),
                    is_live=True,
                    drops_enabled=True,
                    url=f"https://kick.com/{slug}",
                    avatar_url=ch.get("profile_pic") or None,
                    stream_id=str(st.get("id") or ""),
                )
            )
        return channels

    async def _fetch_viewer_ws_token(self) -> str | None:
        resp = await self.http_request(
            "GET",
            "https://websockets.kick.com/viewer/v1/token",
            headers=self._headers(
                authenticated=True,
                extra={"X-CLIENT-TOKEN": KICK_PUBLIC_CLIENT_TOKEN},
            ),
        )
        if resp.status_code != 200:
            return None
        body = resp.json()
        token = (body.get("data") or {}).get("token") if isinstance(body, dict) else None
        return str(token) if token else None

    async def _ws_send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            raise ProviderError("Kick WebSocket bağlı değil.")
        raw = json.dumps(payload, separators=(",", ":"))
        await self._ws.send(raw)
        self.bandwidth.record_ws(self.name, bytes_sent=len(raw.encode("utf-8")))

    async def _connect_ws(self, channel: LiveChannel) -> bool:
        await self._close_ws()
        token = await self._fetch_viewer_ws_token()
        if not token:
            self.log("WARNING", "Kick viewer WebSocket belirteci alınamadı.")
            return False

        url = f"wss://websockets.kick.com/viewer/v1/connect?token={token}"
        extra_headers = {"Origin": "https://kick.com", "User-Agent": USER_AGENT}
        cookie_hdr = self._cookie_header()
        if cookie_hdr:
            extra_headers["Cookie"] = cookie_hdr
        session_token = self._session_token()
        if session_token:
            extra_headers["Authorization"] = f"Bearer {session_token}"

        try:
            self._ws = await websockets.connect(
                url,
                additional_headers=extra_headers,
                ping_interval=None,
                open_timeout=15,
                close_timeout=5,
                proxy=self.config.proxy_url.strip() or True,
            )
            ch_id_val: int | str = int(channel.id) if channel.id.isdigit() else channel.id
            await self._ws_send_json(
                {"type": "channel_handshake", "data": {"message": {"channelId": ch_id_val}}}
            )
            self._ws_failures = 0
            return True
        except Exception as exc:
            self.log("WARNING", f"Kick WebSocket bağlantısı kurulamadı: {exc}")
            await self._close_ws()
            return False

    async def _close_ws(self) -> None:
        ws = self._ws
        self._ws = None
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()

    async def _hls_lowest_head(self, channel: LiveChannel) -> bool:
        if not channel.playback_url:
            return True
        m_resp = await self.http_request(
            "GET",
            channel.playback_url,
            headers={"Origin": "https://kick.com", "Referer": "https://kick.com/", "User-Agent": USER_AGENT},
            check_challenge=False,
        )
        if m_resp.status_code >= 400:
            return False
        variants = [
            urljoin(channel.playback_url, line.strip())
            for line in m_resp.text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not variants:
            return True
        variant_url = variants[-1]
        v_resp = await self.http_request(
            "GET",
            variant_url,
            headers={"Origin": "https://kick.com", "Referer": "https://kick.com/", "User-Agent": USER_AGENT},
            check_challenge=False,
        )
        if v_resp.status_code >= 400:
            return False
        chunks = [
            urljoin(variant_url, line.strip())
            for line in v_resp.text.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if chunks:
            h_resp = await self.http_request("HEAD", chunks[-1], headers={"User-Agent": USER_AGENT}, check_challenge=False)
            return h_resp.status_code < 400
        return True

    async def _start_browser_lite(self, channel: LiveChannel) -> bool:
        if not self.browser_available:
            raise ProviderError(
                "Kick Tarayıcı Lite modu için PyQt6-WebEngine ve grafik ekran gerekir. "
                "Ekransız cihazda Ayarlar'dan 'WebSocket + HLS' modunu kullanın."
            )

        cookies = self.session_data.get("cookies")
        if not isinstance(cookies, list):
            cookies = []
            tok = self._session_token()
            if tok:
                cookies.append({"name": "session_token", "value": tok, "domain": ".kick.com", "path": "/"})

        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        try:
            json.dump({"cookies": cookies, "url": channel.url}, tmp)
            tmp.close()
            self._browser_cookie_file = Path(tmp.name)
        except Exception:
            tmp.close()
            raise

        self._browser_last_error = None
        self.blocked_media_requests = 0
        extra_args = ["--config-file", str(self._browser_cookie_file)]
        if getattr(self.config, "kick_browser_enforce_mute", True):
            extra_args.append("--enforce-mute")
        if getattr(self.config, "kick_browser_hide_player", True):
            extra_args.append("--hide-player")
        if getattr(self.config, "kick_browser_mini_player", False):
            extra_args.append("--mini-player")
        prof_dir = self.browser_profile_dir()
        if getattr(self.config, "kick_browser_persistent_profile", True) and prof_dir is not None:
            extra_args.extend(["--profile-dir", str(prof_dir)])
        self._browser_proc = await open_helper(
            "kick_worker",
            extra_args,
            proxy_url=self.config.proxy_url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._browser_reader_task = asyncio.create_task(self._read_browser_stdout())
        return True

    async def _read_browser_stdout(self) -> None:
        proc = self._browser_proc
        if proc is None or proc.stdout is None:
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                continue
            kind = msg.get("event")
            if kind == "stats":
                delta = int(msg.get("blocked_delta") or 0)
                if delta > 0:
                    self.blocked_media_requests += delta
                    self.bandwidth.record_blocked_media(self.name, delta)
            elif kind == "error":
                self._browser_last_error = str(msg.get("message") or "Tarayıcı hatası")
                self.log("WARNING", f"Kick Tarayıcı Lite: {self._browser_last_error}")

    async def _stop_browser_lite(self) -> None:
        if self._browser_reader_task is not None:
            self._browser_reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._browser_reader_task
            self._browser_reader_task = None
        proc = self._browser_proc
        self._browser_proc = None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
        if self._browser_cookie_file is not None:
            with contextlib.suppress(OSError):
                self._browser_cookie_file.unlink(missing_ok=True)
            self._browser_cookie_file = None

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        # Sayısal livestream.id ve playback_url almak için v2 uç noktasından zenginleştir
        detailed = await self._fetch_channel_v2(channel.login)
        if detailed is None:
            return False
        self._current_channel = detailed
        self._current_campaign = campaign
        self._last_live_check_at = time.monotonic()
        self._last_user_event_at = NEVER
        self._last_hls_head_at = NEVER
        self.blocked_media_requests = 0

        if self.config.kick_watch_mode == KickWatchMode.BROWSER_LITE:
            return await self._start_browser_lite(detailed)

        return await self._connect_ws(detailed)

    async def _send_watch_user_event(self, channel: LiveChannel) -> None:
        if not channel.stream_id:
            return
        ch_id_val: int | str = int(channel.id) if channel.id.isdigit() else channel.id
        ls_id_val: int | str = int(channel.stream_id) if channel.stream_id.isdigit() else channel.stream_id
        await self._ws_send_json(
            {
                "type": "user_event",
                "data": {
                    "message": {
                        "name": "tracking.user.watch.livestream",
                        "channel_id": ch_id_val,
                        "livestream_id": ls_id_val,
                    }
                },
            }
        )

    async def tick_watch(self) -> tuple[bool, str | None]:
        channel = self._current_channel
        if channel is None:
            return False, "Aktif Kick kanalı yok."

        now_m = time.monotonic()
        # 75 saniyede bir yayının hâlâ canlı olduğunu doğrula
        if (now_m - self._last_live_check_at) >= 75:
            refreshed = await self._fetch_channel_v2(channel.login)
            self._last_live_check_at = now_m
            if refreshed is None:
                return False, f"{channel.display_name} yayını sona erdi."
            if (
                self._current_campaign is not None
                and self._current_campaign.game_id
                and refreshed.game_id
                and refreshed.game_id != self._current_campaign.game_id
            ):
                return False, f"{channel.display_name} başka oyuna geçti ({refreshed.game_name or 'bilinmiyor'})."
            self._current_channel = refreshed
            channel = refreshed

        if self.config.kick_watch_mode == KickWatchMode.BROWSER_LITE:
            if self._browser_proc is None or self._browser_proc.returncode is not None:
                return False, self._browser_last_error or "Kick Tarayıcı Lite süreci kapandı."
            self.play_video(channel)  # gömülü tarayıcı H.264 çözemez; seçildiyse videoyu HLS oynatıcısı indirir
            return True, None

        if self._ws is None:
            ok = await self._connect_ws(channel)
            if not ok:
                self._ws_failures += 1
                if self._ws_failures >= 3:
                    return False, "Kick WebSocket bağlantısı 3 kez başarısız oldu."
                return True, None

        try:
            await self._ws_send_json({"type": "ping"})
            if (now_m - self._last_user_event_at) >= 55:
                await self._send_watch_user_event(channel)
                self._last_user_event_at = now_m
            # Biriken yanıtların hepsini beklemeden tüket; okunmayan iletiler bağlantıyı tıkardı
            with contextlib.suppress(asyncio.TimeoutError):
                for _ in range(100):
                    incoming = await asyncio.wait_for(self._ws.recv(), timeout=0.4)
                    size = len(incoming if isinstance(incoming, bytes) else incoming.encode("utf-8"))
                    self.bandwidth.record_ws(self.name, bytes_received=size)
            self._ws_failures = 0
        except Exception as exc:
            self.log("WARNING", f"Kick WebSocket kesildi, yeniden bağlanılıyor: {exc}")
            await self._close_ws()
            self._ws_failures += 1
            if self._ws_failures >= 3:
                return False, f"Kick WebSocket sürekli kopuyor: {exc}"
            await self._connect_ws(channel)

        # 60 saniyede bir en düşük kalite HLS parçasına tek HEAD yoklaması
        if not self.play_video(channel) and (now_m - self._last_hls_head_at) >= 60:
            self._last_hls_head_at = now_m
            with contextlib.suppress(Exception):
                await self._hls_lowest_head(channel)

        return True, None

    async def stop_watch(self) -> None:
        self.stop_video()
        await self._close_ws()
        await self._stop_browser_lite()
        self._current_channel = None
        self._current_campaign = None
        self.blocked_media_requests = 0

    def can_watch_two(self) -> bool:
        return self.config.kick_watch_mode != KickWatchMode.BROWSER_LITE  # ikinci bir gömülü tarayıcı açılmaz

    async def start_side_watch(self, channel: LiveChannel, campaign: DropCampaign | None = None) -> bool:
        await self.stop_side_watch()
        twin = KickProvider(
            config_getter=self._config_getter, bandwidth=self.bandwidth, log_fn=self._log_fn,
            save_session_fn=lambda *_: None, account_key=self.name,
        )
        # Oturum, hesap ve istek sınırları ortaktır; ikinci kanalın videosu indirilmez
        twin.session_data, twin.account, twin._host_cooldowns = self.session_data, self.account, self._host_cooldowns
        twin.play_video = lambda _channel: False  # type: ignore[method-assign]
        self._twin = twin
        if await twin.start_watch(channel, campaign):
            return True
        await self.stop_side_watch()
        return False

    async def tick_side_watch(self) -> tuple[bool, str | None]:
        twin = self._twin
        if twin is None:
            return False, None
        result = await twin.tick_watch()
        self.pending_challenge = self.pending_challenge or twin.pending_challenge
        return result

    async def stop_side_watch(self) -> None:
        twin, self._twin = self._twin, None
        if twin is not None:
            await twin.close()

    async def refresh_progress(
        self,
        campaigns: list[DropCampaign],
        channel: LiveChannel | None = None,
    ) -> tuple[bool, dict[str, int]]:
        if not self.account.authenticated:
            return False, {}
        try:
            progress = await self._fetch_progress_raw()
        except AuthRequiredError:
            raise
        except ProviderError:
            return False, {}
        updates = self._apply_progress(campaigns, progress)
        return True, updates

    async def _get_json(self, url: str) -> Any:
        """Girişli okuma isteği; drop madenciliğini etkilememesi için hata yalnızca çağırana bildirilir."""
        extra = {"x-app-platform": "web"}
        resp = await self.http_request("GET", url, headers=self._headers(authenticated=True, extra=extra), check_challenge=False)
        if resp.status_code in (401, 403):
            raise AuthRequiredError(f"Kick isteği reddetti (HTTP {resp.status_code}).")
        if resp.status_code != 200:
            raise ProviderError(f"Kick HTTP {resp.status_code}")
        try:
            return resp.json()
        except ValueError as exc:
            raise ProviderError("Kick beklenmeyen bir yanıt verdi.") from exc

    async def followed_live(self) -> list[LiveChannel]:
        try:
            body = await self._get_json("https://kick.com/api/v2/channels/followed")
        except AuthRequiredError as exc:
            raise ProviderError(str(exc)) from exc
        rows = body.get("channels") if isinstance(body, dict) else None
        found: list[LiveChannel] = []
        for row in rows if isinstance(rows, list) else []:
            if row.get("is_live") and row.get("channel_slug") and len(found) < 10:
                channel = await self._fetch_channel_v2(str(row["channel_slug"]))
                if channel is not None:
                    found.append(channel)
        return found

    async def _points_balance(self, login: str) -> int | None:
        body = await self._get_json(f"https://kick.com/api/v2/channels/{quote(login, safe='')}/points")
        data = body.get("data") if isinstance(body, dict) else None
        points = data.get("points") if isinstance(data, dict) else None
        return points if isinstance(points, int) else None

    async def fetch_points_balances(self, logins: list[str]) -> dict[str, int]:
        found: dict[str, int] = {}
        for login in logins[:20]:
            try:
                balance = await self._points_balance(login)
            except AuthRequiredError:
                break
            except ProviderError:
                continue
            if balance is not None:
                found[login] = balance
        return found

    async def check_and_claim_channel_points(self, channel: LiveChannel) -> int:
        """Kick puanı izledikçe kendiliğinden ekler (5 dakikada bir); burada yalnızca bakiye okunur."""
        now_m = time.monotonic()
        if now_m - self._points_read_at >= 300:
            self._points_read_at = now_m
            with contextlib.suppress(ProviderError):
                balance = await self._points_balance(channel.login)
                if balance is not None:
                    self.emit("points_balance", channel_id=channel.id, balance=balance)
        return 0

    async def fetch_daily_reward(self) -> dict[str, Any] | None:
        body = await self._get_json(f"{_GAMIFICATION_URL}/challenges")
        rows = body.get("data") if isinstance(body, dict) else body
        rows = [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []
        daily = next((r for r in rows if r.get("recurrence") == "daily"), None)
        if daily is None:
            return None
        condition = daily.get("condition") or {}
        return {
            "id": str(daily["id"]),
            "status": str(daily.get("status") or "in_progress"),
            "progress": int(condition.get("progress") or 0),
            "threshold": int(condition.get("threshold") or 0),
            "resets_at": (daily.get("window") or {}).get("ends_at"),
        }

    async def claim_daily_reward(self, reward_id: str) -> str:
        extra: dict[str, str] = {"x-app-platform": "web", "Content-Type": "application/json"}
        if xsrf := self._xsrf_token():
            extra["X-XSRF-TOKEN"] = xsrf
        resp = await self.http_request(
            "POST",
            f"{_GAMIFICATION_URL}/challenges/{quote(reward_id, safe='')}/claim",
            headers=self._headers(authenticated=True, extra=extra),
            check_challenge=False,
        )
        if resp.status_code in (401, 403):
            raise AuthRequiredError(f"Kick isteği reddetti (HTTP {resp.status_code}).")
        if resp.status_code not in (200, 201, 204):
            raise ProviderError(f"Kick günlük ödülü vermedi (HTTP {resp.status_code}).")
        with contextlib.suppress(ValueError, AttributeError):
            winner = ((resp.json().get("data") or {}).get("winner")) or {}
            return str(winner.get("display_label") or winner.get("name") or "")
        return ""

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        if reward.is_claimed:
            return True, "Ödül zaten alınmış."
        if not self.account.authenticated:
            return False, "Ödül almak için Kick hesabına giriş yapmalısınız."

        extra: dict[str, str] = {"x-app-platform": "web", "Content-Type": "application/json"}
        xsrf = self._xsrf_token()
        if xsrf:
            extra["X-XSRF-TOKEN"] = xsrf

        resp = await self.http_request(
            "POST",
            "https://web.kick.com/api/v1/drops/claim",
            headers=self._headers(authenticated=True, extra=extra),
            json_body={"campaign_id": campaign.id, "reward_id": reward.id},
        )
        if resp.status_code in (200, 201, 204):
            return True, "Kick ödülü başarıyla alındı."
        if resp.status_code == 401:
            self.account.authenticated = False
            raise AuthRequiredError("Kick oturumu geçersiz (HTTP 401).")
        detail = resp.text[:180].strip()
        return False, f"Kick talep başarısız (HTTP {resp.status_code}): {detail}"
