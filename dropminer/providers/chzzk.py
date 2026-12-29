from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode, urljoin

from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    SubRewardReminder,
    iso_now,
)
from .base import NEVER, AuthRequiredError, PlatformProvider, ProviderError

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
KST = timezone(timedelta(hours=9))


def _parse_chzzk_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=KST)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=KST)
            except ValueError:
                continue
    return None


def _extract_cookie_pair(payload: dict[str, Any], name: str) -> str:
    direct = str(payload.get(name.lower()) or payload.get(name) or "").strip()
    if direct:
        return direct
    cookies = payload.get("cookies")
    if isinstance(cookies, list):
        for c in cookies:
            if isinstance(c, dict) and str(c.get("name") or "") == name and c.get("value"):
                return str(c["value"]).strip()
    header = str(payload.get("cookie_header") or "")
    for part in header.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            if k.strip() == name:
                return v.strip()
    return ""


class ChzzkProvider(PlatformProvider):
    """
    Naver CHZZK (치지직) Drop sağlayıcısı.
    - Halka açık kampanya keşfi (`/service/v1/categories/live` -> `dropsCampaignNos` -> `/service/v2/drops/campaigns/{no}`).
    - `NID_AUT` ve `NID_SES` çerezleriyle oturum, ilerleme (`/commercial/v2/drops/rewards/challenges`)
      ve otomatik ödül alma (`PUT /commercial/v2/drops/rewards/{rewardNo}/claim`).
    - Sıfır video HLS HEAD yoklaması (ve masaüstünde isteğe bağlı `browser_lite`).
    """

    name = "chzzk"
    display_name = "CHZZK"
    accent_color = "#00FFA3"
    supports_public_campaigns = True
    capabilities = ["hls_head", "auto_claim", "public_campaigns", "browser_login", "token_login", "lowest_quality"]
    video_headers = {"User-Agent": USER_AGENT}
    tier = "full"
    tagline = "Naver CHZZK — canlı kampanya keşfi, ilerleme takibi ve otomatik ödül alma."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._variant_url: str | None = None
        self._last_detail_at: float = 0.0
        self._seen_chunks: set[str] = set()

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "nid_aut", "label": "NID_AUT", "placeholder": "Naver NID_AUT çerez değeri"},
                {"name": "nid_ses", "label": "NID_SES", "placeholder": "Naver NID_SES çerez değeri"},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap'a tıklayıp Naver/CHZZK hesabınıza giriş yapın.",
                "Ekransız cihazda Chrome/Firefox eklentisiyle tek tıkla gönderebilirsiniz.",
                "Manuel: chzzk.naver.com → F12 → Application → Cookies → NID_AUT ve NID_SES değerlerini kopyalayın.",
            ],
            "cookie_domains": ["naver.com", "chzzk.naver.com"],
            "login_url": "https://chzzk.naver.com",
        }

    def _cookie_header(self) -> str:
        raw = str(self.session_data.get("cookie_header") or "").strip()
        if raw:
            return raw
        aut = str(self.session_data.get("nid_aut") or "").strip()
        ses = str(self.session_data.get("nid_ses") or "").strip()
        parts: list[str] = []
        if aut:
            parts.append(f"NID_AUT={aut}")
        if ses:
            parts.append(f"NID_SES={ses}")
        return "; ".join(parts)

    def _headers(self, *, authenticated: bool = False) -> dict[str, str]:
        hdr = {
            "Accept": "application/json",
            "Origin": "https://chzzk.naver.com",
            "Referer": "https://chzzk.naver.com/",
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
        return 30

    def has_saved_credentials(self) -> bool:
        aut = _extract_cookie_pair(self.session_data, "NID_AUT")
        ses = _extract_cookie_pair(self.session_data, "NID_SES")
        return bool(aut and ses)

    async def validate_session(self) -> PlatformAccount:
        if not self.has_saved_credentials():
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account
        resp = await self.http_request(
            "GET",
            "https://comm-api.game.naver.com/nng_main/v1/user/getUserStatus",
            headers=self._headers(authenticated=True),
        )
        if resp.status_code != 200:
            raise ProviderError(f"CHZZK kullanıcı kontrolü başarısız (HTTP {resp.status_code}).")
        content = (resp.json() or {}).get("content") or {}
        uid = content.get("userIdHash")
        if not uid:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="CHZZK çerezleri (NID_AUT/NID_SES) geçersiz veya süresi dolmuş.",
            )
            return self.account
        nick = str(content.get("nickname") or uid)
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=str(uid),
            username=nick,
            display_name=nick,
            avatar_url=content.get("profileImageUrl") or None,
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        aut = _extract_cookie_pair(payload, "NID_AUT")
        ses = _extract_cookie_pair(payload, "NID_SES")
        if not (aut and ses):
            raise AuthRequiredError("CHZZK için hem NID_AUT hem NID_SES çerezleri gereklidir.")
        backup = dict(self.session_data)
        self.session_data = {
            "nid_aut": aut,
            "nid_ses": ses,
            "cookie_header": f"NID_AUT={aut}; NID_SES={ses}",
        }
        if isinstance(payload.get("cookies"), list):
            self.session_data["cookies"] = payload["cookies"]
        try:
            acc = await self.validate_session()
        except Exception:
            self.session_data = backup
            raise
        if not acc.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(acc.error or "CHZZK girişi doğrulanamadı.")
        self.persist_session()
        self.log("INFO", f"CHZZK girişi başarılı: {acc.username}.")
        return acc

    def _parse_campaign(self, raw: dict[str, Any], cat_meta: dict[str, Any], now: datetime) -> DropCampaign | None:
        cno = raw.get("campaignNo")
        if cno is None:
            return None
        starts_dt = _parse_chzzk_dt(raw.get("startDate"))
        ends_dt = _parse_chzzk_dt(raw.get("endDate"))
        state = str(raw.get("state") or "").upper()
        if state in ("ENDED", "EXPIRED", "CLOSED") or (ends_dt and ends_dt <= now):
            status = CampaignStatus.EXPIRED
        elif raw.get("dropsCampaignNotStarted") or (starts_dt and starts_dt > now):
            status = CampaignStatus.UPCOMING
        else:
            status = CampaignStatus.ACTIVE

        rewards: list[DropReward] = []
        non_time_names: list[str] = []
        non_time_conds: list[str] = []
        for r in raw.get("rewardList") or []:
            if not isinstance(r, dict) or r.get("rewardNo") is None:
                continue
            cond = str(r.get("conditionType") or "TIME_BASED").upper()
            mins = int(r.get("conditionForMinutes") or 0)
            if cond != "TIME_BASED":
                non_time_names.append(str(r.get("title") or f"Ödül #{r['rewardNo']}"))
                non_time_conds.append(cond)
                continue
            if mins <= 0:
                continue
            rewards.append(
                DropReward(
                    id=str(r["rewardNo"]),
                    campaign_id=str(cno),
                    platform=self.name,
                    name=str(r.get("title") or f"Ödül #{r['rewardNo']}"),
                    image_url=r.get("imageUrl") or None,
                    required_minutes=mins,
                    current_minutes=0,
                    is_claimed=False,
                )
            )
        cat_type = str(raw.get("categoryType") or cat_meta.get("categoryType") or "GAME")
        cat_id = str(raw.get("categoryId") or cat_meta.get("categoryId") or "")
        game_name = str(raw.get("categoryValue") or cat_meta.get("categoryValue") or cat_id or "CHZZK")
        if non_time_names and status != CampaignStatus.EXPIRED:
            cond_label = ", ".join(dict.fromkeys(non_time_conds))
            self.last_sub_rewards.append(
                SubRewardReminder(
                    id=f"chzzk:{cno}",
                    platform=self.name,
                    name=str(raw.get("title") or game_name),
                    game_name=game_name,
                    summary=f"Koşul türü: {cond_label}",
                    image_url=raw.get("imageUrl") or cat_meta.get("posterImageUrl") or None,
                    rule_type="subscribe" if "SUB" in cond_label else "other",
                    rule_label=cond_label,
                    reward_names=non_time_names,
                    status=status,
                    starts_at=starts_dt.isoformat() if starts_dt else None,
                    ends_at=ends_dt.isoformat() if ends_dt else None,
                    external_url=raw.get("pcLinkUrl") or "https://chzzk.naver.com/drops",
                )
            )
        if not rewards:
            return None
        return DropCampaign(
            id=str(cno),
            platform=self.name,
            name=str(raw.get("title") or game_name),
            game_name=game_name,
            game_id=cat_id,
            game_slug=f"{cat_type}/{cat_id}",
            image_url=raw.get("imageUrl") or cat_meta.get("posterImageUrl") or None,
            status=status,
            starts_at=starts_dt.isoformat() if starts_dt else None,
            ends_at=ends_dt.isoformat() if ends_dt else None,
            is_account_linked=True,
            account_link_url=raw.get("accountLinkUrl") or raw.get("pcLinkUrl") or None,
            is_general=True,
            rewards=rewards,
            extra={"category_type": cat_type, "category_id": cat_id},
        )

    async def fetch_campaigns(self) -> list[DropCampaign]:
        campaign_nos: dict[int, dict[str, Any]] = {}
        next_qs = ""
        for page in range(4):
            url = f"https://api.chzzk.naver.com/service/v1/categories/live?size=50{next_qs}"
            resp = await self.http_request("GET", url, headers=self._headers())
            if resp.status_code != 200:
                if page == 0:  # boş liste döndürmek "kampanya yok" gibi görünürdü
                    raise ProviderError(f"CHZZK kampanyaları alınamadı (HTTP {resp.status_code}).")
                break
            content = (resp.json() or {}).get("content") or {}
            rows = content.get("data") or []
            for cat in rows:
                for no in cat.get("dropsCampaignNos") or []:
                    campaign_nos[int(no)] = cat
            nxt = (content.get("page") or {}).get("next")
            if not rows or not nxt:
                break
            next_qs = "&" + urlencode(nxt)

        sem = asyncio.Semaphore(6)
        now = datetime.now(timezone.utc)
        campaigns: list[DropCampaign] = []
        self.last_sub_rewards = []

        async def _load_one(no: int, meta: dict[str, Any]) -> None:
            async with sem:
                try:
                    r = await self.http_request(
                        "GET",
                        f"https://api.chzzk.naver.com/service/v2/drops/campaigns/{no}",
                        headers=self._headers(authenticated=self.account.authenticated),
                    )
                    if r.status_code != 200:
                        return
                    parsed = self._parse_campaign((r.json() or {}).get("content") or {}, meta, now)
                    if parsed is not None:
                        campaigns.append(parsed)
                except Exception:
                    return

        await asyncio.gather(*[_load_one(no, meta) for no, meta in list(campaign_nos.items())[:30]])

        if self.account.authenticated and campaigns:
            await self.refresh_progress(campaigns)

        campaigns.sort(key=lambda c: (0 if c.status == CampaignStatus.ACTIVE else 1, c.ends_at or "9999"))
        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        cat_type = str(campaign.extra.get("category_type") or "GAME")
        cat_id = str(campaign.extra.get("category_id") or campaign.game_id or "")
        if not cat_id:
            return []
        url = (
            f"https://api.chzzk.naver.com/service/v1/categories/{quote(cat_type, safe='')}/{quote(cat_id, safe='')}"
            f"/drops-lives?campaignNo={campaign.id}&size=24"
        )
        resp = await self.http_request("GET", url, headers=self._headers())
        if resp.status_code != 200:
            return []
        rows = ((resp.json() or {}).get("content") or {}).get("data") or []
        channels: list[LiveChannel] = []
        for item in rows:
            ch = (item or {}).get("channel") or {}
            cid = str(ch.get("channelId") or "")
            if not cid:
                continue
            cname = str(ch.get("channelName") or cid)
            channels.append(
                LiveChannel(
                    platform=self.name,
                    id=cid,
                    login=cid,
                    display_name=cname,
                    title=str(item.get("liveTitle") or ""),
                    game_name=campaign.game_name,
                    game_id=cat_id,
                    viewers=int(item.get("concurrentUserCount") or 0),
                    is_live=True,
                    drops_enabled=True,
                    url=f"https://chzzk.naver.com/live/{cid}",
                    avatar_url=ch.get("channelImageUrl") or None,
                    stream_id=str(item.get("liveId") or ""),
                )
            )
        channels.sort(key=lambda c: c.viewers, reverse=True)
        return channels

    async def _fetch_live_detail(self, channel_id: str) -> tuple[bool, str | None, str | None]:
        resp = await self.http_request(
            "GET",
            f"https://api.chzzk.naver.com/service/v3/channels/{channel_id}/live-detail",
            headers=self._headers(authenticated=self.account.authenticated),
        )
        if resp.status_code != 200:
            return False, None, None
        content = (resp.json() or {}).get("content") or {}
        if str(content.get("status") or "").upper() != "OPEN":
            return False, None, None
        hls_url: str | None = None
        pb_raw = content.get("livePlaybackJson")
        if pb_raw:
            try:
                pb = json.loads(pb_raw) if isinstance(pb_raw, str) else pb_raw
                for m in pb.get("media") or []:
                    if str(m.get("mediaId") or "").upper() == "HLS" and m.get("path"):
                        hls_url = str(m["path"])
                        break
                if not hls_url and (pb.get("media") or []):
                    hls_url = str(pb["media"][0].get("path") or "") or None
            except Exception:
                hls_url = None
        ch_name = str(((content.get("channel") or {}).get("channelName")) or channel_id)
        return True, hls_url, ch_name

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        cleaned = login.strip().rstrip("/").split("/")[-1]
        if not cleaned:
            return None
        is_open, hls, name = await self._fetch_live_detail(cleaned)
        if not is_open:
            return None
        return LiveChannel(
            platform=self.name,
            id=cleaned,
            login=cleaned,
            display_name=name or cleaned,
            url=f"https://chzzk.naver.com/live/{cleaned}",
            playback_url=hls,
            is_live=True,
        )

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        is_open, hls, _ = await self._fetch_live_detail(channel.id)
        if not is_open:
            return False
        self._current_channel = channel.model_copy(update={"playback_url": hls})
        self._variant_url = None
        self._seen_chunks.clear()
        self._last_detail_at = time.monotonic()
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        ch = self._current_channel
        if ch is None:
            return False, "Aktif CHZZK kanalı yok."
        now_m = time.monotonic()
        if (now_m - self._last_detail_at) >= 90 or not ch.playback_url:
            is_open, hls, _ = await self._fetch_live_detail(ch.id)
            self._last_detail_at = now_m
            if not is_open:
                return False, f"{ch.display_name} yayını kapandı."
            ch = ch.model_copy(update={"playback_url": hls})
            self._current_channel = ch
            self._variant_url = None

        if self.play_video(ch):
            return True, None
        if ch.playback_url:
            if not self._variant_url:
                mr = await self.http_request("GET", ch.playback_url, headers={"User-Agent": USER_AGENT}, check_challenge=False)
                if mr.status_code == 200:
                    lines = [ln.strip() for ln in mr.text.splitlines() if ln.strip() and not ln.startswith("#")]
                    if lines:
                        self._variant_url = urljoin(ch.playback_url, lines[-1])
                elif mr.status_code in (401, 403, 404):
                    self._last_detail_at = NEVER
                    return True, None
            target = self._variant_url or ch.playback_url
            vr = await self.http_request("GET", target, headers={"User-Agent": USER_AGENT}, check_challenge=False)
            if vr.status_code in (401, 403, 404):
                self._variant_url = None
                self._last_detail_at = NEVER
                return True, None
            if vr.status_code == 200:
                segs = [ln.strip() for ln in vr.text.splitlines() if ln.strip() and not ln.startswith("#")]
                if segs:
                    seg = urljoin(target, segs[-1])
                    if seg not in self._seen_chunks:
                        await self.http_request("HEAD", seg, headers={"User-Agent": USER_AGENT}, check_challenge=False)
                        self._seen_chunks.add(seg)
                        if len(self._seen_chunks) > 40:
                            self._seen_chunks.clear()
        return True, None

    async def stop_watch(self) -> None:
        self.stop_video()
        self._current_channel = None
        self._variant_url = None
        self._seen_chunks.clear()

    async def refresh_progress(
        self, campaigns: list[DropCampaign], channel: LiveChannel | None = None
    ) -> tuple[bool, dict[str, int]]:
        if not self.account.authenticated:
            return False, {}
        updates: dict[str, int] = {}
        try:
            r_ch, r_cl = await asyncio.gather(
                self.http_request(
                    "GET",
                    "https://api.chzzk.naver.com/commercial/v2/drops/rewards/challenges",
                    headers=self._headers(authenticated=True),
                ),
                self.http_request(
                    "GET",
                    "https://api.chzzk.naver.com/commercial/v2/drops/rewards/claims",
                    headers=self._headers(authenticated=True),
                ),
            )
            if r_ch.status_code == 401 or r_cl.status_code == 401:
                self.account.authenticated = False
                raise AuthRequiredError("CHZZK oturumu geçersiz.")
            challenges = ((r_ch.json() or {}).get("content") or {}).get("challengeList") or [] if r_ch.status_code == 200 else []
            claims = ((r_cl.json() or {}).get("content") or {}).get("claimList") or [] if r_cl.status_code == 200 else []
            claimed_nos = {str(x.get("rewardNo")) for x in claims if x.get("rewardNo") is not None and str(x.get("claimState") or "").upper() in ("CLAIMED", "COMPLETED", "ISSUED")}
            ready_nos = {str(x.get("rewardNo")) for x in claims if x.get("rewardNo") is not None} - claimed_nos

            for item in challenges:
                rno = str(item.get("rewardNo") or "")
                if rno:
                    updates[rno] = int(item.get("accumWatchMinutes") or 0)
            for camp in campaigns:
                for rw in camp.rewards:
                    if rw.id in claimed_nos:
                        rw.is_claimed = True
                        rw.current_minutes = rw.required_minutes
                    elif rw.id in ready_nos:
                        rw.claim_id = rw.id
                        rw.current_minutes = max(rw.current_minutes, rw.required_minutes)
                    elif rw.id in updates:
                        rw.current_minutes = min(updates[rw.id], rw.required_minutes)
            return True, updates
        except AuthRequiredError:
            raise
        except Exception:
            return False, updates

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        if reward.is_claimed:
            return True, "Ödül zaten alınmış."
        resp = await self.http_request(
            "PUT",
            f"https://api.chzzk.naver.com/commercial/v2/drops/rewards/{reward.id}/claim",
            headers=self._headers(authenticated=True),
        )
        if resp.status_code in (200, 201, 204):
            return True, "CHZZK ödülü başarıyla talep edildi."
        return False, f"CHZZK talep başarısız (HTTP {resp.status_code}): {resp.text[:160]}"
