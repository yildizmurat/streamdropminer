from __future__ import annotations

import asyncio
import base64
import copy
import gzip
import json
import random
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from ..models import (
    CampaignStatus,
    ChannelPreview,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    SubRewardReminder,
    TwitchWatchMode,
    iso_now,
)
from .base import (
    AuthRequiredError,
    PlatformProvider,
    ProviderError,
    slugify_game,
)


@dataclass(frozen=True)
class TwitchClientProfile:
    key: str
    client_url: str
    client_id: str
    user_agent: str


CLIENT_PROFILES: dict[str, TwitchClientProfile] = {
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": TwitchClientProfile(
        key="ANDROID_APP",
        client_url="https://www.twitch.tv",
        client_id="kd1unb4b3q4t58fwlpcbzcbnm76a8fp",
        user_agent=(
            "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) "
            "tv.twitch.android.app/31.8.0/3108006"
        ),
    ),
    "kimne78kx3ncx6brgo4mv6wki5h1ko": TwitchClientProfile(
        key="WEB",
        client_url="https://www.twitch.tv",
        client_id="kimne78kx3ncx6brgo4mv6wki5h1ko",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        ),
    ),
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": TwitchClientProfile(
        key="MOBILE_WEB",
        client_url="https://m.twitch.tv",
        client_id="r8s4dac0uhzifbpu9sjdiwzctle17ff",
        user_agent=(
            "Mozilla/5.0 (Linux; Android 16; SM-S911B) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
        ),
    ),
    "ue6666qo983tsx6so1t0vnawi233wa": TwitchClientProfile(
        key="SMARTBOX",
        client_url="https://android.tv.twitch.tv",
        client_id="ue6666qo983tsx6so1t0vnawi233wa",
        user_agent=(
            "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        ),
    ),
}

DEFAULT_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"

# Persisted GQL operasyonları (DevilXD/TwitchDropsMiner MIT referansıyla uyumlu)
GQL_OPS: dict[str, dict[str, Any]] = {
    "Inventory": {
        "operationName": "Inventory",
        "sha256": "8337eb8541b314040b0edde0c09c5c7a2783ba1960aa9edfbf3bac16d0fec404",
        "variables": {"fetchRewardCampaigns": False},
    },
    "Campaigns": {
        "operationName": "ViewerDropsDashboard",
        "sha256": "c16bb890cc8ce7647a96ee69cd313d423a378a3dedadf630a1017cde18975feb",
        "variables": {"fetchRewardCampaigns": False},
    },
    "CampaignDetails": {
        "operationName": "DropCampaignDetails",
        "sha256": "039277bf98f3130929262cc7c6efd9c141ca3749cb6dca442fc8ead9a53f77c1",
        "variables": {},
    },
    "ClaimDrop": {
        "operationName": "DropsPage_ClaimDropRewards",
        "sha256": "a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930",
        "variables": {},
    },
    "CurrentDrop": {
        "operationName": "DropCurrentSessionContext",
        "sha256": "4d06b702d25d652afb9ef835d2a550031f1cf762b193523a92166f40ea3d142b",
        "variables": {"channelLogin": ""},
    },
    "GetStreamInfo": {
        "operationName": "VideoPlayerStreamInfoOverlayChannel",
        "sha256": "198492e0857f6aedead9665c81c5a06d67b25b58034649687124083ff288597d",
        "variables": {},
    },
    "AvailableDrops": {
        "operationName": "DropsHighlightService_AvailableDrops",
        "sha256": "782dad0f032942260171d2d80a654f88bdd0c5a9dddc392e9bc92218a0f42d20",
        "variables": {},
    },
    "PlaybackAccessToken": {
        "operationName": "PlaybackAccessToken",
        "sha256": "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9",
        "variables": {
            "isLive": True,
            "isVod": False,
            "platform": "web",
            "playerType": "site",
            "vodID": "",
        },
    },
    "GameDirectory": {
        "operationName": "DirectoryPage_Game",
        "sha256": "86bcceb4e8b1a51256ff8eed8bd8aae4acacf80d737efe904f84f3aeadf8cafd",
        "variables": {
            "limit": 24,
            "imageWidth": 50,
            "includeCostreaming": False,
            "options": {
                "broadcasterLanguages": [],
                "freeformTags": None,
                "includeRestricted": ["SUB_ONLY_LIVE"],
                "recommendationsContext": {"platform": "web"},
                "sort": "RELEVANCE",
                "systemFilters": [],
                "tags": [],
                "requestID": "JIRA-VXP-2397",
            },
            "sortTypeIsRecency": False,
        },
    },
    "SlugRedirect": {
        "operationName": "DirectoryGameRedirect",
        "sha256": "1f0300090caceec51f33c5e20647aceff9017f740f223c3c532ba6fa59f6b6cc",
        "variables": {},
    },
    "ChannelPointsContext": {
        "operationName": "ChannelPointsContext",
        "sha256": "374314de591e69925fce3ddc2bcf085796f56ebb8cad67a0daa3165c03adc345",
        "variables": {},
    },
    "ClaimCommunityPoints": {
        "operationName": "ClaimCommunityPoints",
        "sha256": "46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0",
        "variables": {},
    },
}

_BOX_ART_DIM_RE = re.compile(r"-\{width\}x\{height\}|-\d+x\d+(?=\.[a-zA-Z]+$)")


def _deep_merge(primary: Any, secondary: Any) -> Any:
    if isinstance(primary, dict) and isinstance(secondary, dict):
        merged = dict(secondary)
        for key, value in primary.items():
            if key in merged and isinstance(value, dict) and isinstance(merged[key], dict):
                merged[key] = _deep_merge(value, merged[key])
            elif value is not None:
                merged[key] = value
        return merged
    return primary if primary is not None else secondary


