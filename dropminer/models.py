from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import lru_cache
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, Field, ValidationError, field_validator, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _discard(data: Any, location: tuple[int | str, ...]) -> bool:
    """Hata konumunun ulaşılabilen en derin değerini siler (bir listenin tek öğesi, bir hesabın tek ayarı…)."""
    parent: Any = None
    last: int | str = ""
    for part in location:
        try:
            child = data[part]
        except (KeyError, IndexError, TypeError):
            break
        parent, last, data = data, part, child
    if parent is None:
        return False
    del parent[last]
    return True


def keep_valid(model: type[BaseModel], data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Tek bir bozuk değer bütün ayarları sildirmesin: yalnızca bozuk olanları ayıklar, adlarını da döndürür."""
    data, dropped = copy.deepcopy(data), []
    while True:
        try:
            model.model_validate(data)
            return data, dropped
        except ValidationError as exc:
            places = [err["loc"] for err in exc.errors()]
            removed = [loc for loc in reversed(places) if _discard(data, loc)]  # listede sondan başa: sıra kaymaz
            if not removed:
                raise
            dropped += [".".join(map(str, loc)) for loc in reversed(removed)]


def plain_name(name: str) -> str:
    """Başkasının yazdığı bir adı tek satırlık düz metne çevirir; yazı yönünü değiştiren gizli karakterleri de atar."""
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:64]


def _telegram_user_id(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise ValueError(
            "Telegram kullanıcı kimliği yalnızca rakamlardan oluşur (örnek: 123456789). "
            "@kullanıcı adı kabul edilmez, çünkü sonradan başkasına geçebilir."
        )
    return value


def platform_of(key: str) -> str:
    """Hesap anahtarından platform adını verir: ilk hesap `twitch`, ek hesaplar `twitch:2`, `twitch:3`…"""
    return key.partition(":")[0]


@lru_cache(maxsize=4096)
def game_key(name: str) -> str:
    """Oyun adlarını karşılaştırma anahtarı: büyük/küçük harf, noktalama ve ™ gibi işaretler fark etmez."""
    text = re.sub(r"[™®©'’`]", "", name.strip().lower())
    return re.sub(r"[\W_]+", " ", text).strip() or text


class PriorityMode(str, Enum):
    ENDING_SOONEST = "ending_soonest"
    LOWEST_AVAILABILITY = "lowest_availability"


class TwitchWatchMode(str, Enum):
    HLS_HEAD = "hls_head"
    HLS_HEAD_AND_SPADE = "hls_head_and_spade"


class KickWatchMode(str, Enum):
    WS_HLS = "ws_hls"
    BROWSER_LITE = "browser_lite"


class DataMode(str, Enum):
    ZERO = "zero"  # yalnızca izleme sinyali, video indirilmez
    LOWEST = "lowest"  # yayın en düşük kalitede gerçekten indirilir


class KickDropScope(str, Enum):  # Twitch de aynı seçenekleri kullanır (`twitch_drop_scope`)
    ALL = "all"
    STREAMERS_FIRST = "streamers_first"
    STREAMERS_ONLY = "streamers_only"
    GENERAL_ONLY = "general_only"


class PlatformState(str, Enum):
    IDLE = "idle"
    AUTHENTICATING = "authenticating"
    FETCHING = "fetching"
    WATCHING = "watching"
    WAITING = "waiting"
    CLAIMING = "claiming"
    AUTH_REQUIRED = "auth_required"
    ERROR = "error"


class CampaignStatus(str, Enum):
    ACTIVE = "active"
    UPCOMING = "upcoming"
    EXPIRED = "expired"


QueueStatus = Literal["queued", "live", "paused", "retry", "finished", "stopped"]


class PlatformAccount(BaseModel):
    platform: str
    authenticated: bool = False
    user_id: str | None = None
    username: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    client_id: str | None = None
    last_verified_at: str | None = None
    error: str | None = None


class ChannelPreview(BaseModel):
    id: str = ""
    login: str
    display_name: str
    avatar_url: str | None = None
    url: str = ""


class DropReward(BaseModel):
    id: str
    campaign_id: str
    platform: str
    name: str
    image_url: str | None = None
    required_minutes: int = 0
    current_minutes: int = 0
    extra_minutes: int = 0  # platform henüz doğrulamadı; son onaydan beri izlenen tahmini süre
    is_claimed: bool = False
    claim_id: str | None = None
    is_badge_or_emote: bool = False
    repeatable: bool = False  # alındıktan sonra yeniden kazanılabilen ödül; her alınışı ayrı kaydedilir
    precondition_ids: list[str] = Field(default_factory=list)
    starts_at: str | None = None
    ends_at: str | None = None

    @property
    def remaining_minutes(self) -> int:
        if self.is_claimed or self.required_minutes <= 0:
            return 0
        return max(0, self.required_minutes - self.current_minutes)

    @property
    def progress_percent(self) -> float:
        if self.is_claimed:
            return 100.0
        if self.required_minutes <= 0:
            return 0.0
        return round(min(100.0, (self.current_minutes / self.required_minutes) * 100.0), 1)

    @property
    def is_ready_to_claim(self) -> bool:
        if self.is_claimed:
            return False
        if self.claim_id:
            return True
        return self.required_minutes > 0 and self.current_minutes >= self.required_minutes

    def is_open(self, now: datetime) -> bool:
        """Ödülün kendi başlangıç/bitiş penceresi şu an açık mı?"""
        starts, ends = parse_iso(self.starts_at), parse_iso(self.ends_at)
        return (starts is None or starts <= now) and (ends is None or now < ends)

    def confirm_minutes(self, minutes: int) -> None:
        """Platformdan gelen kesin dakikayı işler; tahmini süre sıfırlanır."""
        self.current_minutes = min(minutes, self.required_minutes) if self.required_minutes > 0 else minutes
        self.extra_minutes = 0

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        data["remaining_minutes"] = self.remaining_minutes
        data["progress_percent"] = self.progress_percent
        data["is_ready_to_claim"] = self.is_ready_to_claim
        return data


class LiveChannel(BaseModel):
    platform: str
    id: str
    login: str
    display_name: str
    title: str = ""
    game_name: str = ""
    game_id: str | None = None
    viewers: int = 0
    is_live: bool = True
    drops_enabled: bool = True
    url: str = ""
    avatar_url: str | None = None
    stream_id: str | None = None
    playback_url: str | None = None
    acl_based: bool = False  # kampanyanın özel yayıncı listesinden geldi
    campaign_ids: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class DropCampaign(BaseModel):
    id: str
    platform: str
    name: str
    game_name: str
    game_id: str | None = None
    game_slug: str | None = None
    image_url: str | None = None
    status: CampaignStatus = CampaignStatus.ACTIVE
    starts_at: str | None = None
    ends_at: str | None = None
    is_account_linked: bool = True
    account_link_url: str | None = None
    is_general: bool = True
    from_watchlist: bool = False  # kullanıcının takip listesine eklediği kanal; "yalnızca oyunlarım" süzgeci uygulanmaz
    watched_minutes: int = 0  # ilerlemeyi bildirmeyen platformlarda programın bugün saydığı süre
    reports_progress: bool = False  # platform `full` düzeyde olmasa da bu kampanyanın ilerlemesi biliniyor
    any_game: bool = False  # "Special Events" gibi, hangi oyun oynanırsa oynansın ilerleyen kampanya
    allowed_channel_logins: list[str] = Field(default_factory=list)
    allowed_channel_ids: list[str] = Field(default_factory=list)
    allowed_channels: list[ChannelPreview] = Field(default_factory=list)
    live_channels: int | None = None  # listedeki kanallardan şu an uygun yayında olanlar; None: henüz bakılmadı
    rewards: list[DropReward] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    @property
    def claimed_count(self) -> int:
        return sum(1 for r in self.rewards if r.is_claimed)

    @property
    def total_count(self) -> int:
        return len(self.rewards)

    @property
    def ready_count(self) -> int:
        return sum(1 for r in self.rewards if r.is_ready_to_claim)

    @property
    def is_finished(self) -> bool:
        if not self.rewards:
            return self.status != CampaignStatus.UPCOMING
        return all(r.is_claimed or r.required_minutes <= 0 for r in self.rewards)

    @property
    def needs_link(self) -> bool:
        """Ödülün teslimi için yayıncı firmadaki oyun hesabının bağlanması bekleniyor."""
        return not self.is_account_linked and bool(self.account_link_url)

    @property
    def has_only_badges_or_emotes(self) -> bool:
        return bool(self.rewards) and all(r.is_badge_or_emote for r in self.rewards)

    @property
    def total_remaining_minutes(self) -> int:
        # Ön koşullu ödüller sırayla izlenir, bu yüzden zincirdeki süreler toplanır
        by_id = {r.id: r for r in self.rewards}

        def _chain(reward: DropReward, seen: frozenset[str]) -> int:
            if reward.is_claimed or reward.id in seen:
                return 0
            trail = seen | {reward.id}
            before = [_chain(by_id[pid], trail) for pid in reward.precondition_ids if pid in by_id]
            return reward.remaining_minutes + max(before, default=0)

        return max((_chain(r, frozenset()) for r in self.rewards), default=0)

    def earnable_rewards(self, now: datetime | None = None) -> list[DropReward]:
        """İzlemeyle şu an ilerleyebilen ödüller; `now` verilirse ödülün kendi tarihleri de denetlenir."""
        claimed_ids = {r.id for r in self.rewards if r.is_claimed}
        candidates = [
            r
            for r in self.rewards
            if not r.is_claimed
            and r.required_minutes > 0
            and all(pid in claimed_ids for pid in r.precondition_ids)
            and (now is None or r.is_open(now))
        ]
        candidates.sort(key=lambda r: (r.remaining_minutes, r.required_minutes))
        return candidates

    def next_earnable_reward(self, now: datetime | None = None) -> DropReward | None:
        candidates = self.earnable_rewards(now)
        return candidates[0] if candidates else None

    def can_finish(self, reward: DropReward, now: datetime, slack: int = 0) -> bool:
        """Kalan izleme süresi, ödülün ya da kampanyanın bitişine (`slack` dakika payla) sığıyor mu?"""
        ends = [e for e in (parse_iso(reward.ends_at), parse_iso(self.ends_at)) if e is not None]
        return not ends or now + timedelta(minutes=reward.remaining_minutes - slack) <= min(ends)

    def next_watchable_reward(self, now: datetime | None = None, *, finish_slack: int | None = None) -> DropReward | None:
        """Süresi dolmuş ama henüz alınmamış ödülleri atlar; onlar için izlemeye gerek yoktur.

        `finish_slack` verilirse bitişe yetişmeyecek ödüller de atlanır.
        """
        for reward in self.earnable_rewards(now):
            if reward.remaining_minutes > 0 and (
                finish_slack is None or now is None or self.can_finish(reward, now, finish_slack)
            ):
                return reward
        return None

    def apply_progress(self, updates: dict[str, int], now: datetime) -> bool:
        """Kesin dakikaları işler ve aynı anda ilerleyen kardeş ödüllere aynı artışı yansıtır."""
        known = [r for r in self.rewards if r.id in updates and not r.is_claimed]
        if not known:
            return False
        parallel = [r for r in self.earnable_rewards(now) if r.id not in updates]
        delta = max(updates[r.id] - r.current_minutes for r in known)
        for reward in known:
            reward.confirm_minutes(updates[reward.id])
        if delta > 0:
            for reward in parallel:
                reward.confirm_minutes(reward.current_minutes + delta)
        return True

    def can_watch_on(self, channel: LiveChannel) -> bool:
        """Kanal bu kampanyanın oyununu ve (varsa) yayıncı listesini karşılıyor mu?"""
        if not self.is_general:
            logins = {x.lower() for x in self.allowed_channel_logins}
            if channel.login.lower() not in logins and channel.id not in self.allowed_channel_ids:
                return False
        if self.any_game:
            return True
        if self.game_id and channel.game_id:
            return self.game_id == channel.game_id
        return self.is_general or not channel.game_name or channel.game_name.lower() == self.game_name.lower()

    def progresses_on(self, channel: LiveChannel) -> bool:
        """`can_watch_on` oyunu bilinmeyen kanala izin verir; burada oyunun gerçekten aynı olması aranır."""
        if not self.can_watch_on(channel):
            return False
        same_id = bool(self.game_id and channel.game_id)  # farklı kimlikler yukarıda elenir
        return self.any_game or same_id or game_key(self.game_name) == game_key(channel.game_name)

    def to_public_dict(self) -> dict[str, Any]:
        # Yayıncı listesi yüzlerce kanal olabilir; panel yalnızca sayısını alır, listeyi açılınca ister
        data = self.model_dump(exclude={"extra", "allowed_channels", "allowed_channel_logins", "allowed_channel_ids"})
        data["channel_count"] = max(len(self.allowed_channels), len(self.allowed_channel_logins))
        data["claimed_count"] = self.claimed_count
        data["total_count"] = self.total_count
        data["ready_count"] = self.ready_count
        data["is_finished"] = self.is_finished
        data["has_only_badges_or_emotes"] = self.has_only_badges_or_emotes
        data["total_remaining_minutes"] = self.total_remaining_minutes
        data["rewards"] = [r.to_public_dict() for r in self.rewards]
        return data


class SubRewardReminder(BaseModel):
    """Abonelik / hediye abonelik (Support-a-Streamer vb.) ile alınabilen ücretli kampanya kaydı."""

    id: str
    platform: str
    name: str
    game_name: str = ""
    brand: str = ""
    summary: str = ""
    image_url: str | None = None
    rule_type: str = "subscribe"  # subscribe | gift_sub | paid | support_streamer | other
    rule_label: str = "Abonelik / Hediye Abonelik"
    required_subs: int = 0
    reward_names: list[str] = Field(default_factory=list)
    status: CampaignStatus = CampaignStatus.ACTIVE
    starts_at: str | None = None
    ends_at: str | None = None
    external_url: str | None = None
    about_url: str | None = None
    is_sitewide: bool = False
    matches_user_game: bool = False
    match_reason: str = ""
    dismissed: bool = False


class QueueItem(BaseModel):
    """Özel izleme kuyruğu öğesi (HyperBeats/KickDropsMiner tarzı hedef dakikalı kuyruk)."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    platform: str
    channel: str
    url: str = ""
    label: str = ""
    target_minutes: int = Field(default=0, ge=0, le=10080)  # 0 = sınırsız
    elapsed_seconds: int = Field(default=0, ge=0)
    status: QueueStatus = "queued"
    campaign_id: str | None = None
    avatar_url: str | None = None
    created_at: str = Field(default_factory=iso_now)
    last_checked_at: str | None = None
    retry_after_ts: float = 0.0
    error: str | None = None

    @property
    def elapsed_minutes(self) -> int:
        return self.elapsed_seconds // 60

    @property
    def progress_percent(self) -> float:
        if self.status == "finished":
            return 100.0
        if self.target_minutes <= 0:
            return 0.0
        return round(min(100.0, (self.elapsed_seconds / (self.target_minutes * 60.0)) * 100.0), 1)

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        data["elapsed_minutes"] = self.elapsed_minutes
        data["progress_percent"] = self.progress_percent
        return data


class WatchSession(BaseModel):
    platform: str
    channel: LiveChannel
    purpose: Literal["drops", "points"] = "drops"
    campaign_id: str | None = None
    campaign_name: str | None = None
    game_name: str | None = None
    active_reward_id: str | None = None
    active_reward_name: str | None = None
    acl_based: bool = False
    queue_item_id: str | None = None
    started_at: str = Field(default_factory=iso_now)
    last_heartbeat_at: str | None = None
    heartbeats_sent: int = 0
    heartbeats_failed: int = 0
    mode_label: str = ""
    manual_override: bool = False
    blocked_media_requests: int = 0


class PlatformBandwidth(BaseModel):
    bytes_sent: int = 0
    bytes_received: int = 0
    requests_count: int = 0
    head_requests_count: int = 0
    ws_messages_count: int = 0
    watch_seconds: int = 0
    blocked_media_requests: int = 0

    @property
    def total_bytes(self) -> int:
        return self.bytes_sent + self.bytes_received


class PlatformAttention(BaseModel):
    """Platformun neden beklediğini ve ne zaman devam edeceğini panele anlatan uyarı."""

    kind: Literal["auth", "challenge", "rate_limit", "connection"]
    message: str
    since: str = Field(default_factory=iso_now)
    retry_at: str | None = None  # otomatik yeniden deneme zamanı
    mining_paused: bool = False  # sorun çözülünce madencilik kaldığı yerden devam edecek mi?
    action_url: str | None = None


class PlatformStatus(BaseModel):
    platform: str  # hesap anahtarı; ek hesaplarda `twitch:2` gibi
    base_platform: str = ""
    slot: int = 1
    paused_until: str | None = None  # uyku saatinde duraklatıldı
    side_channel: LiveChannel | None = None  # ikinci kanal
    side_campaign_id: str | None = None  # ikinci kanal ödül içinse kampanyası; boşsa yalnızca puan toplanıyordur
    daily_reward: dict[str, Any] | None = None
    display_name: str
    accent_color: str
    enabled: bool = True
    running: bool = False
    state: PlatformState = PlatformState.IDLE
    status_message: str = "Hazır"
    account: PlatformAccount
    watch_session: WatchSession | None = None
    watch_mode: str = ""
    campaigns_count: int = 0
    active_campaigns_count: int = 0
    ready_rewards_count: int = 0
    claimed_session_count: int = 0
    channel_points_claimed: int = 0
    channel_points_earned: int = 0
    realtime: dict[str, Any] | None = None  # canlı bildirim bağlantısı (destekleyen platformlarda)
    tracked_channels_count: int = 0
    last_refresh_at: str | None = None
    last_error: str | None = None
    attention: PlatformAttention | None = None
    manual_campaign_id: str | None = None
    manual_channel_login: str | None = None
    queue_active: bool = False
    supports_public_campaigns: bool = False
    capabilities: list[str] = Field(default_factory=list)
    tier: str = "full"  # full | drops_live | watchlist
    tagline: str = ""
    login_spec: dict[str, Any] = Field(default_factory=dict)


MiningMode = Literal["drops", "drops_points", "points"]
ClockTime = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


def _proxy_address(value: str) -> str:
    value = value.strip()
    if value and not re.match(r"(https?|socks5h?)://[^\s/]+", value, re.IGNORECASE):
        raise ValueError("Proxy adresi http://, https:// veya socks5:// ile başlamalı (örnek: http://127.0.0.1:8080).")
    return value


ProxyAddress = Annotated[str, AfterValidator(_proxy_address)]
Connection = Literal["", "direct", "proxy", "vpn"]


class AccountSettings(BaseModel):
    """Tek bir hesaba özel madencilik tercihleri."""

    game_list: str = ""  # `AppConfig.game_lists` içindeki ad; boşsa ana liste (`priority_games`)
    skipped_games: list[str] = Field(default_factory=list)
    mode: MiningMode = "drops_points"
    campaign_order: list[str] = Field(default_factory=list)  # elle dizilen kampanyalar, sıradaki ilk başta
    points_channels: list[str] = Field(default_factory=list)
    connection: Connection = ""  # hesabın internete çıkışı; boşsa genel proxy ayarı geçerlidir
    proxy_url: ProxyAddress = ""  # yalnızca `connection` "proxy" iken kullanılır


class PointsBalance(BaseModel):
    login: str
    display_name: str = ""
    balance: int | None = None
    earned: int = 0  # bu programın kazandırdığı
    url: str = ""
    avatar_url: str | None = None
    updated_at: str | None = None


class RewardCode(BaseModel):
    id: str
    platform: str
    title: str
    code: str
    url: str | None = None
    created_at: str = Field(default_factory=iso_now)


_STEAM_ID64 = re.compile(r"7656119\d{10}")
_STEAM_ADDRESS = re.compile(r"(?:(?:https?://)?(?:www\.)?steamcommunity\.com/)?(id|profiles)/([^/?#\s]+)(?:[/?#]\S*)?", re.IGNORECASE)


def profile_path(text: str) -> str:
    """Steam profil adresini, özel adı ya da SteamID64'ü `id/ad` veya `profiles/7656…` biçimine getirir."""
    text = text.strip()
    if not text:
        return ""
    match = _STEAM_ADDRESS.fullmatch(text)
    kind, name = (match[1].lower(), match[2]) if match else ("", text)
    if _STEAM_ID64.fullmatch(name):
        return f"profiles/{name}"
    if kind != "profiles" and re.fullmatch(r"[A-Za-z0-9_-]{2,32}", name):
        return f"id/{name}"
    raise ValueError("Steam profil adresi geçersiz. Örnek: https://steamcommunity.com/id/kullanici-adi")


def _steam_api_key(value: str) -> str:
    value = value.strip().upper()
    if value and not re.fullmatch(r"[0-9A-F]{32}", value):
        raise ValueError("Steam Web API anahtarı 32 harf ve rakamdan oluşur.")
    return value


class AppConfig(BaseModel):
    setup_done: bool = False  # ilk kurulum sihirbazı tamamlandı ya da geçildi
    extra_accounts: list[str] = Field(default_factory=list)  # aynı platformdaki ek hesaplar: `twitch:2`, `kick:2`…
    account_settings: dict[str, AccountSettings] = Field(default_factory=dict)
    game_lists: dict[str, list[str]] = Field(default_factory=dict)  # adlı listeler; ana liste `priority_games`
    priority_mode: PriorityMode = PriorityMode.ENDING_SOONEST
    priority_games: list[str] = Field(default_factory=list)
    excluded_games: list[str] = Field(default_factory=list)
    enabled_platforms: dict[str, bool] = Field(
        default_factory=lambda: {
            "twitch": True,
            "kick": True,
            "chzzk": True,
            "soop": True,
            "vkvideo": True,
            "bilibili": True,
            "douyu": True,
            "steam": True,
            "youtube": True,
            "facebook": True,
        }
    )
    simultaneous_mining: bool = True
    only_listed_games: bool = False  # listede olmayan oyunlar hiç izlenmez
    multi_drop: bool = True  # aynı oyunda en çok ödülü birlikte ilerleten kanal seçilir
    multi_game: Literal["off", "turns", "two"] = "off"  # birden çok oyun: sırayla ya da iki kanal birden (bkz. `multi_game.py`)
    multi_game_minutes: int = Field(default=30, ge=15, le=240)  # sırayla izlerken bir oyunda kalınan süre
    auto_claim: bool = True
    daily_claim_sweep: bool = True
    skip_unfinishable: bool = True
    auto_claim_channel_points: bool = True
    twitch_follow_raids: bool = True
    twitch_watch_streaks: bool = True
    twitch_second_channel: bool = False
    twitch_collect_codes: bool = True
    kick_daily_reward: bool = False  # deneysel; Kick otomatik alan hesapları yasaklayabilir
    timezone: str = ""  # boşsa bilgisayarın saat dilimi
    sleep_enabled: bool = False
    sleep_start: ClockTime = "01:00"
    sleep_end: ClockTime = "07:00"
    skip_unlinked_campaigns: bool = True
    include_badges_emotes: bool = True
    auto_start_mining: bool = False
    watching_enabled: bool = True  # kapalıyken hiçbir yayın izlenmez; yalnızca panel ve Telegram botu çalışır
    preempt_higher_priority: bool = True
    online_delay_seconds: int = Field(default=120, ge=0, le=600)
    available_drops_check: bool = False
    realtime_updates: bool = True
    connection_quality: int = Field(default=1, ge=1, le=6)
    broadcaster_languages: list[str] = Field(default_factory=list)
    remind_sub_rewards: bool = True
    remind_sub_rewards_all_games: bool = False
    refresh_interval_minutes: int = Field(default=15, ge=3, le=120)
    progress_poll_seconds: int = Field(default=60, ge=30, le=300)
    stall_rotate_minutes: int = Field(default=12, ge=3, le=60)
    twitch_watch_mode: TwitchWatchMode = TwitchWatchMode.HLS_HEAD
    twitch_watch_interval_seconds: int = Field(default=20, ge=15, le=60)
    twitch_drop_scope: KickDropScope = KickDropScope.STREAMERS_FIRST  # kanala özel ödül yalnızca o kanal yayındayken alınabilir
    kick_watch_mode: KickWatchMode = KickWatchMode.WS_HLS
    kick_drop_scope: KickDropScope = KickDropScope.ALL
    kick_browser_enforce_mute: bool = True
    kick_browser_hide_player: bool = True
    kick_browser_mini_player: bool = False
    kick_browser_persistent_profile: bool = True
    kick_heartbeat_interval_seconds: int = Field(default=30, ge=15, le=90)
    steam_profile: Annotated[str, AfterValidator(profile_path)] = ""  # oyunları okunacak herkese açık profil: `id/ad` ya da `profiles/7656…`
    steam_api_key: Annotated[str, AfterValidator(_steam_api_key)] = ""  # isteğe bağlı; profilin bütün oyunları bununla okunur
    steam_watch_ids: list[str] = Field(default_factory=list)
    soop_watch_channels: list[str] = Field(default_factory=list)
    youtube_watch_channels: list[str] = Field(default_factory=list)
    vkvideo_watch_channels: list[str] = Field(default_factory=list)
    bilibili_watch_rooms: list[str] = Field(default_factory=list)
    douyu_watch_rooms: list[str] = Field(default_factory=list)
    facebook_watch_channels: list[str] = Field(default_factory=list)
    data_mode: DataMode = DataMode.ZERO
    platform_data_modes: dict[str, DataMode] = Field(default_factory=dict)  # platform -> genel ayardan farklı seçim
    reference_bitrate_mbps: float = Field(default=6.0, ge=1.0, le=25.0)
    proxy_url: ProxyAddress = ""
    discord_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_commands: bool = False  # bağlı özel sohbetten ve izinli kullanıcılardan komut kabul et
    telegram_allowed_users: dict[Annotated[str, AfterValidator(_telegram_user_id)], str] = Field(default_factory=dict, max_length=50)  # kimlik -> ad
    remote_access: bool = False  # Cloudflare Tunnel; panel şifresi olmadan açılmaz
    tunnel_token: str = ""  # boşsa adresi her açılışta değişen hızlı tünel
    tunnel_port: int = Field(default=8766, ge=1024, le=65535)
    ntfy_url: str = ""
    ntfy_token: str = ""
    json_webhook_url: str = ""
    desktop_notifications: bool = True
    daily_summary: bool = False
    daily_summary_time: ClockTime = "21:00"
    autostart_os: bool = False
    autostart_tray: bool = False
    theme: Literal["dark", "light"] = "dark"
    language: str = "tr"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_to_file: bool = False

    @model_validator(mode="before")
    @classmethod
    def _split_priority_only(cls, data: Any) -> Any:
        """Eskiden bir sıralama modu olan `priority_only` artık her sıralamayla kullanılabilen ayrı bir ayardır."""
        if isinstance(data, dict) and data.get("priority_mode") == "priority_only":
            return {**data, "priority_mode": PriorityMode.ENDING_SOONEST, "only_listed_games": True}
        return data

    @model_validator(mode="before")
    @classmethod
    def _move_browser_media_mode(cls, data: Any) -> Any:
        """Tarayıcı Lite'ın eski video ayarı, platform başına veri kullanımı seçimine taşındı."""
        if isinstance(data, dict) and data.get("kick_browser_media_mode") == "allow_lowest" and data.get("kick_watch_mode") == "browser_lite":
            return {**data, "platform_data_modes": {"kick": DataMode.LOWEST, **(data.get("platform_data_modes") or {})}}
        return data

    def lowest_quality(self, platform: str) -> bool:
        """Platformun yayını en düşük kalitede indirilsin mi? Seçilmediyse genel ayar geçerlidir."""
        return self.platform_data_modes.get(platform_of(platform), self.data_mode) == DataMode.LOWEST

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        value = value.strip()
        if value:
            try:
                ZoneInfo(value)
            except (KeyError, ValueError, OSError) as exc:
                raise ValueError(f"Bilinmeyen saat dilimi: {value} (örnek: Europe/Istanbul)") from exc
        return value

    @field_validator("telegram_allowed_users")
    @classmethod
    def _plain_names(cls, value: dict[str, str]) -> dict[str, str]:
        return {user_id: plain_name(name) for user_id, name in value.items()}

    @field_validator("tunnel_token")
    @classmethod
    def _bare_tunnel_token(cls, value: str) -> str:
        """Cloudflare belirteci bir kurulum komutunun içinde gösterir; komutun tamamı da yapıştırılabilir."""
        value = value.strip()
        found = re.search(r"\beyJ[\w+/=-]{40,}", value)
        if value and not found:
            raise ValueError("Tünel belirteci geçersiz. Cloudflare panelindeki eyJ… ile başlayan değeri yapıştırın.")
        return found[0] if found else ""

    @field_validator("game_lists")
    @classmethod
    def _clean_lists(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        return {name.strip()[:40]: [g.strip() for g in games if g.strip()] for name, games in value.items() if name.strip()}


class DailyStats(BaseModel):
    """Yerel güne göre tutulan küçük özet (panelin 'bugün' sayaçları)."""

    watch_seconds: int = 0
    drops_claimed: int = 0
    points_earned: int = 0


class LogEntry(BaseModel):
    id: int
    timestamp: str
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    platform: str = "system"
    message: str


class ClaimedRecord(BaseModel):
    platform: str
    campaign_name: str
    game_name: str
    reward_name: str
    reward_id: str = ""  # eski kayıtlarda yoktur
    claimed_at: str = Field(default_factory=iso_now)
