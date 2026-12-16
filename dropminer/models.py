from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat()


class PriorityMode(str, Enum):
    PRIORITY_ONLY = "priority_only"
    ENDING_SOONEST = "ending_soonest"
    LOWEST_AVAILABILITY = "lowest_availability"


class TwitchWatchMode(str, Enum):
    HLS_HEAD = "hls_head"
    HLS_HEAD_AND_SPADE = "hls_head_and_spade"


class KickWatchMode(str, Enum):
    WS_HLS = "ws_hls"
    BROWSER_LITE = "browser_lite"


class KickBrowserMediaMode(str, Enum):
    BLOCK_SEGMENTS = "block_segments"
    ALLOW_LOWEST = "allow_lowest"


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


class DropReward(BaseModel):
    id: str
    campaign_id: str
    platform: str
    name: str
    image_url: str | None = None
    required_minutes: int = 0
    current_minutes: int = 0
    is_claimed: bool = False
    claim_id: str | None = None
    is_badge_or_emote: bool = False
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
    allowed_channel_logins: list[str] = Field(default_factory=list)
    allowed_channel_ids: list[str] = Field(default_factory=list)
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
            return True
        return all(r.is_claimed or r.required_minutes <= 0 for r in self.rewards)

    @property
    def has_only_badges_or_emotes(self) -> bool:
        return bool(self.rewards) and all(r.is_badge_or_emote for r in self.rewards)

    @property
    def total_remaining_minutes(self) -> int:
        unclaimed = [r.remaining_minutes for r in self.rewards if not r.is_claimed and r.required_minutes > 0]
        return max(unclaimed) if unclaimed else 0

    def next_earnable_reward(self) -> DropReward | None:
        claimed_ids = {r.id for r in self.rewards if r.is_claimed}
        candidates = [
            r
            for r in self.rewards
            if not r.is_claimed
            and r.required_minutes > 0
            and all(pid in claimed_ids for pid in r.precondition_ids)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda r: (r.remaining_minutes, r.required_minutes))
        return candidates[0]

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump(exclude={"extra"})
        data["claimed_count"] = self.claimed_count
        data["total_count"] = self.total_count
        data["ready_count"] = self.ready_count
        data["is_finished"] = self.is_finished
        data["has_only_badges_or_emotes"] = self.has_only_badges_or_emotes
        data["total_remaining_minutes"] = self.total_remaining_minutes
        data["rewards"] = [r.to_public_dict() for r in self.rewards]
        return data


class WatchSession(BaseModel):
    platform: str
    channel: LiveChannel
    campaign_id: str | None = None
    campaign_name: str | None = None
    game_name: str | None = None
    active_reward_id: str | None = None
    active_reward_name: str | None = None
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


class PlatformStatus(BaseModel):
    platform: str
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
    last_refresh_at: str | None = None
    last_error: str | None = None
    manual_campaign_id: str | None = None
    manual_channel_login: str | None = None
    supports_public_campaigns: bool = False
    capabilities: list[str] = Field(default_factory=list)
    tier: str = "full"  # full | drops_live | watchlist
    tagline: str = ""
    login_spec: dict[str, Any] = Field(default_factory=dict)


class AppConfig(BaseModel):
    priority_mode: PriorityMode = PriorityMode.ENDING_SOONEST
    priority_games: list[str] = Field(default_factory=list)
    excluded_games: list[str] = Field(default_factory=list)
    enabled_platforms: dict[str, bool] = Field(
        default_factory=lambda: {
            "twitch": True,
            "kick": True,
            "chzzk": True,
            "soop": True,
            "steam": True,
            "youtube": True,
        }
    )
    simultaneous_mining: bool = True
    auto_claim: bool = True
    skip_unlinked_campaigns: bool = True
    include_badges_emotes: bool = True
    auto_start_mining: bool = False
    refresh_interval_minutes: int = Field(default=15, ge=3, le=120)
    progress_poll_seconds: int = Field(default=60, ge=30, le=300)
    stall_rotate_minutes: int = Field(default=12, ge=3, le=60)
    twitch_watch_mode: TwitchWatchMode = TwitchWatchMode.HLS_HEAD
    twitch_watch_interval_seconds: int = Field(default=20, ge=15, le=60)
    kick_watch_mode: KickWatchMode = KickWatchMode.WS_HLS
    kick_browser_media_mode: KickBrowserMediaMode = KickBrowserMediaMode.BLOCK_SEGMENTS
    kick_heartbeat_interval_seconds: int = Field(default=30, ge=15, le=90)
    steam_watch_ids: list[str] = Field(default_factory=list)
    soop_watch_channels: list[str] = Field(default_factory=list)
    youtube_watch_channels: list[str] = Field(default_factory=list)
    reference_bitrate_mbps: float = Field(default=6.0, ge=1.0, le=25.0)
    discord_webhook_url: str = ""
    desktop_notifications: bool = True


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
    claimed_at: str = Field(default_factory=iso_now)