def _build_gql(op_key: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = GQL_OPS[op_key]
    merged_vars = copy.deepcopy(spec.get("variables", {}))
    if variables:
        merged_vars = _deep_merge(variables, merged_vars)
    return {
        "operationName": spec["operationName"],
        "variables": merged_vars,
        "extensions": {
            "persistedQuery": {
                "version": 1,
                "sha256Hash": spec["sha256"],
            }
        },
    }


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _clean_box_art(url: str | None) -> str | None:
    if not url:
        return None
    return _BOX_ART_DIM_RE.sub("-285x380", url)


def _chunked(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class TwitchProvider(PlatformProvider):
    """
    Twitch Drop sağlayıcısı.
    Video indirmeden HLS alt oynatma listesine ve parçalarına HTTP HEAD istekleri
    göndererek (isteğe bağlı olarak GQL minute-watched ile birlikte) drop ilerletir.
    """

    name = "twitch"
    display_name = "Twitch"
    accent_color = "#9146FF"
    supports_public_campaigns = False
    capabilities = ["hls_head", "gql_spade", "auto_claim", "browser_login", "token_login"]
    tier = "full"
    tagline = "Tam kampanya keşfi, ilerleme takibi ve otomatik ödül alma (HLS HEAD)."

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "token", "label": "Twitch OAuth / auth-token", "placeholder": "auth-token çerezi veya OAuth belirteci"},
            ],
            "steps": [
                "Masaüstünde Tarayıcı Penceresiyle Giriş Yap butonunu kullanın (TwitchDropsMiner uyumlu Android OAuth token üretir).",
                "Ekransız cihazda Chrome/Firefox eklentisi veya Android uygulamasıyla tek tıkla aktarabilirsiniz.",
                "Manuel: twitch.tv → F12 → Application → Cookies → auth-token değerini kopyalayın.",
            ],
            "cookie_domains": ["twitch.tv"],
            "login_url": "https://www.twitch.tv/login?client_id=kd1unb4b3q4t58fwlpcbzcbnm76a8fp&redirect_params=client_id%3Dkd1unb4b3q4t58fwlpcbzcbnm76a8fp%26redirect_uri%3Dhttps%253A%252F%252Fwww.twitch.tv%252F%26response_type%3Dtoken",
        }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._gql_sem = asyncio.Semaphore(5)
        self._session_id = secrets.token_hex(8)
        self._current_channel: LiveChannel | None = None
        self._current_campaign: DropCampaign | None = None
        self._variant_playlist_url: str | None = None
        self._playlist_fetched_at: float = 0.0
        self._last_spade_at: float = 0.0
        self._seen_chunks: set[str] = set()

    def _profile(self) -> TwitchClientProfile:
        cid = self.session_data.get("client_id") or DEFAULT_ANDROID_CLIENT_ID
        if cid in CLIENT_PROFILES:
            return CLIENT_PROFILES[cid]
        return TwitchClientProfile(
            key="CUSTOM",
            client_url="https://www.twitch.tv",
            client_id=cid,
            user_agent=CLIENT_PROFILES[DEFAULT_ANDROID_CLIENT_ID].user_agent,
        )

    def _access_token(self) -> str:
        return str(self.session_data.get("access_token") or "").strip()

    def _device_id(self) -> str:
        did = self.session_data.get("device_id")
        if not did:
            did = secrets.token_hex(16)
            self.session_data["device_id"] = did
        return str(did)

    def _gql_headers(self) -> dict[str, str]:
        token = self._access_token()
        if not token:
            raise AuthRequiredError("Twitch oturumu açık değil.")
        prof = self._profile()
        return {
            "Accept": "application/json",
            "Accept-Language": "en-US",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Client-Id": prof.client_id,
            "Client-Session-Id": self._session_id,
            "X-Device-Id": self._device_id(),
            "Origin": prof.client_url,
            "Referer": prof.client_url,
            "User-Agent": prof.user_agent,
            "Authorization": f"OAuth {token}",
        }

    def get_watch_mode_label(self) -> str:
        if self.config.twitch_watch_mode == TwitchWatchMode.HLS_HEAD_AND_SPADE:
            return "HLS HEAD + Spade"
        return "HLS HEAD (Sıfır Video)"

    def get_watch_interval_seconds(self) -> int:
        return self.config.twitch_watch_interval_seconds

    def has_saved_credentials(self) -> bool:
        return bool(self._access_token())

    async def validate_session(self) -> PlatformAccount:
        token = self._access_token()
        if not token:
            self.account = PlatformAccount(platform=self.name, authenticated=False)
            return self.account

        resp = await self.http_request(
            "GET",
            "https://id.twitch.tv/oauth2/validate",
            headers={"Authorization": f"OAuth {token}", "Accept": "application/json"},
            check_challenge=False,
        )
        if resp.status_code == 401:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Twitch token geçersiz veya süresi dolmuş.",
            )
            return self.account
        if resp.status_code != 200:
            raise ProviderError(f"Twitch doğrulama hatası (HTTP {resp.status_code}).")

        data = resp.json()
        client_id = str(data.get("client_id") or "")
        user_id = str(data.get("user_id") or "")
        login = str(data.get("login") or "")
        if not user_id:
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Twitch kullanıcı kimliği alınamadı.",
            )
            return self.account

        self.session_data["client_id"] = client_id
        self.session_data["user_id"] = user_id
        self.session_data["login"] = login
        self._device_id()
        self.persist_session()

        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=user_id,
            username=login,
            display_name=login,
            client_id=client_id,
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        token = str(payload.get("token") or payload.get("access_token") or "").strip()
        if token.lower().startswith("oauth "):
            token = token[6:].strip()
        if not token:
            raise AuthRequiredError("Geçerli bir Twitch OAuth / auth-token girmelisiniz.")
        backup = dict(self.session_data)
        self.session_data = {"access_token": token}
        if payload.get("device_id"):
            self.session_data["device_id"] = str(payload["device_id"])
        try:
            account = await self.validate_session()
        except Exception:
            self.session_data = backup
            raise
        if not account.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(account.error or "Twitch token doğrulanamadı.")
        self.log("INFO", f"Giriş başarılı: {account.username} (istemci: {self._profile().key}).")
        return account

    async def _gql_request(self, ops: dict[str, Any] | list[dict[str, Any]]) -> Any:
        headers = self._gql_headers()
        last_err: str = "Bilinmeyen GQL hatası"
        for attempt in range(3):
            async with self._gql_sem:
                resp = await self.http_request(
                    "POST",
                    "https://gql.twitch.tv/gql",
                    headers=headers,
                    json_body=ops,
                    timeout=20.0,
                )
            if resp.status_code == 401:
                self.account.authenticated = False
                raise AuthRequiredError("Twitch oturumu geçersiz (HTTP 401). Tekrar giriş yapın.")
            if resp.status_code >= 500 and attempt < 2:
                await asyncio.sleep(2 ** attempt)
                continue
            if resp.status_code != 200:
                raise ProviderError(f"Twitch GQL HTTP {resp.status_code}")

            body = resp.json()
            items = body if isinstance(body, list) else [body]
            retry = False
            for item in items:
                for err in item.get("errors") or []:
                    msg = str(err.get("message") or "")
                    last_err = msg
                    if msg in ("service error", "PersistedQueryNotFound") and attempt < 1:
                        retry = True
                        break
                    if msg in ("failed integrity check", "unauthenticated"):
                        if msg == "unauthenticated":
                            self.account.authenticated = False
                            raise AuthRequiredError("Twitch GQL yetkilendirme reddedildi.")
                        raise ProviderError(
                            "Twitch GQL bütünlük kontrolü (integrity) reddedildi. "
                            "Tarayıcı penceresinden ANDROID istemcisiyle tekrar giriş yapmayı deneyin."
                        )
                if retry:
                    break
            if retry:
                await asyncio.sleep(2.5)
                continue
            for item in items:
                for err in item.get("errors") or []:
                    msg = str(err.get("message") or "")
                    if msg and msg not in ("service error", "server error"):
                        op_name = (item.get("extensions") or {}).get("operationName") or "?"
                        self.log("WARNING", f"Twitch GQL uyarısı ({op_name}): {msg}")
            return body
        raise ProviderError(f"Twitch GQL isteği başarısız: {last_err}")

    def _parse_campaign(
        self,
        raw: dict[str, Any],
        claimed_benefits: dict[str, datetime | None],
        now: datetime,
    ) -> DropCampaign | None:
        game = raw.get("game")
        if not isinstance(game, dict) or not game.get("id"):
            return None

        starts_at_str = raw.get("startAt")
        ends_at_str = raw.get("endAt")
        starts_at = _parse_iso(starts_at_str)
        ends_at = _parse_iso(ends_at_str)
        raw_status = str(raw.get("status") or "").upper()
        if raw_status == "EXPIRED" or (ends_at is not None and ends_at <= now):
            status = CampaignStatus.EXPIRED
        elif starts_at is not None and starts_at > now:
            status = CampaignStatus.UPCOMING
        else:
            status = CampaignStatus.ACTIVE

        self_edge = raw.get("self") or {}
        is_linked = bool(self_edge.get("isAccountConnected", False))
        link_url = raw.get("accountLinkURL") or None

        allow = raw.get("allow") or {}
        acl_channels = allow.get("channels") if allow.get("isEnabled", True) else None
        allowed_logins: list[str] = []
        allowed_ids: list[str] = []
        allowed_channels: list[ChannelPreview] = []
        if isinstance(acl_channels, list) and acl_channels:
            for ch in acl_channels:
                if not isinstance(ch, dict):
                    continue
                ch_login = ch.get("name") or ch.get("login")
                ch_id = ch.get("id")
                if ch_login:
                    login_l = str(ch_login).lower()
                    allowed_logins.append(login_l)
                    allowed_channels.append(
                        ChannelPreview(
                            id=str(ch_id) if ch_id is not None else "",
                            login=login_l,
                            display_name=str(ch.get("displayName") or ch_login),
                            avatar_url=ch.get("profileImageURL") or None,
                            url=f"https://www.twitch.tv/{login_l}",
                        )
                    )
                if ch_id is not None:
                    allowed_ids.append(str(ch_id))

        rewards: list[DropReward] = []
        for drop_raw in raw.get("timeBasedDrops") or []:
            if not isinstance(drop_raw, dict):
                continue
            benefits = drop_raw.get("benefitEdges") or []
            benefit_names: list[str] = []
            first_img: str | None = None
            has_badge_emote = False
            benefit_ids: list[str] = []
            for edge in benefits:
                b = (edge or {}).get("benefit") or {}
                if not b:
                    continue
                b_id = b.get("id")
                if b_id:
                    benefit_ids.append(str(b_id))
                if b.get("name"):
                    benefit_names.append(str(b["name"]))
                if not first_img and b.get("imageAssetURL"):
                    first_img = str(b["imageAssetURL"])
                dist = str(b.get("distributionType") or "").upper()
                if dist in ("BADGE", "EMOTE", "DIRECT_ENTITLEMENT"):
                    if dist in ("BADGE", "EMOTE"):
                        has_badge_emote = True

            drop_self = drop_raw.get("self") or {}
            claim_id = drop_self.get("dropInstanceID") or None
            is_claimed = bool(drop_self.get("isClaimed", False))
            d_start = _parse_iso(drop_raw.get("startAt"))
            d_end = _parse_iso(drop_raw.get("endAt"))
            if not is_claimed and benefit_ids and d_start and d_end:
                if all(
                    (dt := claimed_benefits.get(bid)) is not None and d_start <= dt < d_end
                    for bid in benefit_ids
                ):
                    is_claimed = True

            req_min = int(drop_raw.get("requiredMinutesWatched") or 0)
            cur_min = req_min if is_claimed else int(drop_self.get("currentMinutesWatched") or 0)
            if not claim_id and not is_claimed and req_min > 0 and cur_min >= req_min and self.account.user_id:
                claim_id = f"{self.account.user_id}#{raw['id']}#{drop_raw['id']}"

            pre_ids = [str(p["id"]) for p in (drop_raw.get("preconditionDrops") or []) if isinstance(p, dict) and p.get("id")]
            label = ", ".join(benefit_names) if benefit_names else str(drop_raw.get("name") or "Ödül")
            rewards.append(
                DropReward(
                    id=str(drop_raw["id"]),
                    campaign_id=str(raw["id"]),
                    platform=self.name,
                    name=label,
                    image_url=first_img,
                    required_minutes=req_min,
                    current_minutes=min(cur_min, req_min) if req_min > 0 else cur_min,
                    is_claimed=is_claimed,
                    claim_id=str(claim_id) if claim_id else None,
                    is_badge_or_emote=has_badge_emote,
                    precondition_ids=pre_ids,
                    starts_at=drop_raw.get("startAt"),
                    ends_at=drop_raw.get("endAt"),
                )
            )

        if not rewards and status != CampaignStatus.UPCOMING:
            return None

        # Rozet/emote kampanyaları oyun hesabı bağlantısı gerektirmez
        if rewards and all(r.is_badge_or_emote for r in rewards):
            is_linked = True

        game_name = str(game.get("displayName") or game.get("name") or "Bilinmeyen Oyun")
        game_slug = str(game.get("slug") or slugify_game(game_name))
        return DropCampaign(
            id=str(raw["id"]),
            platform=self.name,
            name=str(raw.get("name") or game_name),
            game_name=game_name,
            game_id=str(game["id"]),
            game_slug=game_slug,
            image_url=_clean_box_art(game.get("boxArtURL")),
            status=status,
            starts_at=starts_at_str,
            ends_at=ends_at_str,
            is_account_linked=is_linked,
            account_link_url=link_url,
            is_general=len(allowed_logins) == 0,
            allowed_channel_logins=allowed_logins,
            allowed_channel_ids=allowed_ids,
            allowed_channels=allowed_channels,
            rewards=rewards,
        )

    def _parse_reward_campaign(self, raw: dict[str, Any], now: datetime) -> SubRewardReminder | None:
        if not isinstance(raw, dict) or not raw.get("id"):
            return None
        starts_str = raw.get("startsAt") or raw.get("startAt")
        ends_str = raw.get("endsAt") or raw.get("endAt")
        starts_at = _parse_iso(starts_str)
        ends_at = _parse_iso(ends_str)
        raw_status = str(raw.get("status") or "").upper()
        if raw_status == "EXPIRED" or (ends_at is not None and ends_at <= now):
            return None
        status = CampaignStatus.UPCOMING if (starts_at is not None and starts_at > now) else CampaignStatus.ACTIVE

        game = raw.get("game") if isinstance(raw.get("game"), dict) else {}
        brand = str(raw.get("brand") or "").strip()
        game_name = str(game.get("displayName") or game.get("name") or brand or "").strip()
        name = str(raw.get("name") or game_name or "Twitch Ödül Kampanyası").strip()
        summary = str(raw.get("summary") or raw.get("instructions") or "").strip()

        img_node = raw.get("image")
        image_url: str | None = None
        if isinstance(img_node, dict):
            image_url = img_node.get("image1xURL") or img_node.get("image2xURL") or img_node.get("url")
        elif isinstance(img_node, str):
            image_url = img_node
        if not image_url:
            image_url = raw.get("imageURL") or _clean_box_art(game.get("boxArtURL"))

        unlock = raw.get("unlockRequirements") if isinstance(raw.get("unlockRequirements"), dict) else {}
        req_subs = int(
            unlock.get("subsGoal")
            or raw.get("subsGoal")
            or raw.get("requiredCount")
            or raw.get("threshold")
            or 0
        )

        reward_names: list[str] = []
        for rw in raw.get("rewards") or []:
            if isinstance(rw, dict) and rw.get("name"):
                reward_names.append(str(rw["name"]))
                if not image_url and isinstance(rw.get("image"), dict):
                    image_url = rw["image"].get("image1xURL") or rw["image"].get("url")
                if not req_subs and rw.get("subsGoal"):
                    req_subs = int(rw.get("subsGoal") or 0)
        for edge in raw.get("benefitEdges") or []:
            b = (edge or {}).get("benefit") or {}
            if b.get("name"):
                reward_names.append(str(b["name"]))

        lower_blob = f"{name} {summary}".lower()
        if "gift" in lower_blob or "hediye" in lower_blob:
            rule_type = "gift_sub"
            rule_label = f"{req_subs} Hediye Abonelik" if req_subs > 0 else "Hediye Abonelik / Abonelik"
        elif "sub" in lower_blob or "abone" in lower_blob or req_subs > 0:
            rule_type = "support_streamer"
            rule_label = f"{req_subs} Abonelik (Support a Streamer)" if req_subs > 0 else "Abonelik / Support a Streamer"
        else:
            rule_type = "support_streamer"
            rule_label = "Ödül Kampanyası (Abonelik / Etkinlik)"

        return SubRewardReminder(
            id=f"twitch:{raw['id']}",
            platform=self.name,
            name=name,
            game_name=game_name or brand or "Twitch",
            brand=brand,
            summary=summary[:400],
            image_url=str(image_url) if image_url else None,
            rule_type=rule_type,
            rule_label=rule_label,
            required_subs=req_subs,
            reward_names=list(dict.fromkeys(reward_names)),
            status=status,
            starts_at=str(starts_str) if starts_str else None,
            ends_at=str(ends_str) if ends_str else None,
            external_url=raw.get("externalURL") or "https://www.twitch.tv/drops/campaigns",
            about_url=raw.get("aboutURL") or None,
            is_sitewide=bool(raw.get("isSitewide", False)),
        )

    async def fetch_campaigns(self) -> list[DropCampaign]:
        if not self.account.authenticated:
            await self.validate_session()
        if not self.account.authenticated:
            raise AuthRequiredError("Twitch kampanyaları için giriş yapmalısınız.")

        fetch_rw = bool(getattr(self.config, "remind_sub_rewards", True))
        try:
            inv_resp, camp_resp = await asyncio.gather(
                self._gql_request(_build_gql("Inventory", {"fetchRewardCampaigns": fetch_rw})),
                self._gql_request(_build_gql("Campaigns", {"fetchRewardCampaigns": fetch_rw})),
            )
        except ProviderError:
            if not fetch_rw:
                raise
            inv_resp, camp_resp = await asyncio.gather(
                self._gql_request(_build_gql("Inventory", {"fetchRewardCampaigns": False})),
                self._gql_request(_build_gql("Campaigns", {"fetchRewardCampaigns": False})),
            )

        current_user_inv = (inv_resp.get("data") or {}).get("currentUser") or {}
        inventory = current_user_inv.get("inventory") or {}
        ongoing = inventory.get("dropCampaignsInProgress") or []
        claimed_benefits: dict[str, datetime | None] = {}
        for b in inventory.get("gameEventDrops") or []:
            if isinstance(b, dict) and b.get("id"):
                claimed_benefits[str(b["id"])] = _parse_iso(b.get("lastAwardedAt"))

        merged_raw: dict[str, dict[str, Any]] = {}
        for c in ongoing:
            if isinstance(c, dict) and c.get("id"):
                merged_raw[str(c["id"])] = c

        current_user_camp = (camp_resp.get("data") or {}).get("currentUser") or {}
        now_sub = datetime.now(timezone.utc)
        sub_map: dict[str, SubRewardReminder] = {}
        raw_reward_camps: list[Any] = []
        raw_reward_camps.extend(current_user_camp.get("rewardCampaignsAvailableToUser") or [])
        raw_reward_camps.extend(current_user_inv.get("rewardCampaignsAvailableToUser") or [])
        raw_reward_camps.extend(inventory.get("rewardCampaigns") or [])
        raw_reward_camps.extend(inventory.get("availableRewards") or [])
        for rc in raw_reward_camps:
            parsed_rc = self._parse_reward_campaign(rc, now_sub)
            if parsed_rc is not None:
                sub_map[parsed_rc.id] = parsed_rc
        self.last_sub_rewards = list(sub_map.values())
        available_list = current_user_camp.get("dropCampaigns") or []
        available_map: dict[str, dict[str, Any]] = {}
        expired_added = 0
        for c in available_list:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            cid = str(c["id"])
            st = str(c.get("status") or "").upper()
            if st in ("ACTIVE", "UPCOMING"):
                available_map[cid] = c
            elif cid not in merged_raw and expired_added < 30 and c.get("game"):
                # Süresi dolmuş/pasif kampanyaları da ek GQL yükü yaratmadan listeye dahil et
                merged_raw[cid] = c
                expired_added += 1

        channel_login_var = str(self.account.user_id or self.account.username or "")
        for batch_ids in _chunked(list(available_map.keys()), 20):
            ops = [
                _build_gql("CampaignDetails", {"channelLogin": channel_login_var, "dropID": cid})
                for cid in batch_ids
            ]
            try:
                details_list = await self._gql_request(ops)
            except ProviderError as exc:
                self.log("WARNING", f"Bazı Twitch kampanya detayları alınamadı: {exc}")
                continue
            for item in details_list if isinstance(details_list, list) else [details_list]:
                dc = ((item.get("data") or {}).get("user") or {}).get("dropCampaign")
                if not isinstance(dc, dict) or not dc.get("id"):
                    continue
                cid = str(dc["id"])
                combined = _deep_merge(available_map.get(cid, {}), dc)
                if cid in merged_raw:
                    # Ödüllerin self (ilerleme/claim) alanlarını koru
                    existing_drops = {
                        str(d["id"]): d
                        for d in (merged_raw[cid].get("timeBasedDrops") or [])
                        if isinstance(d, dict) and d.get("id")
                    }
                    new_drops = []
                    for d in combined.get("timeBasedDrops") or []:
                        did = str(d.get("id") or "")
                        if did in existing_drops:
                            new_drops.append(_deep_merge(existing_drops[did], d))
                        else:
                            new_drops.append(d)
                    if new_drops:
                        combined["timeBasedDrops"] = new_drops
                    merged_raw[cid] = _deep_merge(merged_raw[cid], combined)
                    if new_drops:
                        merged_raw[cid]["timeBasedDrops"] = new_drops
                else:
                    merged_raw[cid] = combined

        # Details sorgusu atlanan/boş dönen UPCOMING kampanyalar da kaybolmasın
        for cid, raw_c in available_map.items():
            if cid not in merged_raw and raw_c.get("game"):
                merged_raw[cid] = raw_c

        now = datetime.now(timezone.utc)
        campaigns: list[DropCampaign] = []
        for raw in merged_raw.values():
            parsed = self._parse_campaign(raw, claimed_benefits, now)
            if parsed is None and raw.get("game") and str(raw.get("status") or "").upper() == "EXPIRED":
                g = raw.get("game") or {}
                if isinstance(g, dict) and g.get("id"):
                    gname = str(g.get("displayName") or g.get("name") or "Twitch")
                    campaigns.append(
                        DropCampaign(
                            id=str(raw["id"]),
                            platform=self.name,
                            name=str(raw.get("name") or gname),
                            game_name=gname,
                            game_id=str(g["id"]),
                            image_url=_clean_box_art(g.get("boxArtURL")),
                            status=CampaignStatus.EXPIRED,
                            starts_at=raw.get("startAt"),
                            ends_at=raw.get("endAt"),
                            is_account_linked=bool((raw.get("self") or {}).get("isAccountConnected", False)),
                            account_link_url=raw.get("accountLinkURL") or None,
                            rewards=[],
                        )
                    )
                continue
            if parsed is not None:
                campaigns.append(parsed)

        campaigns.sort(
            key=lambda c: (
                0 if c.status == CampaignStatus.ACTIVE else (1 if c.status == CampaignStatus.UPCOMING else 2),
                0 if c.is_account_linked else 1,
                c.ends_at or "9999",
            )
        )
        return campaigns

    async def _bulk_stream_info(self, logins: list[str]) -> list[LiveChannel]:
        live: list[LiveChannel] = []
        for batch in _chunked(logins[:60], 20):
            ops = [_build_gql("GetStreamInfo", {"channel": login}) for login in batch]
            try:
                results = await self._gql_request(ops)
            except ProviderError as exc:
                self.log("WARNING", f"Kanal durumu toplu sorgusu başarısız: {exc}")
                continue
            res_list = results if isinstance(results, list) else [results]
            for req_login, item in zip(batch, res_list):
                user = (item.get("data") or {}).get("user")
                if not isinstance(user, dict) or not user.get("stream"):
                    continue
                stream = user["stream"]
                settings = user.get("broadcastSettings") or {}
                game = settings.get("game") or {}
                login = str(user.get("login") or req_login or "").lower()
                uid = user.get("id")
                if not login or not uid:
                    continue
                live.append(
                    LiveChannel(
                        platform=self.name,
                        id=str(uid),
                        login=login,
                        display_name=str(user.get("displayName") or login),
                        title=str(settings.get("title") or ""),
                        game_name=str(game.get("displayName") or game.get("name") or ""),
                        game_id=str(game["id"]) if game.get("id") else None,
                        viewers=int(stream.get("viewersCount") or 0),
                        is_live=True,
                        drops_enabled=True,
                        url=f"https://www.twitch.tv/{login}",
                        stream_id=str(stream["id"]) if stream.get("id") else None,
                    )
                )
        live.sort(key=lambda c: c.viewers, reverse=True)
        return live

    async def _resolve_slug(self, game_name: str, fallback_slug: str) -> str:
        try:
            resp = await self._gql_request(_build_gql("SlugRedirect", {"name": game_name}))
            game = (resp.get("data") or {}).get("game")
            if isinstance(game, dict) and game.get("slug"):
                return str(game["slug"])
        except ProviderError:
            pass
        return fallback_slug

    async def _filter_by_available_drops(
        self, channels: list[LiveChannel], campaign: DropCampaign
    ) -> list[LiveChannel]:
        """DropsHighlightService_AvailableDrops ile kanalın gerçekten bu kampanyayı verdiğini doğrular."""
        if not channels:
            return []
        verified: list[LiveChannel] = []
        for batch in _chunked(channels[:30], 15):
            ops = [_build_gql("AvailableDrops", {"channelID": str(ch.id)}) for ch in batch]
            try:
                results = await self._gql_request(ops)
            except ProviderError:
                return channels
            res_list = results if isinstance(results, list) else [results]
            for ch, item in zip(batch, res_list):
                v_camps = (((item.get("data") or {}).get("channel") or {}).get("viewerDropCampaigns")) or []
                ids = {str(vc.get("id") or "") for vc in v_camps if isinstance(vc, dict)}
                if campaign.id in ids:
                    ch.drops_enabled = True
                    verified.append(ch)
                elif not ids:
                    ch.drops_enabled = False
        return verified

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        if not campaign.is_general and campaign.allowed_channel_logins:
            channels = await self._bulk_stream_info(campaign.allowed_channel_logins)
            if campaign.game_id:
                matching = [c for c in channels if c.game_id == campaign.game_id]
                if matching:
                    channels = matching
            if getattr(self.config, "available_drops_check", False) and channels:
                verified = await self._filter_by_available_drops(channels, campaign)
                if verified:
                    return verified
            return channels

        slug = campaign.game_slug or slugify_game(campaign.game_name)
        cq = int(getattr(self.config, "connection_quality", 1) or 1)
        limit = min(80, max(24, cq * 16))
        pref_langs = [str(x).upper() for x in (getattr(self.config, "broadcaster_languages", None) or []) if str(x).strip()]
        lang_attempts = [pref_langs, []] if pref_langs else [[]]

        for langs in lang_attempts:
            for filters in (["DROPS_ENABLED"], []):
                resp = await self._gql_request(
                    _build_gql(
                        "GameDirectory",
                        {
                            "limit": limit,
                            "slug": slug,
                            "options": {"systemFilters": filters, "broadcasterLanguages": langs},
                        },
                    )
                )
                game_node = (resp.get("data") or {}).get("game")
                if game_node is None and filters == ["DROPS_ENABLED"] and not langs:
                    resolved = await self._resolve_slug(campaign.game_name, slug)
                    if resolved != slug:
                        slug = resolved
                        continue
                    return []
                if not isinstance(game_node, dict):
                    continue
                edges = ((game_node.get("streams") or {}).get("edges")) or []
                channels: list[LiveChannel] = []
                for edge in edges:
                    node = (edge or {}).get("node") or {}
                    broadcaster = node.get("broadcaster") or {}
                    if not broadcaster or not broadcaster.get("login"):
                        continue
                    login = str(broadcaster["login"]).lower()
                    g = node.get("game") or {}
                    channels.append(
                        LiveChannel(
                            platform=self.name,
                            id=str(broadcaster["id"]),
                            login=login,
                            display_name=str(broadcaster.get("displayName") or login),
                            title=str(node.get("title") or ""),
                            game_name=str(g.get("displayName") or g.get("name") or campaign.game_name),
                            game_id=str(g["id"]) if g.get("id") else campaign.game_id,
                            viewers=int(node.get("viewersCount") or 0),
                            is_live=True,
                            drops_enabled=bool(filters),
                            url=f"https://www.twitch.tv/{login}",
                            stream_id=str(node["id"]) if node.get("id") else None,
                        )
                    )
                if channels:
                    if getattr(self.config, "available_drops_check", False):
                        verified = await self._filter_by_available_drops(channels, campaign)
                        if verified:
                            return verified
                        continue
                    return channels
        return []

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        cleaned = login.strip().lower().removeprefix("https://www.twitch.tv/").removeprefix("https://twitch.tv/").strip("/")
        if not cleaned:
            return None
        found = await self._bulk_stream_info([cleaned])
        return found[0] if found else None

    async def _fetch_variant_playlist(self, channel: LiveChannel) -> str | None:
        resp = await self._gql_request(_build_gql("PlaybackAccessToken", {"login": channel.login}))
        token_data = (resp.get("data") or {}).get("streamPlaybackAccessToken")
        if not isinstance(token_data, dict):
            return None
        value = quote(str(token_data.get("value") or ""), safe="")
        sig = quote(str(token_data.get("signature") or ""), safe="")
        if not value or not sig:
            return None
        master_url = (
            f"https://usher.ttvnw.net/api/channel/hls/{channel.login}.m3u8"
            f"?sig={sig}&token={value}&p={random.randint(100000, 999999)}"
        )
        m_resp = await self.http_request(
            "GET",
            master_url,
            headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
            check_challenge=False,
        )
        if m_resp.status_code >= 400:
            return None
        lines = [line.strip() for line in m_resp.text.splitlines() if line.strip() and line.strip().startswith("http")]
        if not lines:
            return None
        # Son URL genellikle en düşük bant genişliğine sahip akıştır (audio_only / 160p)
        return lines[-1]

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        self._current_channel = channel
        self._current_campaign = campaign
        self._seen_chunks.clear()
        self._last_spade_at = 0.0
        variant = await self._fetch_variant_playlist(channel)
        if not variant:
            self._current_channel = None
            self._current_campaign = None
            return False
        self._variant_playlist_url = variant
        self._playlist_fetched_at = time.monotonic()
        return True

    async def _send_spade_gql(self, channel: LiveChannel) -> None:
        if not channel.stream_id or not self.account.user_id:
            return
        payload = [
            {
                "event": "minute-watched",
                "properties": {
                    "broadcast_id": str(channel.stream_id),
                    "channel_id": str(channel.id),
                    "channel": channel.login,
                    "client_time": iso_now(),
                    "game": channel.game_name or "",
                    "game_id": str(channel.game_id or ""),
                    "hidden": False,
                    "is_live": True,
                    "live": True,
                    "logged_in": True,
                    "minutes_logged": 1,
                    "muted": False,
                    "user_id": self.account.user_id,
                },
            }
        ]
        compressed = gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        b64_data = base64.b64encode(compressed).decode("ascii")
        op = {
            "query": (
                "mutation SendEvents($input: SendSpadeEventsInput!) "
                "{ sendSpadeEvents(input: $input) { statusCode } }"
            ),
            "variables": {
                "input": {
                    "data": b64_data,
                    "repository": "twilight",
                    "encoding": "GZIP_B64",
                }
            },
        }
        try:
            await self._gql_request(op)
        except ProviderError as exc:
            self.log("DEBUG", f"Spade GQL sinyali atlandı: {exc}")

    async def tick_watch(self) -> tuple[bool, str | None]:
        channel = self._current_channel
        if channel is None:
            return False, "Aktif kanal yok."

        # 12 dakikada bir veya yoksa HLS variant URL'sini yenile
        if not self._variant_playlist_url or (time.monotonic() - self._playlist_fetched_at) > 720:
            refreshed = await self._fetch_variant_playlist(channel)
            if not refreshed:
                return False, f"{channel.display_name} yayını kapalı veya erişilemiyor."
            self._variant_playlist_url = refreshed
            self._playlist_fetched_at = time.monotonic()

        pl_resp = await self.http_request(
            "GET",
            self._variant_playlist_url,
            headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
            check_challenge=False,
        )
        if pl_resp.status_code in (401, 403):
            refreshed = await self._fetch_variant_playlist(channel)
            if not refreshed:
                return False, "HLS oynatma belirteci yenilenemedi."
            self._variant_playlist_url = refreshed
            self._playlist_fetched_at = time.monotonic()
            pl_resp = await self.http_request(
                "GET",
                self._variant_playlist_url,
                headers={"User-Agent": self._profile().user_agent, "Connection": "close"},
                check_challenge=False,
            )

        if pl_resp.status_code >= 400:
            self._variant_playlist_url = None
            return False, f"Yayın akışı yanıt vermedi (HTTP {pl_resp.status_code})."

        chunks = [
            line.strip()
            for line in pl_resp.text.splitlines()
            if line.strip().startswith("http")
        ]
        if not chunks:
            return False, "HLS parça listesi boş."

        # Yalnızca yeni (daha önce HEAD atılmamış) parçaları seç; yoksa son parçayı yokla
        new_chunks = [c for c in chunks if c not in self._seen_chunks]
        targets = new_chunks if new_chunks else chunks[-1:]
        succeeded = 0
        for chunk_url in targets:
            h_resp = await self.http_request(
                "HEAD",
                chunk_url,
                headers={"User-Agent": self._profile().user_agent},
                check_challenge=False,
            )
            if h_resp.status_code != 200:
                if h_resp.status_code == 404:
                    continue
                return False, f"HLS HEAD hatası (HTTP {h_resp.status_code})."
            self._seen_chunks.add(chunk_url)
            succeeded += 1

        if succeeded == 0:
            self._variant_playlist_url = None
            return False, "HLS parçalarının tamamı 404 döndü (yayın kesilmiş olabilir)."

        if len(self._seen_chunks) > 120:
            self._seen_chunks = set(chunks[-40:])

        now_m = time.monotonic()
        if self.config.twitch_watch_mode == TwitchWatchMode.HLS_HEAD_AND_SPADE and (now_m - self._last_spade_at) >= 55:
            await self._send_spade_gql(channel)
            self._last_spade_at = now_m

        return True, None

    async def stop_watch(self) -> None:
        self._current_channel = None
        self._current_campaign = None
        self._variant_playlist_url = None
        self._seen_chunks.clear()

    async def refresh_progress(
        self,
        campaigns: list[DropCampaign],
        channel: LiveChannel | None = None,
    ) -> tuple[bool, dict[str, int]]:
        updates: dict[str, int] = {}
        target = channel or self._current_channel
        if target is not None:
            try:
                ctx = await self._gql_request(_build_gql("CurrentDrop", {"channelID": str(target.id)}))
                session = ((ctx.get("data") or {}).get("currentUser") or {}).get("dropCurrentSession")
                if isinstance(session, dict) and session.get("dropID"):
                    did = str(session["dropID"])
                    mins = int(session.get("currentMinutesWatched") or 0)
                    updates[did] = mins
                    return True, updates
            except ProviderError:
                pass

        try:
            inv = await self._gql_request(_build_gql("Inventory"))
            ongoing = (((inv.get("data") or {}).get("currentUser") or {}).get("inventory") or {}).get(
                "dropCampaignsInProgress"
            ) or []
            reward_map = {r.id: r for c in campaigns for r in c.rewards}
            for camp in ongoing:
                for d in (camp or {}).get("timeBasedDrops") or []:
                    did = str((d or {}).get("id") or "")
                    self_edge = (d or {}).get("self") or {}
                    if did:
                        mins = int(self_edge.get("currentMinutesWatched") or 0)
                        updates[did] = mins
                        rw = reward_map.get(did)
                        if rw is not None:
                            if self_edge.get("dropInstanceID"):
                                rw.claim_id = str(self_edge["dropInstanceID"])
                            if self_edge.get("isClaimed"):
                                rw.is_claimed = True
            return True, updates
        except ProviderError:
            return False, updates

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        if reward.is_claimed:
            return True, "Ödül zaten alınmış."
        claim_id = reward.claim_id
        if not claim_id and self.account.user_id:
            claim_id = f"{self.account.user_id}#{campaign.id}#{reward.id}"
        if not claim_id:
            return False, "Drop talep kimliği (claim_id) bulunamadı."

        resp = await self._gql_request(
            _build_gql("ClaimDrop", {"input": {"dropInstanceID": claim_id}})
        )
        if resp.get("errors"):
            return False, str(resp["errors"])
        data = resp.get("data") or {}
        if data.get("errors"):
            return False, str(data["errors"])
        result = data.get("claimDropRewards") or {}
        status = str(result.get("status") or "")
        if status in ("ELIGIBLE_FOR_ALL", "DROP_INSTANCE_ALREADY_CLAIMED"):
            return True, "Ödül başarıyla alındı."
        return False, f"Twitch talep yanıtı: {status or 'bilinmiyor'}"

    async def check_and_claim_channel_points(self, channel: LiveChannel) -> int:
        if not self.account.authenticated or not getattr(self.config, "auto_claim_channel_points", True):
            return 0
        try:
            ctx = await self._gql_request(_build_gql("ChannelPointsContext", {"channelLogin": channel.login}))
        except ProviderError:
            return 0
        community = (ctx.get("data") or {}).get("community") or {}
        ch_node = community.get("channel") or {}
        cp = (ch_node.get("self") or {}).get("communityPoints") or {}
        avail = cp.get("availableClaim")
        if not isinstance(avail, dict) or not avail.get("id"):
            return 0
        claim_id = str(avail["id"])
        ch_id = str(community.get("id") or ch_node.get("id") or channel.id)
        if not ch_id:
            return 0
        try:
            res = await self._gql_request(
                _build_gql("ClaimCommunityPoints", {"input": {"claimID": claim_id, "channelID": ch_id}})
            )
            if res.get("errors"):
                return 0
            err = ((res.get("data") or {}).get("claimCommunityPoints") or {}).get("error")
            if err:
                return 0
            self.log("INFO", f"Bonus kanal puanı toplandı ({channel.display_name}).")
            return 1
        except ProviderError:
            return 0
