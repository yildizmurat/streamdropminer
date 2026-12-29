from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
from itertools import chain
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse

from .autostart import set_os_autostart
from .bandwidth import BandwidthTracker
from .checkup import Checkup
from .cookies_io import cookies_to_login_payload, import_cookies_from_browser, parse_netscape_cookies
from .desktop import has_webengine, open_helper
from .env_config import RuntimeEnv
from .models import (
    AppConfig,
    CampaignStatus,
    ChannelPreview,
    ClaimedRecord,
    DailyStats,
    DropCampaign,
    DropReward,
    KickDropScope,
    KickWatchMode,
    LiveChannel,
    LogEntry,
    PlatformAccount,
    PlatformAttention,
    PlatformState,
    PlatformStatus,
    PriorityMode,
    QueueItem,
    SubRewardReminder,
    WatchSession,
    game_key,
    iso_now,
    keep_valid,
    parse_iso as _parse_iso,
    platform_of,
    utc_now,
)
from . import APP_NAME, __version__
from .account_features import AccountFeatures
from .multi_game import MultiGame
from .notifications import Notifier
from .providers import (
    PLATFORMS,
    AuthRequiredError,
    ChallengeRequiredError,
    PlatformProvider,
    ProviderError,
    RateLimitedError,
    create_provider,
)
from .providers.base import NEVER, ProviderEvent, backoff_seconds, proxy_problem
from .storage import LocalStore
from .remote_access import RemoteAccess
from .vpn import VpnTunnels
from .web_login import WebLogins
from .telegram_bot import TelegramBot


AttentionKind = Literal["auth", "challenge", "rate_limit", "connection"]

# Doğrulama istenince platform uzun süre rahat bırakılır; ağ hataları daha sık denenir (saniye)
_CHALLENGE_RECHECK_BASE = 1800.0
_CHALLENGE_RECHECK_MAX = 21_600.0
_CONNECTION_RECHECK_BASE = 30.0
_CONNECTION_RECHECK_MAX = 600.0
_EMPTY_CAMPAIGNS_REFRESH_SECONDS = 180.0
_LISTED_CHANNELS = 2000  # bir kampanyanın yayıncı listesinden okunan en çok kanal
_LOGIN_WINDOW_POLL_SECONDS = 2.0
_MAX_ACCOUNTS = 10  # platform başına
_QUEUE_RETRY_SECONDS = 180.0
_RECLAIM_SECONDS = 21_600.0
_STALL_SKIP_SECONDS = 600.0
_STALL_SKIP_MAX_SECONDS = 7200.0
_EXTRA_ACCOUNT_RE = re.compile(r"([a-z]+):([2-9]|10)")

# Canlı olaylar (TwitchDropsMiner çalışma biçimi)
_MIN_REFRESH_GAP = 60.0  # olay kaynaklı envanter yenilemeleri arasındaki en kısa süre
_BOUNDARY_MARGIN = 5.0  # kampanya başlangıç/bitişinden sonra platformun güncellenmesi için pay
_OFFLINE_SKIP_SECONDS = 120.0
_MAX_EXTRA_MINUTES = 15  # onaysız ilerleme tahmininin üst sınırı
_REALTIME_POINTS_POLL = 600.0
_BROADCAST_GAP = 0.15

_ATTENTION_TITLES: dict[str, str] = {
    "auth": "Tekrar giriş gerekiyor",
    "challenge": "Doğrulama gerekiyor",
    "rate_limit": "İstek sınırı — bekleniyor",
    "connection": "Bağlantı hatası — yeniden denenecek",
}

_LOG_LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
_GENERIC_GAME_NAMES = {
    "", "twitch", "kick", "chzzk", "soop", "steam", "youtube",
    "vkvideo", "vk video live", "bilibili", "bilibili live", "douyu", "facebook", "facebook gaming",
    "just chatting",
}


def _games_match(a: str, b: str) -> bool:
    na, nb = game_key(a), game_key(b)
    if na in _GENERIC_GAME_NAMES or nb in _GENERIC_GAME_NAMES:
        return False
    if len(na) < 3 or len(nb) < 3:
        return na == nb
    return na == nb or na in nb or nb in na


def parse_queue_target(raw: str, default_platform: str = "kick") -> tuple[str, str, str]:
    """URL veya kanal adından `(platform, channel, url)` çıkarır."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Kanal adı veya URL boş olamaz.")
    if "://" in text:
        u = urlparse(text)
        host = (u.hostname or "").lower()
        parts = [p for p in u.path.split("/") if p]
        if "twitch.tv" in host and parts:
            ch = parts[0].lower()
            return "twitch", ch, f"https://www.twitch.tv/{ch}"
        if "kick.com" in host and parts:
            ch = parts[0].lower()
            return "kick", ch, f"https://kick.com/{ch}"
        if "chzzk.naver.com" in host and parts:
            ch = parts[1] if parts[0] == "live" and len(parts) > 1 else parts[0]
            return "chzzk", ch, f"https://chzzk.naver.com/live/{ch}"
        if ("sooplive.com" in host or "sooplive.co.kr" in host) and parts:
            ch = parts[0]
            return "soop", ch, f"https://play.sooplive.com/{ch}"
        if "steamcommunity.com" in host and parts:
            ch = parts[-1]
            return "steam", ch, f"https://steamcommunity.com/broadcast/watch/{ch}"
        if "vkvideo.ru" in host and parts:
            ch = parts[0]
            return "vkvideo", ch, f"https://live.vkvideo.ru/{ch}"
        if "bilibili.com" in host and parts:
            ch = next((p for p in reversed(parts) if p.isdigit()), parts[0])
            return "bilibili", ch, f"https://live.bilibili.com/{ch}"
        if "douyu.com" in host and parts:
            ch = next((p for p in reversed(parts) if p.isdigit()), parts[0])
            return "douyu", ch, f"https://www.douyu.com/{ch}"
        if ("facebook.com" in host or "fb.gg" in host) and parts:
            ch = parts[1] if parts[0].lower() in ("gaming", "watch", "live") and len(parts) > 1 else parts[0]
            return "facebook", ch, f"https://www.facebook.com/{ch}/live/"
        if "youtube.com" in host or "youtu.be" in host:
            if "youtu.be" in host and parts:
                return "youtube", f"watch?v={parts[0]}", text
            if parts and parts[0] == "watch":
                vid = (parse_qs(u.query).get("v") or [""])[0]
                if vid:
                    return "youtube", f"watch?v={vid}", text
            if parts and parts[0] == "live" and len(parts) > 1:
                return "youtube", f"watch?v={parts[1]}", text
            if parts and parts[0] == "channel" and len(parts) > 1:
                return "youtube", f"channel/{parts[1]}", text
            if parts:
                return "youtube", parts[0], text

    plat = (default_platform or "kick").strip().lower()
    if plat == "twitch":
        ch = text.lstrip("@").lower()
        return "twitch", ch, f"https://www.twitch.tv/{ch}"
    if plat == "kick":
        ch = text.lstrip("@").lower()
        return "kick", ch, f"https://kick.com/{ch}"
    if plat == "chzzk":
        return "chzzk", text, f"https://chzzk.naver.com/live/{text}"
    if plat == "soop":
        return "soop", text, f"https://play.sooplive.com/{text}"
    if plat == "steam":
        return "steam", text, f"https://steamcommunity.com/broadcast/watch/{text}"
    if plat == "youtube":
        url = text if text.startswith("http") else f"https://www.youtube.com/{text}"
        return "youtube", text, url
    if plat == "vkvideo":
        ch = text.lstrip("@")
        return "vkvideo", ch, f"https://live.vkvideo.ru/{ch}"
    if plat == "bilibili":
        return "bilibili", text, f"https://live.bilibili.com/{text}"
    if plat == "douyu":
        return "douyu", text, f"https://www.douyu.com/{text}"
    if plat == "facebook":
        ch = text.lstrip("@")
        return "facebook", ch, f"https://www.facebook.com/{ch}/live/"
    raise ValueError(f"Desteklenmeyen platform: {plat}")


def select_candidate_campaigns(
    campaigns: list[DropCampaign],
    config: AppConfig,
    *,
    order: list[str] | None = None,
    now: datetime | None = None,
) -> list[DropCampaign]:
    """Öncelik listesi ve moduna göre uygun aktif kampanyaları sıralar; `order` elle dizilenleri öne alır."""
    chosen = {cid: idx for idx, cid in enumerate(order or [])}
    ref_now = now or datetime.now(timezone.utc)
    priority_map = {game_key(g): idx for idx, g in enumerate(config.priority_games) if g.strip()}
    excluded = {game_key(g) for g in config.excluded_games if g.strip()}

    eligible: list[DropCampaign] = []
    for camp in campaigns:
        if camp.status != CampaignStatus.ACTIVE:
            continue
        if camp.is_finished:
            continue
        if game_key(camp.game_name) in excluded or game_key(camp.name) in excluded:
            continue
        if config.skip_unlinked_campaigns and not camp.is_account_linked:
            continue
        if not config.include_badges_emotes and camp.has_only_badges_or_emotes:
            continue
        if camp.next_watchable_reward(ref_now, finish_slack=0 if config.skip_unfinishable else None) is None:
            continue
        scope = drop_scope(config, camp.platform)
        if scope == KickDropScope.STREAMERS_ONLY and camp.is_general:
            continue
        if scope == KickDropScope.GENERAL_ONLY and not camp.is_general:
            continue
        if config.only_listed_games and not camp.from_watchlist and game_key(camp.game_name) not in priority_map:
            continue
        eligible.append(camp)

    def _sort_key(camp: DropCampaign) -> tuple[Any, ...]:
        ends_dt = _parse_iso(camp.ends_at)
        ends_ts = ends_dt.timestamp() if ends_dt else float("inf")
        urgency = ends_ts
        if config.priority_mode == PriorityMode.LOWEST_AVAILABILITY and ends_dt is not None:
            # Kalan zamanın gereken izleme süresine oranı: ne kadar küçükse yetişmesi o kadar zor
            left_minutes = max(0.0, (ends_dt - ref_now).total_seconds() / 60.0)
            urgency = left_minutes / max(1, camp.total_remaining_minutes)
        return (
            chosen.get(camp.id, len(chosen)),
            priority_map.get(game_key(camp.game_name), len(priority_map)),
            camp.is_general and drop_scope(config, camp.platform) == KickDropScope.STREAMERS_FIRST,
            urgency,
            ends_ts,
            camp.name.lower(),
        )

    eligible.sort(key=_sort_key)
    return eligible


def drop_scope(config: AppConfig, platform: str) -> KickDropScope:
    """Platformda kanala özel ve genel kampanyalardan hangilerinin, hangi sırayla izleneceği."""
    scopes = {"kick": config.kick_drop_scope, "twitch": config.twitch_drop_scope}
    return scopes.get(platform_of(platform), KickDropScope.ALL)


def rank_campaigns(
    ordered: list[DropCampaign], order: list[str] | None = None, *, split: bool = False
) -> dict[str, tuple[int, int]]:
    """Kampanya kimliği -> (oyun sırası, genel mi). Elle dizilenler eksi sıra alıp öne geçer.

    `split`: kanala özel kampanyalar oyunun geri kalanından ayrı sıralanır. Böylece özel kampanya öne alınınca
    aynı oyunun genel kampanyası başka oyunların önüne geçmez.
    """
    chosen = {cid: idx for idx, cid in enumerate(order or [])}
    games: dict[tuple[str, bool], int] = {}
    ranks: dict[str, tuple[int, int]] = {}
    for camp in ordered:
        if camp.id in chosen:
            ranks[camp.id] = (chosen[camp.id] - len(chosen), 0)
        else:
            group = (game_key(camp.game_name), split and camp.is_general)
            ranks[camp.id] = (games.setdefault(group, len(games)), int(camp.is_general))
    return ranks


def match_channel(
    channel: LiveChannel, ordered: list[DropCampaign], ranks: dict[str, tuple[int, int]]
) -> tuple[tuple[int, int], DropCampaign] | None:
    """Kanalın işe yaradığı en öncelikli kampanyayı (oyun sırası, özel yayıncı) derecesiyle döner."""
    best: tuple[tuple[int, int], DropCampaign] | None = None
    for camp in ordered:
        if not camp.can_watch_on(channel):
            continue
        rank = ranks[camp.id]
        if best is None or rank < best[0]:
            best = (rank, camp)
    return best


def drop_counts(campaigns: list[DropCampaign], now: datetime) -> dict[str, int]:
    """Kampanya kimliği -> şu an izlemeyle birlikte ilerleyen ödül sayısı."""
    return {c.id: sum(1 for r in c.earnable_rewards(now) if r.remaining_minutes > 0) for c in campaigns}


def drops_on(channel: LiveChannel, campaigns: list[DropCampaign], counts: dict[str, int]) -> int:
    """Bu kanal izlenirse aynı anda kaç ödül ilerler?"""
    return sum(counts[c.id] for c in campaigns if c.progresses_on(channel))


def next_time_boundary(campaigns: list[DropCampaign], now: datetime) -> float | None:
    """Bir kampanya veya ödülün başlayıp biteceği en yakın an (epoch saniye)."""
    upcoming = [
        moment
        for camp in campaigns
        if camp.status != CampaignStatus.EXPIRED and not camp.is_finished
        for item in (camp, *(r for r in camp.rewards if not r.is_claimed))
        for moment in (_parse_iso(item.starts_at), _parse_iso(item.ends_at))
        if moment is not None and moment > now
    ]
    return min(upcoming).timestamp() if upcoming else None


@dataclass
class _PlatformRuntime:
    provider: PlatformProvider
    status: PlatformStatus
    campaigns: list[DropCampaign] = field(default_factory=list)
    sub_rewards: list[SubRewardReminder] = field(default_factory=list)
    tracked_channels: dict[str, LiveChannel] = field(default_factory=dict)
    candidate_first_seen: dict[str, float] = field(default_factory=dict)
    task: asyncio.Task[None] | None = None
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    wake_event: asyncio.Event = field(default_factory=asyncio.Event)
    claim_cooldowns: dict[str, float] = field(default_factory=dict)
    stalls: dict[str, int] = field(default_factory=dict)  # login -> arka arkaya ilerlemesiz kalma sayısı
    skipped_channels: dict[str, float] = field(default_factory=dict)  # login -> expire monotonic
    last_refresh_mono: float = 0.0
    last_progress_mono: float = NEVER
    last_preempt_check_mono: float = NEVER
    last_progress_key: str | None = None
    last_progress_value: int = -1
    last_progress_changed_mono: float = 0.0
    consecutive_tick_failures: int = 0
    login_task_active: bool = False
    device_login: dict[str, Any] | None = None  # panelde gösterilen kod, adres ve bitiş saati
    device_task: asyncio.Task[None] | None = None
    refresh_failures: int = 0
    refresh_retry_mono: float = 0.0
    resume_pending: bool = False  # sorun çözülünce madencilik kendiliğinden devam etsin
    attention_notified: bool = False
    challenge_strikes: int = 0
    recheck_task: asyncio.Task[None] | None = None
    last_tick_mono: float = NEVER
    last_progress_event_mono: float = NEVER
    last_points_poll_mono: float = NEVER
    boundary_ts: float | None = None  # kampanya/ödül başlangıç-bitişine göre sıradaki tarama anı
    refresh_requested: bool = False
    claim_due: bool = False
    switch_check: bool = False  # izlenenden iyi bir kanal var mı diye bakılmalı
    pool_dirty: bool = True  # takip edilen kanal listesi yeniden kurulmalı
    topics_dirty: bool = False
    online_due: dict[str, float] = field(default_factory=dict)  # login -> yayını doğrulama anı
    points_claims: dict[str, str] = field(default_factory=dict)  # kanal kimliği -> bonus kimliği
    unknown_rewards: set[str] = field(default_factory=set)  # tarama istenmiş, listede olmayan ödüller
    next_target: tuple[str, str] | None = None  # (kampanya kimliği, kanal login)
    session_started_mono: float = 0.0
    session_rounds: int = 0  # izleme başlarken kampanyanın bugün tamamlanmış tur sayısı (bkz. `_take_turns`)
    points_pool: list[LiveChannel] = field(default_factory=list)  # puan için izlenebilecek canlı kanallar
    points_pool_due: float = 0.0
    points_review_mono: float = 0.0
    points_target: str | None = None  # sıradaki puan kanalı (seri ya da baskın hedefi)
    streaks_done: set[str] = field(default_factory=set)  # izleme serisi tamamlanan yayınlar
    raids: dict[str, str] = field(default_factory=dict)  # baskın kimliği -> hedef kanal
    raids_joined: set[str] = field(default_factory=set)
    side_due: float = 0.0
    side_started_mono: float = 0.0
    # Birden çok oyun (bkz. `multi_game.py`)
    turns: dict[str, float] = field(default_factory=dict)  # oyun -> sırasını savdığı an
    turn_game: str | None = None
    turn_due: float = 0.0
    not_live: dict[str, float] = field(default_factory=dict)  # kampanya -> canlı yayıncısı yeniden aranacak an
    side_base: dict[str, int] = field(default_factory=dict)  # ölçüm başında ödüllerin dakikaları
    side_base_mono: float = 0.0
    side_check_due: float = 0.0
    side_failures: int = 0
    side_failed_checks: int = 0
    side_works: bool = False
    codes_due: bool = True
    sweep_due: float = 0.0
    daily_reward_due: float = 0.0
    link_notified: set[str] = field(default_factory=set)  # hesap bağlantısı bekleyen ödülü bildirilen kampanyalar

    def reset_live_state(self) -> None:
        self.online_due.clear()
        self.points_claims.clear()
        self.last_progress_event_mono = NEVER
        self.refresh_requested = self.claim_due = self.switch_check = self.topics_dirty = False
        self.pool_dirty = True
        self.next_target = None
        self.points_target = None
        self.raids.clear()
        self.points_pool_due = self.side_due = 0.0

    def request_rewatch(self) -> None:
        """Mevcut kanalı bıraktırıp hedefin hemen yeniden seçilmesini sağlar."""
        self.consecutive_tick_failures = 99
        self.wake_event.set()


WATCHING_OFF = "Yayın izleme kapalı. Ana sayfadan ya da Telegram'da /izleme ile açabilirsiniz."


class MinerEngine(MultiGame, AccountFeatures):
    """Tüm platform sağlayıcılarını eşzamanlı yöneten ana drop madencisi motoru."""

    def __init__(self, store: LocalStore | None = None, runtime_env: RuntimeEnv | None = None) -> None:
        self.runtime_env = runtime_env or RuntimeEnv()
        self.store = store or LocalStore(self.runtime_env.data_dir)
        self.config: AppConfig = self.store.load_config()
        env_problems: list[str] = []
        if self.runtime_env.config_overrides:
            overrides, dropped = keep_valid(AppConfig, self.runtime_env.config_overrides)
            self.config = AppConfig.model_validate({**self.config.model_dump(), **overrides})
            if dropped:
                env_problems = [f".env dosyasındaki geçersiz ayarlar atlandı: {', '.join(dropped)}"]
        self.bandwidth = BandwidthTracker(self.store.load_stats())
        self.notifier = Notifier()
        self.telegram = TelegramBot(self)
        self.remote = RemoteAccess(self)
        self.web_login = WebLogins(self)
        self.vpn = VpnTunnels(self)
        self.checkup = Checkup(self)
        self.starting_until = 0.0  # açılış sürerken hata denetimi hesapları "durdurulmuş" saymasın
        self.claimed_history: list[ClaimedRecord] = self.store.load_claimed_history()
        self.daily: dict[str, DailyStats] = self.store.load_daily()
        self.queue: list[QueueItem] = self.store.load_queue()
        self.queue_running: bool = False
        self._last_queue_save_mono: float = 0.0
        sub_state = self.store.load_sub_rewards_state()
        self._seen_sub_rewards: set[str] = set(sub_state["seen"])
        self._dismissed_sub_rewards: set[str] = set(sub_state["dismissed"])
        self._session_reminded_games: set[str] = set()
        self._sessions: dict[str, dict[str, Any]] = self.store.load_sessions()
        if self.runtime_env.session_seeds:
            seeded = False
            for plat, creds in self.runtime_env.session_seeds.items():
                if self.runtime_env.override_sessions or not self._sessions.get(plat):
                    self._sessions[plat] = dict(creds)
                    seeded = True
            if seeded:
                self.store.save_sessions(self._sessions)
        self._logs: deque[LogEntry] = deque(maxlen=400)
        self._log_seq = 0
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._stats_task: asyncio.Task[None] | None = None
        self._profile_task: asyncio.Task[None] | None = None
        self._started = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._broadcast_scheduled = False
        self._watching_lock = asyncio.Lock()
        self.browser_support_available = (not self.runtime_env.headless) and has_webengine()

        # Hesap anahtarı -> çalışma durumu. Hesap eklenip çıkarılınca sözlük yenisiyle değiştirilir; böylece
        # o sırada üzerinde dönen döngüler (Qt tepsisi ayrı iş parçacığındadır) bozulmaz.
        self._runtimes: dict[str, _PlatformRuntime] = {}
        self._init_features()
        self._init_multi_game()
        for name in PLATFORMS:
            self._runtimes[name] = self._make_runtime(name)
        for key in dict.fromkeys(self.config.extra_accounts):
            match = _EXTRA_ACCOUNT_RE.fullmatch(key)
            if match and match[1] in PLATFORMS:
                self._put_runtime(key, self._make_runtime(key))
        for problem in [*self.store.problems, *env_problems]:
            self.log("WARNING", "system", problem)

    def _make_runtime(self, key: str) -> _PlatformRuntime:
        base, _, slot = key.partition(":")
        prov = create_provider(
            key,
            config_getter=lambda: self.account_config(key),
            bandwidth=self.bandwidth,
            log_fn=self.log,
            save_session_fn=self._save_session,
            initial_session=self._sessions.get(key, {}),
        )
        prov.data_dir = self.store.data_dir
        prov.browser_available = self.browser_support_available
        prov.remembered = dict(self.campaign_memory.get(key, {}))
        prov.points_enabled = lambda: self.account_settings(key).mode != "drops"
        if base in self._runtimes:
            prov.share_with(self._runtimes[base].provider)
        status = PlatformStatus(
            platform=key,
            base_platform=base,
            slot=int(slot or 1),
            display_name=prov.display_name,
            accent_color=prov.accent_color,
            enabled=self._is_enabled(key),
            running=False,
            state=PlatformState.IDLE,
            status_message="Hazır",
            account=PlatformAccount(platform=key),
            watch_mode=prov.get_watch_mode_label(),
            supports_public_campaigns=prov.supports_public_campaigns,
            capabilities=list(prov.capabilities),
            tier=prov.tier,
            tagline=prov.tagline,
            login_spec=prov.get_login_spec(),
            manual_campaign_id=self.pins.get(key, {}).get("campaign_id"),
            manual_channel_login=self.pins.get(key, {}).get("channel_login"),
        )
        rt = _PlatformRuntime(provider=prov, status=status)
        prov.event_sink = partial(self._on_provider_event, rt)
        return rt

    def _put_runtime(self, key: str, rt: _PlatformRuntime | None) -> None:
        """Hesabı ekler, `rt` verilmezse çıkarır. Aynı platformun hesapları yan yana sıralanır."""
        runtimes = {k: v for k, v in self._runtimes.items() if k != key}
        if rt is not None:
            runtimes[key] = rt
        order = {name: i for i, name in enumerate(PLATFORMS)}
        self._runtimes = dict(sorted(runtimes.items(), key=lambda kv: (order[platform_of(kv[0])], kv[1].status.slot)))

    def _is_enabled(self, key: str) -> bool:
        return bool(self.config.enabled_platforms.get(platform_of(key), True))

    def _family(self, platform: str) -> list[_PlatformRuntime]:
        """Aynı platformdaki bütün hesaplar."""
        base = platform_of(platform)
        return [rt for name, rt in self._runtimes.items() if platform_of(name) == base]

    def _save_extra_accounts(self) -> None:
        self.config = self.config.model_copy(update={"extra_accounts": [k for k in self._runtimes if ":" in k]})
        self.store.save_config(self.config)
        self._schedule_state_broadcast()

    def add_account(self, platform: str) -> str:
        """Platforma boş bir hesap ekler ve anahtarını döndürür; giriş ayrıca yapılır."""
        base = platform_of(platform.strip().lower())
        self._require_runtime(base)
        used = {rt.status.slot for rt in self._family(base)}
        if len(used) >= _MAX_ACCOUNTS:
            raise ProviderError(f"Bir platforma en çok {_MAX_ACCOUNTS} hesap eklenebilir.")
        key = f"{base}:{next(n for n in range(2, _MAX_ACCOUNTS + 1) if n not in used)}"
        rt = self._make_runtime(key)
        rt.status.status_message = "Hesap bağlı değil"
        self._put_runtime(key, rt)
        self._save_extra_accounts()
        self.log("INFO", key, f"{rt.provider.display_name} hesabı eklendi. Madencilik için giriş yapın.")
        return key

    async def remove_account(self, key: str) -> None:
        """Ek hesabı oturumu, kuyruğu ve tarayıcı profiliyle birlikte kaldırır."""
        rt = self._require_runtime(key)
        key = rt.provider.name
        if rt.status.slot < 2:
            raise ProviderError("Platformun ilk hesabı kaldırılamaz. Bunun yerine çıkış yapın.")
        if rt.login_task_active:
            raise ProviderError("Önce açık olan giriş penceresini kapatın.")
        self.cancel_device_login(key)
        await self.stop_platform(key)
        await rt.provider.logout()
        await rt.provider.close()
        self._put_runtime(key, None)
        self._sessions.pop(key, None)
        self.store.save_sessions(self._sessions)
        self.queue = [q for q in self.queue if q.platform != key]
        self._save_queue_now()
        self._forget_account(rt)
        self._save_extra_accounts()
        self.vpn.remove_config(key)
        await self.vpn.sync()
        if (profile := rt.provider.browser_profile_dir()) is not None:
            await asyncio.to_thread(shutil.rmtree, profile, True)
        self.log("INFO", platform_of(key), f"{rt.provider.display_name} hesabı kaldırıldı.")

    def _reject_duplicate(self, rt: _PlatformRuntime, account: PlatformAccount) -> None:
        for other in self._family(rt.provider.name):
            mine, theirs = account, other.status.account
            same_id = mine.user_id and mine.user_id == theirs.user_id
            same_name = not mine.user_id and mine.username and mine.username.lower() == (theirs.username or "").lower()
            if other is not rt and theirs.authenticated and (same_id or same_name):
                raise ProviderError(f"{mine.username or mine.user_id} hesabı zaten {other.provider.display_name} olarak bağlı.")

    def _save_session(self, platform: str, data: dict[str, Any]) -> None:
        if data:
            self._sessions[platform] = dict(data)
        else:
            self._sessions.pop(platform, None)
        self.store.save_sessions(self._sessions)

    def log(self, level: str, platform: str, message: str) -> None:
        lvl = level.upper()
        if lvl not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            lvl = "INFO"
        min_lvl = _LOG_LEVEL_ORDER.get(str(getattr(self.config, "log_level", "INFO")).upper(), 20)
        if _LOG_LEVEL_ORDER[lvl] < min_lvl:
            return
        self._log_seq += 1
        entry = LogEntry(
            id=self._log_seq,
            timestamp=iso_now(),
            level=lvl,  # type: ignore[arg-type]
            platform=platform,
            message=message,
        )
        self._logs.append(entry)
        if getattr(self.config, "log_to_file", False) or self.runtime_env.log_to_file:
            with contextlib.suppress(OSError):
                lp = self.store.log_path
                if lp.exists() and lp.stat().st_size > 5 * 1024 * 1024:
                    bak = lp.with_suffix(".log.old")
                    lp.replace(bak)
                with open(lp, "a", encoding="utf-8") as fp:
                    fp.write(f"{entry.timestamp} [{lvl}] [{platform}] {message}\n")
        self._emit_event({"type": "log", "entry": entry.model_dump()})

    def _emit_event(self, payload: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(payload)

    def _schedule_state_broadcast(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or not self._subscribers or self._broadcast_scheduled:
            return
        self._broadcast_scheduled = True

        def _flush() -> None:
            self._broadcast_scheduled = False
            self._emit_event({"type": "state", "state": self.get_state_snapshot()})

        loop.call_later(_BROADCAST_GAP, _flush)  # art arda gelen değişiklikler tek pakette gider

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    def _require_runtime(self, platform: str) -> _PlatformRuntime:
        rt = self._runtimes.get(platform.lower())
        if rt is None:
            raise ValueError(f"Desteklenmeyen platform: {platform}")
        return rt

    def _update_campaign_counters(self, rt: _PlatformRuntime) -> None:
        rt.status.campaigns_count = len(rt.campaigns)
        rt.status.active_campaigns_count = sum(1 for c in rt.campaigns if c.status == CampaignStatus.ACTIVE and not c.is_finished)
        rt.status.ready_rewards_count = sum(c.ready_count for c in rt.campaigns)

    def _today(self) -> DailyStats:
        return self.daily.setdefault(self._local_now().strftime("%Y-%m-%d"), DailyStats())

    def _watch_order(self, rt: _PlatformRuntime) -> list[DropCampaign]:
        """Kampanyaların izlenme sırası.

        Twitch'te aynı oyunun kampanyaları aynı kanalda birlikte ilerler; bu yüzden oyunlar
        gruplanır ve özel yayıncılı kampanya öne alınır (`_switch_if_better` ile aynı ölçüt).
        """
        ordered = self._candidates(rt)
        if rt.provider.supports_realtime:
            ranks = self._ranks(rt, ordered)
            ordered.sort(key=lambda c: ranks[c.id])
        return ordered

    def _candidates(self, rt: _PlatformRuntime) -> list[DropCampaign]:
        """Hesabın kendi listesine, sırasına ve çalışma biçimine göre izlenebilecek kampanyalar; elle seçilen en başta."""
        key = rt.provider.name
        settings = self.account_settings(key)
        rows: list[DropCampaign] = []
        if settings.mode != "points":
            rows = select_candidate_campaigns(list(rt.campaigns), self.account_config(key), order=settings.campaign_order)
        if rt.provider.tier != "full":
            rows.sort(key=lambda c: self._rounds(rt, c))  # bugün en az izlenen önce
        self._order_by_turns(rt, rows)
        pinned = self._pinned(rt)
        return [pinned, *(c for c in rows if c.id != pinned.id)] if pinned else rows

    def _pinned(self, rt: _PlatformRuntime) -> DropCampaign | None:
        """Kullanıcının elle seçtiği, şu an izlenebilen kampanya."""
        camp = next((c for c in list(rt.campaigns) if c.id == rt.status.manual_campaign_id), None)
        if camp is None or camp.status != CampaignStatus.ACTIVE or camp.next_watchable_reward(utc_now()) is None:
            return None
        return camp

    def _set_pin(self, rt: _PlatformRuntime, campaign_id: str | None, channel_login: str | None = None) -> None:
        """Elle seçilen hedefi kaydeder; program yeniden açıldığında da geçerli kalır."""
        rt.status.manual_campaign_id = campaign_id or None
        rt.status.manual_channel_login = (channel_login or "").strip() or None
        pin = {"campaign_id": rt.status.manual_campaign_id, "channel_login": rt.status.manual_channel_login}
        pins = {k: v for k, v in self.pins.items() if k != rt.provider.name}
        if any(pin.values()):
            pins[rt.provider.name] = pin
        if pins != self.pins:
            self.pins = pins
            self.store.save_json("pins.json", pins)

    def _drop_stale_pin(self, rt: _PlatformRuntime) -> None:
        """Bitmiş ya da izlenecek ödülü kalmamış kampanyanın elle seçimini kaldırır."""
        cid = rt.status.manual_campaign_id
        if not cid or rt.status.manual_channel_login or not rt.campaigns:
            return
        camp = next((c for c in rt.campaigns if c.id == cid), None)
        if camp is None or (camp.status != CampaignStatus.UPCOMING and all(r.remaining_minutes <= 0 for r in camp.rewards)):
            self._set_pin(rt, None)
            self.log("INFO", rt.provider.name, "Elle seçilen kampanyada izlenecek ödül kalmadı, otomatik sıraya dönüldü.")

    def _ranks(self, rt: _PlatformRuntime, ordered: list[DropCampaign]) -> dict[str, tuple[int, int]]:
        pinned = self._pinned(rt)
        # Oyunlar dönüşümlü izlenirken sırayı `ordered` belirler; elle dizilen kampanya hep öne geçmez
        order = [] if self._takes_turns(rt) else self.account_settings(rt.provider.name).campaign_order
        if pinned:
            order = [pinned.id, *(cid for cid in order if cid != pinned.id)]
        return rank_campaigns(ordered, order, split=drop_scope(self.config, rt.provider.name) == KickDropScope.STREAMERS_FIRST)

    def _session_rank(
        self, session: WatchSession, ordered: list[DropCampaign], ranks: dict[str, tuple[int, int]]
    ) -> tuple[int, int]:
        """İzlenen kanalın sıradaki yeri; drop getirmeyen (puan) izleme her kampanyanın arkasındadır."""
        if session.campaign_id is None:
            return (len(ranks), 0)
        match = match_channel(session.channel, ordered, ranks)
        return min(ranks.get(session.campaign_id, (len(ranks), 0)), match[0] if match else (len(ranks), 0))

    def get_up_next(self, limit: int = 12) -> dict[str, list[dict[str, str]]]:
        """Motorun izleyeceği kampanya sırası; panel 'Sıradakiler' listesini buradan çizer."""
        now = utc_now()
        result: dict[str, list[dict[str, str]]] = {}
        for name, rt in list(self._runtimes.items()):
            if not rt.status.enabled or not rt.status.account.authenticated:
                continue
            rows: list[dict[str, str]] = []
            for camp in self._watch_order(rt)[:limit]:
                reward = self._next_reward(camp) or camp.next_watchable_reward(now)
                rows.append({"campaign_id": camp.id, "reward_id": reward.id if reward else ""})
            if rows:
                result[name] = rows
        return result

    def get_live_progress(self) -> dict[str, dict[str, Any]]:
        """İzlenen kampanyanın güncel ödül dakikaları; panel tüm listeyi yeniden çekmeden tazelenir."""
        result: dict[str, dict[str, Any]] = {}
        for name, rt in list(self._runtimes.items()):
            session = rt.status.watch_session
            if session is None:
                continue
            camp = next((c for c in list(rt.campaigns) if c.id == session.campaign_id), None)
            rows = [
                (c, reward)
                for c in self._progressing_campaigns(rt, session)
                for reward in c.earnable_rewards(utc_now())
                if reward.remaining_minutes > 0
            ]
            # Son onaydan beri geçen süre yalnızca etkin ödülde tutulur; birlikte ilerleyenlere de eklenir
            pending = next((r.extra_minutes for _, r in rows if r.id == session.active_reward_id), 0)
            together = []
            for c, reward in rows:
                extra = reward.extra_minutes + (pending if reward.id != session.active_reward_id else 0)
                together.append({**reward.to_public_dict(), "campaign_name": c.name, "extra_minutes": min(extra, reward.remaining_minutes)})
            if camp is not None or together:
                result[name] = {
                    "campaign_id": session.campaign_id,
                    "rewards": camp.to_public_dict()["rewards"] if camp is not None else [],
                    "together": together,
                    "side": self._side_progress(rt),
                }
        return result

    def _progressing_campaigns(self, rt: _PlatformRuntime, session: WatchSession) -> list[DropCampaign]:
        """İzlenen kanalda birlikte ilerleyen kampanyalar."""
        if session.purpose != "drops":
            return []
        wanted = [c for c in self._candidates(rt) if c.progresses_on(session.channel)]
        if not any(c.id == session.campaign_id for c in wanted):  # kuyruktan izlenen kampanya süzgeçlere takılmış olabilir
            wanted = [c for c in rt.campaigns if c.id == session.campaign_id] + wanted
        return wanted

    def statuses(self) -> list[PlatformStatus]:
        """Hesapların anlık durumu. Sistem tepsisi bunu Qt iş parçacığından okur; bu yüzden hesaplama yapmaz."""
        return [rt.status for rt in list(self._runtimes.values())]

    def get_state_snapshot(self) -> dict[str, Any]:
        platforms: dict[str, Any] = {}
        all_games: set[str] = set()
        cfg = self.config
        for name, rt in list(self._runtimes.items()):
            dump = rt.status.model_dump(mode="json")
            dump["watch_mode"] = rt.provider.get_watch_mode_label()
            dump["video"] = rt.provider.video_status()
            dump["enabled"] = self._is_enabled(name)
            dump["multi_game"] = self._multi_game_state(rt)
            if dump.get("watch_session") is not None:
                dump["watch_session"]["blocked_media_requests"] = rt.provider.blocked_media_requests
            dump["login_in_progress"] = rt.login_task_active
            dump["login_code"] = dict(rt.device_login) if rt.device_login else None
            platforms[name] = dump
            for c in list(rt.campaigns):
                if c.game_name:
                    all_games.add(c.game_name)

        history_slice = list(self.claimed_history)[-50:]
        sub_list = self.get_sub_rewards(include_dismissed=False)
        matched_subs = sum(1 for s in sub_list if s.get("matches_user_game"))
        unread_subs = sum(1 for s in sub_list if s.get("id") not in self._seen_sub_rewards and s.get("matches_user_game"))
        return {
            "app_name": APP_NAME,
            "version": __version__,
            "platforms": platforms,
            "bandwidth": self.bandwidth.snapshot(cfg.reference_bitrate_mbps),
            "config": cfg.model_dump(mode="json"),
            "discovered_games": sorted(all_games, key=str.lower),
            "claimed_history": [r.model_dump(mode="json") for r in reversed(history_slice)],
            "claimed_total": len(self.claimed_history),
            "codes_count": len(self.codes),
            "today": self._today().model_dump(),
            "up_next": self.get_up_next(),
            "progress": self.get_live_progress(),
            "live_channels": {
                name: {c.id: c.live_channels for c in list(rt.campaigns) if c.live_channels is not None}
                for name, rt in list(self._runtimes.items())
                if any(c.live_channels is not None for c in list(rt.campaigns))
            },
            "telegram": self.telegram.snapshot(),
            "remote": self.remote.snapshot(),
            "sub_rewards": sub_list,
            "sub_rewards_count": len(sub_list),
            "sub_rewards_matched_count": matched_subs,
            "sub_rewards_unread_count": unread_subs,
            "queue": [q.to_public_dict() for q in list(self.queue)],
            "queue_running": self.queue_running,
            "browser_support_available": self.browser_support_available,
            "web_login_available": self.web_login.binary is not None,
            "vpn": {
                "available": self.vpn.binary is not None,
                "saved": [key for key in self._runtimes if self.vpn.has_config(key)],
                "accounts": self.vpn.snapshot(),
            },
            "sessions_encrypted": self.store.sessions_encrypted,
            "is_remote_exposed": self.runtime_env.is_remote_exposed,
            "panel_auth_enabled": self.remote.auth is not None and self.remote.auth.enabled,
            "env_file": str(self.runtime_env.env_file) if self.runtime_env.env_file else None,
            "any_running": any(rt.status.running for rt in self._runtimes.values()),
            "server_time": iso_now(),
        }

    def get_campaigns_list(self, platform: str | None = None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        targets = [self._require_runtime(platform)] if platform else list(self._runtimes.values())
        for rt in targets:
            for c in rt.campaigns:
                result.append(c.to_public_dict())
        result.sort(
            key=lambda item: (
                0 if item["status"] == "active" and not item["is_finished"] and item.get("is_account_linked", True)
                else (1 if item["status"] == "active" and not item["is_finished"]
                else (2 if item["status"] == "upcoming"
                else (3 if item["status"] == "active" and item["is_finished"]
                else 4))),
                (item["starts_at"] if item["status"] == "upcoming" else item["ends_at"]) or "9999",
            )
        )
        return result

    def get_logs(self, limit: int = 200) -> list[dict[str, Any]]:
        items = list(self._logs)[-max(1, min(limit, 400)) :]
        return [e.model_dump() for e in items]

    def get_tracked_channels(self, platform: str | None = None) -> list[dict[str, Any]]:
        targets = [self._require_runtime(platform)] if platform else list(self._runtimes.values())
        rows: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        for rt in targets:
            ordered = self._candidates(rt)
            ranks = self._ranks(rt, ordered)
            places = {rank: idx + 1 for idx, rank in enumerate(sorted({r[0] for r in ranks.values()}))}
            session = rt.status.watch_session
            watching = session.channel.login.lower() if session else None
            for ch in list(rt.tracked_channels.values()):
                match = match_channel(ch, ordered, ranks)
                row = ch.model_dump(mode="json", exclude={"extra"})
                row["watching"] = ch.login.lower() == watching
                row["priority_rank"] = places[match[0][0]] if match else None
                row["pending_online"] = ch.login.lower() in rt.online_due
                rank = match[0] if match else (10_000, 1)
                rows.append(((not row["watching"], not ch.is_live, rank, -ch.viewers, ch.login), row))
        rows.sort(key=lambda item: item[0])
        return [row for _, row in rows]

    def _pool_limit(self, rt: _PlatformRuntime) -> int:
        quality = int(self.config.connection_quality or 1)
        if rt.provider.supports_realtime:
            # Twitch bağlantı sayısını IP başına sınırlar; hesaplar bu payı bölüşür
            share = rt.provider.max_tracked_channels // len(self._family(rt.provider.name))
            return min(share, 60 + 30 * (quality - 1))
        return min(199, max(40, quality * 35))

    def _record_tracked_channels(self, rt: _PlatformRuntime, channels: list[LiveChannel]) -> None:
        if not channels:
            return
        limit = self._pool_limit(rt)
        for ch in channels:
            rt.tracked_channels[ch.login.lower()] = ch
        if len(rt.tracked_channels) > limit:
            session = rt.status.watch_session
            watching = session.channel.login.lower() if session else ""
            top = sorted(
                rt.tracked_channels.values(),
                key=lambda c: (c.login.lower() != watching, not c.acl_based, -c.viewers),
            )[:limit]
            rt.tracked_channels = {c.login.lower(): c for c in top}
        rt.status.tracked_channels_count = len(rt.tracked_channels)
        rt.topics_dirty = True

    def _collect_user_game_sets(self) -> tuple[list[str], list[str], list[str], list[str]]:
        lists = [self.config.priority_games, *self.config.game_lists.values()]
        prio = list(dict.fromkeys(g for games in lists for g in games if g.strip()))
        watching: list[str] = []
        active_drop: list[str] = []
        for rt in list(self._runtimes.values()):
            ws = rt.status.watch_session
            if ws and ws.game_name:
                watching.append(ws.game_name)
            for c in list(rt.campaigns):
                if c.status == CampaignStatus.ACTIVE and not c.is_finished and c.game_name:
                    active_drop.append(c.game_name)
        claimed = [r.game_name for r in list(self.claimed_history)[-40:] if r.game_name]
        return prio, watching, active_drop, claimed

    def _evaluate_sub_rewards(self) -> list[SubRewardReminder]:
        prio, watching, active_drop, claimed = self._collect_user_game_sets()
        out: list[SubRewardReminder] = []
        seen_ids: set[str] = set()
        for rt in list(self._runtimes.values()):
            for item in list(rt.sub_rewards):
                if item.id in seen_ids:
                    continue
                seen_ids.add(item.id)
                matched = False
                reason = ""
                if any(_games_match(item.game_name, g) for g in prio):
                    matched, reason = True, "Öncelikli oyununuz"
                elif any(_games_match(item.game_name, g) for g in watching):
                    matched, reason = True, "Şu an izlediğiniz oyun"
                elif any(_games_match(item.game_name, g) for g in active_drop):
                    matched, reason = True, "Aktif drop kampanyası olan oyun"
                elif any(_games_match(item.game_name, g) for g in claimed):
                    matched, reason = True, "Daha önce ödül aldığınız oyun"
                elif item.is_sitewide:
                    matched, reason = True, "Site geneli kampanya"
                copy_item = item.model_copy(
                    update={
                        "matches_user_game": matched,
                        "match_reason": reason,
                        "dismissed": item.id in self._dismissed_sub_rewards,
                    }
                )
                out.append(copy_item)
        out.sort(key=lambda s: (0 if s.matches_user_game else 1, s.ends_at or "9999", s.name.lower()))
        return out

    def get_sub_rewards(self, *, include_dismissed: bool = False) -> list[dict[str, Any]]:
        items = self._evaluate_sub_rewards()
        if not include_dismissed:
            items = [i for i in items if not i.dismissed]
        return [i.model_dump(mode="json") for i in items]

    def dismiss_sub_reward(self, reward_id: str) -> bool:
        rid = reward_id.strip()
        if not rid:
            return False
        self._dismissed_sub_rewards.add(rid)
        self._seen_sub_rewards.add(rid)
        self.store.save_sub_rewards_state(self._seen_sub_rewards, self._dismissed_sub_rewards)
        self._schedule_state_broadcast()
        return True

    def reset_sub_rewards(self) -> None:
        self._dismissed_sub_rewards.clear()
        self._seen_sub_rewards.clear()
        self._session_reminded_games.clear()
        self.store.save_sub_rewards_state(self._seen_sub_rewards, self._dismissed_sub_rewards)
        self._schedule_state_broadcast()

    async def _send_notification(
        self,
        *,
        event: str,
        title: str,
        message: str,
        color: int = 0x53FC18,
        url: str | None = None,
    ) -> tuple[bool, str | None]:
        return await self.notifier.notify(
            event=event,
            title=title,
            message=message,
            color=color,
            webhook_url=self.config.discord_webhook_url,
            telegram_bot_token=self.config.telegram_bot_token,
            telegram_chat_id=self.config.telegram_chat_id,
            ntfy_url=self.config.ntfy_url,
            ntfy_token=self.config.ntfy_token,
            json_webhook_url=self.config.json_webhook_url,
            url=url,
            desktop_enabled=self.config.desktop_notifications,
            proxy_url=self.config.proxy_url,
        )

    async def _notify_new_sub_rewards(self, *, focus_game: str | None = None) -> int:
        if not self.config.remind_sub_rewards:
            return 0
        items = self._evaluate_sub_rewards()
        sent = 0
        state_dirty = False
        for item in items:
            if item.dismissed:
                continue
            focus_hit = bool(focus_game and _games_match(item.game_name, focus_game))
            eligible = item.matches_user_game or self.config.remind_sub_rewards_all_games or focus_hit
            if not eligible:
                continue
            is_new = item.id not in self._seen_sub_rewards
            if not is_new and focus_hit:
                g_key = f"{item.id}:{game_key(focus_game or '')}"
                if g_key in self._session_reminded_games:
                    continue
                self._session_reminded_games.add(g_key)
                self.log(
                    "INFO",
                    item.platform,
                    f"Hatırlatma — {item.game_name} için abonelik/hediye abonelik ödülü de var: "
                    f"{item.name} ({item.rule_label}).",
                )
                sent += 1
                continue
            if not is_new:
                continue
            self._seen_sub_rewards.add(item.id)
            state_dirty = True
            rewards_str = ", ".join(item.reward_names[:3]) if item.reward_names else item.name
            reason_txt = f" [{item.match_reason}]" if item.match_reason else ""
            msg = (
                f"**{item.game_name}**{reason_txt}\n"
                f"{item.name} — {item.rule_label}\n"
                f"Ödüller: {rewards_str}"
            )
            self.log("INFO", item.platform, f"ABONELİK ÖDÜLÜ HATIRLATMASI: {item.game_name} — {item.name} ({item.rule_label})")
            await self._send_notification(
                event="sub_reward",
                title=f"Abonelik Ödülü — {item.game_name}",
                message=msg,
                color=0xF59E0B,
                url=item.external_url or item.about_url,
            )
            sent += 1
        if state_dirty:
            self.store.save_sub_rewards_state(self._seen_sub_rewards, self._dismissed_sub_rewards)
        return sent

    # --- Özel İzleme Kuyruğu ---

    def _save_queue_now(self) -> None:
        self._last_queue_save_mono = time.monotonic()
        self.store.save_queue(self.queue)

    def get_queue(self) -> list[dict[str, Any]]:
        return [q.to_public_dict() for q in list(self.queue)]

    def add_queue_item(
        self,
        target: str,
        *,
        platform: str = "kick",
        target_minutes: int = 0,
        label: str = "",
        campaign_id: str | None = None,
        avatar_url: str | None = None,
    ) -> QueueItem:
        key = self._require_runtime(platform).provider.name
        plat, channel, url = parse_queue_target(target, platform_of(key))
        if plat == platform_of(key):
            plat = key  # bağlantı aynı platformdansa seçilen hesap izler
        self._require_runtime(plat)
        mins = max(0, min(10080, int(target_minutes or 0)))
        for existing in self.queue:
            if existing.platform == plat and existing.channel.lower() == channel.lower():
                existing.target_minutes = mins
                if label:
                    existing.label = label
                if existing.status in ("finished", "stopped"):
                    existing.status = "queued"
                    existing.elapsed_seconds = 0
                existing.retry_after_ts = 0.0
                existing.error = None
                self._save_queue_now()
                self._schedule_state_broadcast()
                return existing
        item = QueueItem(
            platform=plat,
            channel=channel,
            url=url,
            label=label.strip() or channel,
            target_minutes=mins,
            campaign_id=campaign_id,
            avatar_url=avatar_url,
        )
        self.queue.append(item)
        self._save_queue_now()
        self.log("INFO", plat, f"Kuyruğa eklendi: {item.label} ({mins if mins > 0 else '∞'} dk).")
        self._schedule_state_broadcast()
        return item

    def add_campaign_to_queue(
        self,
        platform: str,
        campaign_id: str,
        *,
        target_minutes: int = 0,
        channel_login: str | None = None,
    ) -> list[QueueItem]:
        rt = self._require_runtime(platform)
        camp = next((c for c in rt.campaigns if c.id == campaign_id), None)
        if camp is None:
            raise ValueError("Kampanya bulunamadı.")
        added: list[QueueItem] = []
        previews: list[ChannelPreview] = list(camp.allowed_channels)
        if not previews and camp.allowed_channel_logins:
            for lg in camp.allowed_channel_logins:
                previews.append(ChannelPreview(login=lg, display_name=lg))
        if channel_login:
            want = channel_login.strip().lower()
            match = next((p for p in previews if p.login.lower() == want), None)
            added.append(
                self.add_queue_item(
                    want,
                    platform=platform,
                    target_minutes=target_minutes,
                    label=f"{getattr(match, 'display_name', want)} — {camp.game_name}",
                    campaign_id=camp.id,
                    avatar_url=getattr(match, "avatar_url", None),
                )
            )
            return added
        if not previews:
            raise ValueError("Bu kampanya genel kategoride; özel yayıncı listesi yok.")
        live = set(camp.extra.get("live", ()))
        previews.sort(key=lambda p: p.login not in live)  # uzun listede yer, yayında olanlara kalsın
        for p in previews[:40]:
            added.append(
                self.add_queue_item(
                    p.login,
                    platform=platform,
                    target_minutes=target_minutes,
                    label=f"{p.display_name} — {camp.game_name}",
                    campaign_id=camp.id,
                    avatar_url=p.avatar_url,
                )
            )
        return added

    def update_queue_item(self, item_id: str, *, target_minutes: int | None = None, label: str | None = None) -> QueueItem:
        item = next((q for q in self.queue if q.id == item_id), None)
        if item is None:
            raise ValueError("Kuyruk öğesi bulunamadı.")
        if target_minutes is not None:
            item.target_minutes = max(0, min(10080, int(target_minutes)))
            if item.status == "finished" and (item.target_minutes == 0 or item.elapsed_seconds < item.target_minutes * 60):
                item.status = "queued"
        if label is not None and label.strip():
            item.label = label.strip()
        self._save_queue_now()
        self._schedule_state_broadcast()
        return item

    def _interrupt_if_watching_queue_item(self, item_id: str) -> None:
        for rt in self._runtimes.values():
            ws = rt.status.watch_session
            if ws and ws.queue_item_id == item_id:
                rt.request_rewatch()

    def remove_queue_item(self, item_id: str) -> bool:
        before = len(self.queue)
        self.queue = [q for q in self.queue if q.id != item_id]
        if len(self.queue) == before:
            return False
        self._interrupt_if_watching_queue_item(item_id)
        self._save_queue_now()
        self._schedule_state_broadcast()
        return True

    def move_queue_item(self, item_id: str, direction: int) -> bool:
        idx = next((i for i, q in enumerate(self.queue) if q.id == item_id), -1)
        if idx < 0:
            return False
        target = idx + (-1 if direction < 0 else 1)
        if not (0 <= target < len(self.queue)):
            return False
        self.queue[idx], self.queue[target] = self.queue[target], self.queue[idx]
        self._save_queue_now()
        self._schedule_state_broadcast()
        return True

    async def queue_item_action(self, item_id: str, action: str) -> QueueItem:
        item = next((q for q in self.queue if q.id == item_id), None)
        if item is None:
            raise ValueError("Kuyruk öğesi bulunamadı.")
        act = action.strip().lower()
        if act == "pause":
            item.status = "paused"
            self._interrupt_if_watching_queue_item(item_id)
        elif act == "stop":
            item.status = "stopped"
            self._interrupt_if_watching_queue_item(item_id)
        elif act == "reset":
            item.elapsed_seconds = 0
            item.status = "queued"
            item.retry_after_ts = 0.0
            item.error = None
            self._interrupt_if_watching_queue_item(item_id)
        elif act in ("resume", "start"):
            if act == "start" and not self.config.watching_enabled:
                raise ProviderError(WATCHING_OFF)
            if item.status == "finished":
                item.elapsed_seconds = 0
            item.status = "queued"
            item.retry_after_ts = 0.0
            item.error = None
            if act == "start":
                self.queue = [item] + [q for q in self.queue if q.id != item_id]
                self.queue_running = True
                rt = self._require_runtime(item.platform)
                rt.status.queue_active = True
                if rt.status.account.authenticated:
                    if not rt.status.running:
                        await self.start_platform(item.platform)
                    else:
                        rt.request_rewatch()
        else:
            raise ValueError(f"Geçersiz kuyruk işlemi: {action}")
        self._save_queue_now()
        self._schedule_state_broadcast()
        return item

    async def start_queue(self, platform: str | None = None) -> dict[str, str]:
        if not self.config.watching_enabled:
            return {}
        self.queue_running = True
        now_ts = time.time()
        target_plats: set[str] = set()
        for q in self.queue:
            if platform and q.platform != platform:
                continue
            if q.status in ("queued", "retry", "live"):
                if q.status == "retry":
                    q.retry_after_ts = min(q.retry_after_ts, now_ts)
                target_plats.add(q.platform)
        results: dict[str, str] = {}
        for plat in sorted(target_plats):
            rt = self._runtimes.get(plat)
            if rt is None:
                continue
            rt.status.queue_active = True
            if not rt.status.account.authenticated:
                results[plat] = "giris_gerekli"
                continue
            try:
                if not rt.status.running:
                    await self.start_platform(plat)
                else:
                    rt.request_rewatch()
                results[plat] = "baslatildi"
            except Exception as exc:
                results[plat] = f"hata: {exc}"
        if not results:  # bu istek boş çıksa da başka hesapların kuyruğu sürüyor olabilir
            self.queue_running = any(rt.status.queue_active for rt in self._runtimes.values())
        self._save_queue_now()
        self._schedule_state_broadcast()
        return results

    def stop_queue(self, platform: str | None = None) -> None:
        if not platform:
            self.queue_running = False
        for q in self.queue:
            if platform and q.platform != platform:
                continue
            if q.status == "live":
                q.status = "queued"
        for name, rt in self._runtimes.items():
            if platform and name != platform:
                continue
            rt.status.queue_active = False
            if rt.status.watch_session and rt.status.watch_session.queue_item_id:
                rt.request_rewatch()
        if platform and not any(rt.status.queue_active for rt in self._runtimes.values()):
            self.queue_running = False
        self._save_queue_now()
        self._schedule_state_broadcast()

    def _next_queue_item(self, platform: str) -> QueueItem | None:
        if not self.queue_running:
            return None
        now_ts = time.time()
        for q in self.queue:
            if q.platform != platform:
                continue
            if q.status == "queued":
                return q
            if q.status == "retry" and q.retry_after_ts <= now_ts:
                return q
        return None

    async def import_cookies_txt(self, platform: str, raw_text: str) -> PlatformAccount:
        self._require_runtime(platform)
        cookies = parse_netscape_cookies(raw_text, platform_of(platform))
        payload = cookies_to_login_payload(platform_of(platform), cookies)
        return await self.login_with_token(platform, payload)

    async def import_browser_cookies(self, platform: str, browser: str = "auto") -> PlatformAccount:
        self._require_runtime(platform)
        cookies = await asyncio.to_thread(import_cookies_from_browser, platform_of(platform), browser)
        payload = cookies_to_login_payload(platform_of(platform), cookies)
        return await self.login_with_token(platform, payload)

    def get_debug_dump(self) -> dict[str, Any]:
        """Hata ayıklama için token/şifrelerden arındırılmış JSON özeti üretir."""
        cfg = self.config.model_dump(mode="json")
        for key in ("discord_webhook_url", "telegram_bot_token", "telegram_chat_id", "telegram_allowed_users", "tunnel_token", "steam_profile", "steam_api_key", "ntfy_url", "ntfy_token", "json_webhook_url"):
            if cfg.get(key):
                cfg[key] = "***REDACTED***"
        for part in (cfg, *cfg["account_settings"].values()):
            if part.get("proxy_url") and "@" in part["proxy_url"]:
                part["proxy_url"] = "***REDACTED***"
        snap = self.get_state_snapshot()
        snap["config"] = cfg
        for dump in snap["platforms"].values():
            dump.pop("login_code", None)
        snap["telegram"].pop("pairing")
        snap["telegram"].pop("requests")
        address = snap["remote"].pop("url")
        logs = [{**e, "message": RemoteAccess.hide_address(e["message"], address)} for e in self.get_logs(150)]
        return {
            "generated_at": iso_now(),
            "app": APP_NAME,
            "version": __version__,
            "state": snap,
            "campaigns": self.get_campaigns_list(),
            "sub_rewards_all": self.get_sub_rewards(include_dismissed=True),
            "tracked_channels": self.get_tracked_channels()[:100],
            "logs": logs,
        }

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        self.starting_until = time.monotonic() + 120
        self._loop = asyncio.get_running_loop()
        self.log("INFO", "system", "streamdropminer başlatılıyor...")
        self.web_login.wipe()
        self.telegram.sync()
        self.remote.sync()
        await self.vpn.sync()
        auto_start = self.config.auto_start_mining and self.config.watching_enabled

        async def _init_one(rt: _PlatformRuntime) -> None:
            prov = rt.provider
            await self.vpn.wait_ready(prov.name)
            if prov.has_saved_credentials():
                rt.status.state = PlatformState.AUTHENTICATING
                rt.status.status_message = "Kayıtlı oturum doğrulanıyor..."
                try:
                    acc = await prov.validate_session()
                    rt.status.account = acc
                    if acc.authenticated:
                        self._note_owner(rt, acc)
                        rt.status.status_message = f"Bağlı ({acc.username})"
                        self.log("INFO", prov.name, f"Kayıtlı oturum doğrulandı: {acc.username}")
                    else:
                        self._set_attention(rt, "auth", acc.error or "Oturum geçersiz, tekrar giriş yapın.")
                        rt.status.status_message = acc.error or "Tekrar giriş gerekiyor"
                        if auto_start and rt.status.enabled:
                            await self._notify_attention(rt)
                except ChallengeRequiredError as exc:
                    self.log("WARNING", prov.name, str(exc))
                    rt.resume_pending = auto_start and rt.status.enabled
                    self._set_attention(rt, "challenge", str(exc))
                    if rt.resume_pending:
                        rt.challenge_strikes += 1
                        self._schedule_recheck(rt, "challenge")
                        await self._notify_attention(rt)
                except Exception as exc:
                    # Örn. Raspberry Pi açılırken ağ henüz hazır değilse oturumu sonra yeniden doğrula
                    self.log("WARNING", prov.name, f"Oturum kontrol hatası, yeniden denenecek: {exc}")
                    rt.resume_pending = auto_start and rt.status.enabled
                    self._set_attention(rt, "connection", str(exc) or type(exc).__name__)
                    if rt.status.enabled:
                        self._schedule_recheck(rt, "connection")
            else:
                rt.status.status_message = "Hesap bağlı değil"

            if rt.status.account.authenticated or prov.supports_public_campaigns:
                with contextlib.suppress(Exception):
                    await self.refresh_campaigns(prov.name, quiet=True)
            if not rt.status.running and rt.status.state in (PlatformState.AUTHENTICATING, PlatformState.FETCHING):
                rt.status.state = PlatformState.IDLE  # kullanıcı açılış sürerken başlattıysa durumu motor yönetir

        await asyncio.gather(*[_init_one(rt) for rt in self._runtimes.values()])
        self._stats_task = asyncio.create_task(self._persist_stats_loop())
        self._profile_task = asyncio.create_task(self.read_steam_profile_once())

        if self.config.auto_start_mining and self.config.watching_enabled:
            for name, rt in self._runtimes.items():
                if rt.status.enabled and rt.status.account.authenticated:
                    await self.start_platform(name)
                    if not self.config.simultaneous_mining:
                        break

        self.starting_until = 0.0
        self._schedule_state_broadcast()
        busy = any(rt.status.running for rt in self._runtimes.values())
        if not self.config.watching_enabled:
            self.log("INFO", "system", "Hazır. Yayın izleme kapalı; yalnızca panel ve bot çalışıyor.")
        else:
            self.log("INFO", "system", "Hazır." if busy else "Hazır. Panel üzerinden madenciliği başlatabilirsiniz.")

    async def shutdown(self) -> None:
        if not self._started:
            return
        self._started = False
        self.log("INFO", "system", "Kapatılıyor, aktif bağlantılar temizleniyor...")
        await self.telegram.close()
        await self.remote.close()
        await self.web_login.close()
        for name in self._runtimes:
            self.cancel_device_login(name)
        await self.stop_all()
        if self._stats_task is not None:
            self._stats_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stats_task
            self._stats_task = None
        if self._profile_task is not None:
            self._profile_task.cancel()
            await asyncio.gather(self._profile_task, return_exceptions=True)
        for rt in self._runtimes.values():
            with contextlib.suppress(Exception):
                await rt.provider.close()
        await self.vpn.close()
        self.store.save_stats(self.bandwidth.export_raw())
        self.store.save_daily(self.daily)
        self.store.save_queue(self.queue)
        self._save_features()

    async def _persist_stats_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            with contextlib.suppress(Exception):
                self.store.save_stats(self.bandwidth.export_raw())
                self.store.save_daily(self.daily)
                self.store.save_queue(self.queue)
                self._save_features()
            try:
                await self._run_scheduled_jobs()
            except Exception as exc:
                self.log("ERROR", "system", f"Zamanlanmış işler yapılamadı: {exc}")

    def update_config(self, updates: dict[str, Any]) -> AppConfig:
        old_cfg = self.config
        merged = old_cfg.model_dump()
        for key, value in updates.items():
            if key in ("extra_accounts", "account_settings"):
                continue  # hesapların kendi işlevleriyle değişir (add_account, update_account_settings…)
            if key == "enabled_platforms" and isinstance(value, dict):
                base_map = {name: True for name in PLATFORMS}
                base_map.update(merged.get("enabled_platforms") or {})
                base_map.update({str(k): bool(v) for k, v in value.items()})
                merged["enabled_platforms"] = base_map
            elif key == "platform_data_modes" and isinstance(value, dict):
                modes = {**merged[key], **value}
                merged[key] = {k: v for k, v in modes.items() if v}  # boş değer platformu genel ayara döndürür
            else:
                merged[key] = value

        new_cfg = AppConfig.model_validate(merged)
        if new_cfg.proxy_url != old_cfg.proxy_url and (problem := proxy_problem(new_cfg.proxy_url)):
            raise ProviderError(problem)
        for settings in new_cfg.account_settings.values():
            if settings.game_list not in new_cfg.game_lists:
                settings.game_list = ""  # listesi silinen hesap ana listeye döner
        routes = {key: self.account_config(key).proxy_url for key in self._runtimes}
        self.config = new_cfg
        self.store.save_config(new_cfg)
        self.log("INFO", "system", "Ayarlar kaydedildi.")
        moved = [rt for key, rt in self._runtimes.items() if self.account_config(key).proxy_url != routes[key]]

        if old_cfg.autostart_os != new_cfg.autostart_os or (
            new_cfg.autostart_os and old_cfg.autostart_tray != new_cfg.autostart_tray
        ):
            ok_as, err_as = set_os_autostart(new_cfg.autostart_os, minimized_tray=new_cfg.autostart_tray)
            if ok_as:
                self.log("INFO", "system", f"Sistem başlangıcı {'etkinleştirildi' if new_cfg.autostart_os else 'kapatıldı'}.")
            elif err_as:
                self.log("WARNING", "system", err_as)

        loop = self._loop
        for name, rt in self._runtimes.items():
            now_enabled = self._is_enabled(name)
            rt.status.enabled = now_enabled
            rt.status.watch_mode = rt.provider.get_watch_mode_label()
            if rt.status.watch_session is not None:
                rt.status.watch_session.mode_label = rt.status.watch_mode
            if not now_enabled and (rt.status.running or rt.recheck_task) and loop and not loop.is_closed():
                loop.create_task(self.stop_platform(name))
            rt.wake_event.set()

        # Oyun önceliği değiştiyse sıradaki yoklamayı beklemeden hedefi yeniden değerlendir
        selection_keys = (
            "priority_mode", "priority_games", "excluded_games", "skip_unlinked_campaigns",
            "include_badges_emotes", "kick_drop_scope", "twitch_drop_scope", "game_lists", "skip_unfinishable", "only_listed_games", "multi_drop",
            "multi_game",
        )
        if old_cfg.multi_game != new_cfg.multi_game:
            self._multi_game_changed()
        if any(getattr(old_cfg, key) != getattr(new_cfg, key) for key in selection_keys):
            for rt in self._runtimes.values():
                rt.pool_dirty = rt.switch_check = True
                rt.points_pool_due = 0.0
                self._apply_new_selection(rt)
        if old_cfg.connection_quality != new_cfg.connection_quality:
            for rt in self._runtimes.values():
                rt.pool_dirty = True

        # İzleme modu değiştiyse çalışan platformun yeni modda yeniden bağlanmasını tetikle
        mode_changed = ["twitch"] if old_cfg.twitch_watch_mode != new_cfg.twitch_watch_mode else []
        kick_mode_changed = (
            old_cfg.kick_watch_mode != new_cfg.kick_watch_mode
            or (
                new_cfg.kick_watch_mode == KickWatchMode.BROWSER_LITE
                and (
                    old_cfg.kick_browser_enforce_mute != new_cfg.kick_browser_enforce_mute
                    or old_cfg.kick_browser_hide_player != new_cfg.kick_browser_hide_player
                    or old_cfg.kick_browser_mini_player != new_cfg.kick_browser_mini_player
                    or old_cfg.kick_browser_persistent_profile != new_cfg.kick_browser_persistent_profile
                )
            )
        )
        if kick_mode_changed:
            mode_changed.append("kick")
        for rt in [rt for base in mode_changed for rt in self._family(base)]:
            if rt.status.running and rt.status.watch_session is not None:
                rt.skipped_channels.clear()
                rt.request_rewatch()

        # Takip listeleri değiştiyse ilgili platformun kampanyalarını yenile
        watchlist_checks = (
            ("steam", old_cfg.steam_watch_ids != new_cfg.steam_watch_ids),
            ("youtube", old_cfg.youtube_watch_channels != new_cfg.youtube_watch_channels),
            ("soop", old_cfg.soop_watch_channels != new_cfg.soop_watch_channels),
            ("vkvideo", old_cfg.vkvideo_watch_channels != new_cfg.vkvideo_watch_channels),
            ("bilibili", old_cfg.bilibili_watch_rooms != new_cfg.bilibili_watch_rooms),
            ("douyu", old_cfg.douyu_watch_rooms != new_cfg.douyu_watch_rooms),
            ("facebook", old_cfg.facebook_watch_channels != new_cfg.facebook_watch_channels),
        )
        for base, changed in watchlist_checks:
            for rt in self._family(base) if changed else ():
                self._refresh_soon(rt)
        if new_cfg.auto_claim and not old_cfg.auto_claim:  # bekleyen ödüller sıradaki taramaya kalmasın
            for rt in self._runtimes.values():
                if rt.status.enabled and rt.status.account.authenticated:
                    self._refresh_soon(rt)

        telegram_keys = ("telegram_bot_token", "telegram_chat_id", "telegram_commands", "telegram_allowed_users", "proxy_url")
        if self._started and any(getattr(old_cfg, key) != getattr(new_cfg, key) for key in telegram_keys):
            self.telegram.sync()
        remote_keys = ("remote_access", "tunnel_token", "tunnel_port")
        if self._started and any(getattr(old_cfg, key) != getattr(new_cfg, key) for key in remote_keys):
            self.remote.sync()

        if moved and self._started and loop and not loop.is_closed():
            for rt in moved:
                loop.create_task(self._move_connections(rt))

        if old_cfg.watching_enabled != new_cfg.watching_enabled:
            self.log("INFO", "system", f"Yayın izleme {'açıldı' if new_cfg.watching_enabled else 'kapatıldı; yalnızca panel ve bot çalışıyor'}.")
            if self._started and loop and not loop.is_closed():
                loop.create_task(self._apply_watching())

        if (not old_cfg.remind_sub_rewards) and new_cfg.remind_sub_rewards:
            for rt in self._runtimes.values():
                rt.last_refresh_mono = 0.0
                if rt.status.running:
                    rt.wake_event.set()
        self._schedule_state_broadcast()
        return new_cfg

    async def _apply_watching(self) -> None:
        """İzleme ayarını uygular; ayar art arda değişirse sonuncusu geçerli olur."""
        async with self._watching_lock:
            await (self.start_all() if self.config.watching_enabled else self.stop_all())

    def _refresh_soon(self, rt: _PlatformRuntime) -> None:
        """Kampanyaları beklemeden yeniler; çalışan hesapta bunu işçi döngüsü yapar."""
        rt.last_refresh_mono = 0.0
        loop = self._loop
        if rt.status.running:
            rt.wake_event.set()
        elif loop is not None and not loop.is_closed():
            async def _refresh() -> None:
                with contextlib.suppress(Exception):
                    await self.refresh_campaigns(rt.provider.name, quiet=True)
            loop.create_task(_refresh())

    def _apply_new_selection(self, rt: _PlatformRuntime) -> None:
        """Kullanıcı sıralamayı değiştirince izlenen oyun artık ilk sırada değilse hemen geçiş yapar."""
        session = rt.status.watch_session
        if session is None or session.manual_override or session.queue_item_id:
            return
        ordered = self._candidates(rt)
        if not any(c.id == session.campaign_id for c in ordered):
            rt.request_rewatch()  # Oyun gizlendi veya kapsam dışı kaldı
        elif self.config.preempt_higher_priority:
            ranks = self._ranks(rt, ordered)
            if self._session_rank(session, ordered, ranks)[0] > min(r[0] for r in ranks.values()):
                rt.request_rewatch()

    async def login_with_token(self, platform: str, payload: dict[str, Any]) -> PlatformAccount:
        rt = self._require_runtime(platform)
        rt.status.state = PlatformState.AUTHENTICATING
        rt.status.last_error = None
        rt.status.status_message = "Giriş doğrulanıyor..."
        self._schedule_state_broadcast()
        rt.provider.clear_challenge()
        before = (dict(rt.provider.session_data), rt.provider.account)
        try:
            account = await rt.provider.login_with_credentials(payload)
            try:
                self._reject_duplicate(rt, account)
            except ProviderError:
                rt.provider.session_data, rt.provider.account = before
                rt.provider.persist_session()
                raise
            if rt.device_task is not asyncio.current_task():
                self.cancel_device_login(platform)  # başka yoldan girildi, bekleyen kod oturumu değiştirmesin
            self._note_owner(rt, account)
            rt.status.account = account
            rt.status.state = PlatformState.IDLE
            rt.status.attention = None
            rt.status.status_message = f"Bağlı ({account.username})"
            self._schedule_state_broadcast()
            if rt.resume_pending and not rt.status.running:
                self.log("INFO", platform, "Oturum yenilendi, madencilik kaldığı yerden devam ediyor.")
                await self.start_platform(platform)
            else:
                self._cancel_recheck(rt)
                with contextlib.suppress(Exception):
                    await self.refresh_campaigns(platform, quiet=True)
            return account
        except Exception as exc:
            rt.status.state = PlatformState.AUTH_REQUIRED
            rt.status.last_error = str(exc)
            rt.status.status_message = "Giriş başarısız"
            self._schedule_state_broadcast()
            raise

    async def start_device_login(self, platform: str) -> dict[str, Any]:
        """Kodla giriş: kullanıcı kodu kendi tarayıcısında onaylar, program onayı arka planda bekler."""
        rt = self._require_runtime(platform)
        if rt.device_login is None:
            grant = await rt.provider.start_device_login()
            self.cancel_device_login(platform)  # aynı anda ikinci kez istenmişse son kod geçerli olsun
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=grant["expires_in"])
            rt.device_login = {"code": grant["code"], "url": grant["url"], "expires_at": expires_at.isoformat()}
            rt.device_task = asyncio.create_task(self._wait_device_login(rt, grant), name=f"device-login-{platform}")
            self.log("INFO", platform, "Giriş kodu alındı. Kodu kendi tarayıcınızda onaylayın.")
            self._schedule_state_broadcast()
        return dict(rt.device_login)

    def cancel_device_login(self, platform: str) -> None:
        rt = self._require_runtime(platform)
        task, rt.device_task = rt.device_task, None
        if task is not None:
            task.cancel()
        if rt.device_login is not None:
            rt.device_login = None
            self._schedule_state_broadcast()

    async def _wait_device_login(self, rt: _PlatformRuntime, grant: dict[str, Any]) -> None:
        name = rt.provider.name
        delay = float(grant["interval"])
        deadline = time.monotonic() + grant["expires_in"]
        try:
            token: str | None = None
            while token is None:
                await asyncio.sleep(delay)
                if time.monotonic() >= deadline:
                    raise AuthRequiredError("Giriş kodunun süresi doldu. Yeni bir kod alın.")
                try:
                    token = await rt.provider.poll_device_login(grant)
                except AuthRequiredError:
                    raise
                except RateLimitedError as exc:
                    delay = max(delay, exc.retry_after)
                except Exception as exc:  # Geçici ağ hatası kodu geçersiz kılmaz
                    self.log("WARNING", name, f"Kod onayı sorgulanamadı, yeniden denenecek: {exc}")
            await self.login_with_token(name, {"token": token, "device_id": grant["device_id"]})
        except Exception as exc:
            self.log("WARNING", name, f"Kodla giriş tamamlanamadı: {exc}")
        finally:
            if rt.device_task is asyncio.current_task():
                rt.device_task = None
                rt.device_login = None
                self._schedule_state_broadcast()

    async def launch_browser_login(self, platform: str) -> PlatformAccount:
        rt = self._require_runtime(platform)
        if not self.browser_support_available:
            raise ProviderError(
                "PyQt6-WebEngine yüklü değil. Lütfen `pip install PyQt6 PyQt6-WebEngine` çalıştırın "
                "veya manuel token girişini kullanın."
            )
        if rt.login_task_active:
            raise ProviderError(f"{rt.provider.display_name} giriş penceresi zaten açık.")

        rt.login_task_active = True
        rt.status.status_message = "Tarayıcı giriş penceresi açık..."
        self._schedule_state_broadcast()
        self.log("INFO", platform, "Tarayıcı giriş penceresi açıldı. Lütfen hesabınızla giriş yapın.")
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await open_helper(
                "login",
                ["--platform", platform_of(platform)],
                proxy_url=self.account_config(platform).proxy_url,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=600)
            lines = [ln.strip() for ln in stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
            result: dict[str, Any] | None = None
            for ln in reversed(lines):
                if ln.startswith("{") and ln.endswith("}"):
                    with contextlib.suppress(json.JSONDecodeError):
                        result = json.loads(ln)
                        break
            if not result or not result.get("ok"):
                err_msg = (result or {}).get("error") or stderr.decode("utf-8", errors="replace").strip() or "Giriş iptal edildi."
                rt.status.status_message = "Giriş iptal edildi"
                raise ProviderError(err_msg)
            return await self.login_with_token(platform, result.get("credentials") or {})
        except asyncio.TimeoutError:
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.terminate()
            rt.status.status_message = "Giriş zaman aşımına uğradı"
            raise ProviderError("Giriş penceresi zaman aşımına uğradı (10 dk).")
        finally:
            rt.login_task_active = False
            if rt.status.attention is not None and not rt.status.running:
                # Pencere sonuç vermeden kapandı: asıl uyarı geçerliliğini koruyor
                rt.status.status_message = _ATTENTION_TITLES[rt.status.attention.kind]
            self._schedule_state_broadcast()

    async def logout_platform(self, platform: str) -> None:
        self.cancel_device_login(platform)
        await self.stop_platform(platform)
        rt = self._require_runtime(platform)
        await rt.provider.logout()
        rt.provider.clear_challenge()
        rt.status.attention = None
        rt.attention_notified = False
        rt.challenge_strikes = 0
        rt.status.account = PlatformAccount(platform=platform)
        rt.status.state = PlatformState.IDLE
        rt.status.last_error = None
        rt.status.status_message = "Hesap bağlı değil"
        rt.status.daily_reward = None
        rt.sub_rewards.clear()
        self._set_pin(rt, None)
        rt.provider.remembered = {}
        self._remember_campaigns(rt)
        if not rt.provider.supports_public_campaigns:
            rt.campaigns.clear()
            self._update_campaign_counters(rt)
        else:
            with contextlib.suppress(Exception):
                await self.refresh_campaigns(platform, quiet=True)
        self._schedule_state_broadcast()

    async def validate_platform(self, platform: str) -> PlatformAccount:
        rt = self._require_runtime(platform)
        rt.provider.clear_challenge()
        try:
            acc = await rt.provider.validate_session()
        except ChallengeRequiredError as exc:
            if not rt.status.running:
                self._set_attention(rt, "challenge", str(exc))
            raise
        rt.status.account = acc
        rt.status.last_error = acc.error
        if acc.authenticated:
            self._note_owner(rt, acc)
            if not rt.status.running and not rt.resume_pending:
                self._cancel_recheck(rt)
                self._clear_attention(rt)
            rt.status.status_message = f"Bağlı ({acc.username})"
        else:
            rt.status.status_message = acc.error or "Oturum geçersiz"
        self._schedule_state_broadcast()
        return acc

    async def refresh_campaigns(
        self, platform: str, *, quiet: bool = False, user_initiated: bool = False
    ) -> list[DropCampaign]:
        rt = self._require_runtime(platform)
        if user_initiated:
            rt.provider.clear_challenge()
        prev_state = rt.status.state
        if not rt.status.watch_session:
            rt.status.state = PlatformState.FETCHING
            rt.status.status_message = "Kampanyalar taranıyor..."
            self._schedule_state_broadcast()
        try:
            campaigns = await rt.provider.fetch_campaigns()
            seen_live = {c.id: c.live_channels for c in rt.campaigns}
            for camp in campaigns:
                camp.live_channels = seen_live.get(camp.id)  # sayı bir sonraki kanal taramasına kadar kaybolmasın
            rt.campaigns = campaigns
            self._remember_campaigns(rt)
            rt.sub_rewards = list(getattr(rt.provider, "last_sub_rewards", []) or [])
            self._show_watched(rt)
            self._drop_stale_pin(rt)
            rt.last_refresh_mono = time.monotonic()
            rt.refresh_requested = False
            rt.boundary_ts = next_time_boundary(campaigns, utc_now())
            rt.pool_dirty = True
            rt.status.last_refresh_at = iso_now()
            rt.status.last_error = None
            self._update_campaign_counters(rt)
            if not quiet:
                self.log(
                    "INFO",
                    platform,
                    f"{len(campaigns)} kampanya yüklendi ({rt.status.active_campaigns_count} aktif, "
                    f"{rt.status.ready_rewards_count} alınmaya hazır ödül).",
                )
            if self.config.auto_claim and rt.status.account.authenticated:
                await self._process_auto_claims(rt)
            with contextlib.suppress(Exception):
                await self._notify_new_sub_rewards()
            attention = rt.status.attention
            if attention and attention.kind == "challenge" and rt.provider.pending_challenge is None and not rt.status.running:
                if rt.resume_pending and user_initiated:
                    await self.start_platform(platform)
                    return campaigns
                if not rt.resume_pending:
                    self._clear_attention(rt)
                    prev_state = PlatformState.IDLE
            if not rt.status.watch_session:
                rt.status.state = prev_state if prev_state != PlatformState.FETCHING else PlatformState.IDLE
                if not rt.status.running:
                    if rt.status.attention is not None:
                        rt.status.status_message = _ATTENTION_TITLES[rt.status.attention.kind]
                    elif rt.status.account.authenticated:
                        rt.status.status_message = f"Bağlı ({rt.status.account.username})"
                    else:
                        rt.status.status_message = "Hesap bağlı değil"
            self._schedule_state_broadcast()
            return campaigns
        except (AuthRequiredError, ChallengeRequiredError) as exc:
            # Madencilik çalışıyorsa duraklatma, kayıt ve bildirimi işçi döngüsü yapar
            if not rt.status.running:
                self._set_attention(rt, "challenge" if isinstance(exc, ChallengeRequiredError) else "auth", str(exc))
                self.log("WARNING", platform, str(exc))
                self._schedule_state_broadcast()
            raise
        except Exception as exc:
            rt.status.last_error = str(exc)
            if not rt.status.watch_session:
                if rt.status.running:
                    rt.status.state = PlatformState.ERROR
                else:
                    rt.status.state = prev_state if prev_state == PlatformState.AUTH_REQUIRED else PlatformState.IDLE
                rt.status.status_message = "Kampanya tarama hatası"
            if not rt.status.running:
                level = "WARNING" if isinstance(exc, RateLimitedError) else "ERROR"
                self.log(level, platform, f"Kampanyalar alınamadı: {exc}")
            self._schedule_state_broadcast()
            raise

    async def _process_auto_claims(self, rt: _PlatformRuntime) -> None:
        now_m = time.monotonic()
        grace = rt.provider.claim_grace_hours
        for camp in rt.campaigns:
            ends_at = _parse_iso(camp.ends_at)
            if grace is not None and ends_at is not None and utc_now() > ends_at + timedelta(hours=grace):
                continue  # Platform bu kampanyanın ödüllerini artık vermiyor
            for reward in camp.rewards:
                if not reward.is_ready_to_claim or reward.is_claimed:
                    continue
                if rt.claim_cooldowns.get(reward.id, 0) > now_m:
                    continue
                if not reward.repeatable and reward.id in self.claimed_ids.get(rt.provider.name, []):
                    # Alındığı kabul edilmişti ama platform hâlâ vermemiş görünüyor; seyrek ve sessiz denenir
                    rt.claim_cooldowns[reward.id] = now_m + _RECLAIM_SECONDS
                retry_sec = 300.0  # 5 dk sonra tekrar dene
                try:
                    ok, msg = await self._claim_single(rt, camp, reward)
                except (AuthRequiredError, ChallengeRequiredError):
                    raise
                except Exception as exc:
                    ok, msg = False, str(exc) or type(exc).__name__
                    if isinstance(exc, RateLimitedError):
                        retry_sec = max(retry_sec, exc.retry_after)
                if ok and reward.repeatable:
                    rt.claim_cooldowns[reward.id] = now_m + retry_sec  # platform yeni tura geçene kadar yeniden istenmez
                if not ok and camp.needs_link and not reward.is_badge_or_emote:
                    rt.claim_cooldowns[reward.id] = now_m + _RECLAIM_SECONDS
                    await self._notify_needs_link(rt, camp)
                elif not ok:
                    rt.claim_cooldowns[reward.id] = now_m + retry_sec
                    self.log("WARNING", rt.provider.name, f"Otomatik ödül alımı başarısız ({reward.name}): {msg}")

    async def _notify_needs_link(self, rt: _PlatformRuntime, camp: DropCampaign) -> None:
        """Oyun hesabı bağlı olmadığı için verilmeyen ödülü bir kez haber verir; ödül bağlanana kadar bekler."""
        if camp.id in rt.link_notified:
            return
        rt.link_notified.add(camp.id)
        self.log("WARNING", rt.provider.name, f"{camp.name}: ödül hazır ama oyun hesabı bağlı değil. Bağlayınca alınacak.")
        await self._send_notification(
            event="needs_link",
            title=f"Hesap bağlantısı gerekli — {rt.provider.display_name}",
            message=f"**{camp.game_name}** ödülü hazır. Almak için oyun hesabınızı bağlayın.",
            color=0xF59E0B,
            url=camp.account_link_url,
        )

    async def _claim_single(
        self, rt: _PlatformRuntime, camp: DropCampaign, reward: DropReward
    ) -> tuple[bool, str]:
        ok, msg = await rt.provider.claim_reward(camp, reward)
        if ok:
            reward.is_claimed = True
            reward.confirm_minutes(max(reward.current_minutes, reward.required_minutes))
            self._update_campaign_counters(rt)
            has_code = bool(self._save_codes(rt.provider.claimed_codes))
            rt.provider.claimed_codes = []
            if not reward.repeatable:
                known = self.claimed_ids.setdefault(rt.provider.name, [])
                if reward.id in known:
                    return ok, msg  # daha önce kaydedildi ve bildirildi
                known.append(reward.id)
                self.store.save_json("claimed_ids.json", {k: ids[-1000:] for k, ids in self.claimed_ids.items()})
            rt.status.claimed_session_count += 1
            self._today().drops_claimed += 1
            rec = ClaimedRecord(
                platform=rt.provider.name,
                campaign_name=camp.name,
                game_name=camp.game_name,
                reward_name=reward.name,
                reward_id=reward.id,
            )
            self.claimed_history.append(rec)
            self.store.append_claimed(rec)
            self.store.save_daily(self.daily)
            self.log("INFO", rt.provider.name, f"ÖDÜL ALINDI: {reward.name} ({camp.game_name})")
            try:
                color = int(rt.provider.accent_color.lstrip("#"), 16)
            except ValueError:
                color = 0x38BDF8
            await self._send_notification(
                event="drop",
                title=f"Drop Kazanıldı — {rt.provider.display_name}",
                message=f"**{camp.game_name}**\n{reward.name}" + ("\nKod: Envanter > Kodlar" if has_code else ""),
                color=color,
            )
            with contextlib.suppress(Exception):
                await self._notify_new_sub_rewards(focus_game=camp.game_name)
            self._schedule_state_broadcast()
        return ok, msg

    async def claim_reward(self, platform: str, campaign_id: str, reward_id: str) -> tuple[bool, str]:
        rt = self._require_runtime(platform)
        for camp in rt.campaigns:
            if camp.id == campaign_id:
                for reward in camp.rewards:
                    if reward.id == reward_id:
                        return await self._claim_single(rt, camp, reward)
        return False, "Kampanya veya ödül bulunamadı."

    async def start_platform(self, platform: str) -> None:
        rt = self._require_runtime(platform)
        if rt.status.running:
            return
        if not self.config.watching_enabled:
            raise ProviderError(WATCHING_OFF)
        rt.provider.clear_challenge()
        if not rt.status.account.authenticated:
            if rt.provider.has_saved_credentials():
                acc = await self.validate_platform(platform)
                if not acc.authenticated:
                    raise AuthRequiredError(acc.error or f"{rt.provider.display_name} için giriş yapmalısınız.")
            else:
                raise AuthRequiredError(f"{rt.provider.display_name} madenciliğini başlatmak için önce giriş yapın.")

        if not self.config.simultaneous_mining:
            for other_name, other_rt in self._runtimes.items():
                if other_name == platform:
                    continue
                if other_rt.status.running:
                    await self.stop_platform(other_name)
                else:
                    self._cancel_recovery(other_rt)

        self._cancel_recovery(rt)
        self._clear_attention(rt)
        rt.status.paused_until = None  # uyku saatinde elle başlatılan hesap çalışmaya devam eder
        rt.stop_event.clear()
        if not rt.campaigns:
            rt.last_refresh_mono = 0.0  # Yeni başlatmada boş listeyle beklemeden hemen tara
        rt.reset_live_state()
        rt.status.running = True
        rt.status.last_error = None
        rt.status.status_message = "Başlatılıyor..."
        rt.consecutive_tick_failures = 0
        rt.task = asyncio.create_task(self._worker_loop(rt), name=f"miner-{platform}")
        self.log("INFO", platform, f"Madencilik başlatıldı ({rt.provider.get_watch_mode_label()}).")
        self._schedule_state_broadcast()

    async def stop_platform(self, platform: str) -> None:
        rt = self._require_runtime(platform)
        self._cancel_recovery(rt)
        rt.stop_event.set()
        rt.wake_event.set()
        task = rt.task
        rt.task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await rt.provider.stop_watch()
        await self._stop_side_watch(rt)
        await rt.provider.stop_realtime()
        rt.reset_live_state()
        rt.status.realtime = None
        rt.status.paused_until = None
        rt.status.running = False
        rt.status.watch_session = None
        rt.status.queue_active = False
        self._release_live_queue_items(platform)
        if rt.status.state != PlatformState.AUTH_REQUIRED:
            rt.status.state = PlatformState.IDLE
            rt.status.status_message = (
                f"Durduruldu ({rt.status.account.username})" if rt.status.account.authenticated else "Hesap bağlı değil"
            )
        self._schedule_state_broadcast()

    async def start_all(self) -> dict[str, str]:
        results: dict[str, str] = {}
        started_any = False
        for name, rt in self._runtimes.items():
            if not self.config.watching_enabled:
                results[name] = "izleme_kapali"
                continue
            if not rt.status.enabled:
                results[name] = "devre_disi"
                continue
            if not rt.status.account.authenticated:
                results[name] = "giris_gerekli"
                continue
            if started_any and not self.config.simultaneous_mining:
                results[name] = "tekli_mod"
                continue
            try:
                await self.start_platform(name)
                results[name] = "baslatildi"
                started_any = True
            except Exception as exc:
                results[name] = f"hata: {exc}"
        return results

    async def stop_all(self) -> None:
        await asyncio.gather(*[self.stop_platform(name) for name in self._runtimes])

    async def pin_watch(
        self,
        platform: str,
        *,
        campaign_id: str | None = None,
        channel_login: str | None = None,
    ) -> None:
        rt = self._require_runtime(platform)
        if not rt.status.account.authenticated:
            raise AuthRequiredError(f"{rt.provider.display_name} izlemek için önce hesabınıza giriş yapın.")
        if not self.config.watching_enabled:
            raise ProviderError(WATCHING_OFF)
        self._set_pin(rt, campaign_id, channel_login)
        rt.next_target = None
        rt.skipped_channels.clear()
        rt.consecutive_tick_failures = 99
        self.log(
            "INFO",
            platform,
            f"Manuel hedef ayarlandı (kampanya={rt.status.manual_campaign_id or '-'}, kanal={rt.status.manual_channel_login or '-'}).",
        )
        if not rt.status.running and rt.status.account.authenticated:
            await self.start_platform(platform)
        else:
            rt.wake_event.set()
        self._schedule_state_broadcast()

    async def clear_manual_watch(self, platform: str) -> None:
        rt = self._require_runtime(platform)
        self._set_pin(rt, None)
        rt.status.queue_active = False
        for q in self.queue:
            if q.platform == platform and q.status == "live":
                q.status = "queued"
        if not any(r.status.queue_active for r in self._runtimes.values()):
            self.queue_running = False
        rt.consecutive_tick_failures = 99
        rt.wake_event.set()
        self.log("INFO", platform, "Otomatik kampanya seçimine dönüldü.")
        self._schedule_state_broadcast()

    async def _sleep_interruptible(self, rt: _PlatformRuntime, seconds: float) -> None:
        if rt.stop_event.is_set():
            return
        stop_task = asyncio.create_task(rt.stop_event.wait())
        wake_task = asyncio.create_task(rt.wake_event.wait())
        try:
            await asyncio.wait({stop_task, wake_task}, timeout=max(0.5, seconds), return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop_task.cancel()
            wake_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.gather(stop_task, wake_task)

    def _reset_progress_stall_tracker(self, rt: _PlatformRuntime, reward: DropReward | None) -> None:
        rt.last_progress_key = reward.id if reward else None
        rt.last_progress_value = reward.current_minutes if reward else -1
        rt.last_progress_changed_mono = time.monotonic()

    def _begin_session(
        self,
        rt: _PlatformRuntime,
        channel: LiveChannel,
        campaign: DropCampaign | None,
        *,
        manual: bool,
        status_message: str,
        queue_item: QueueItem | None = None,
        purpose: Literal["drops", "points"] = "drops",
    ) -> WatchSession:
        prov = rt.provider
        actual = getattr(prov, "_current_channel", None) or channel
        reward = (self._next_reward(campaign) or campaign.next_watchable_reward(utc_now())) if campaign else None
        session = WatchSession(
            platform=prov.name,
            channel=actual,
            purpose=purpose,
            campaign_id=campaign.id if campaign else None,
            campaign_name=campaign.name if campaign else None,
            game_name=(campaign.game_name if campaign else None) or actual.game_name,
            active_reward_id=reward.id if reward else None,
            active_reward_name=reward.name if reward else None,
            acl_based=campaign is not None and not campaign.is_general,
            queue_item_id=queue_item.id if queue_item else None,
            mode_label=prov.get_watch_mode_label(),
            manual_override=manual,
        )
        rt.status.watch_session = session
        rt.status.state = PlatformState.WATCHING
        rt.status.status_message = status_message
        rt.last_tick_mono = NEVER
        rt.last_points_poll_mono = NEVER
        rt.session_started_mono = rt.points_review_mono = time.monotonic()
        rt.session_rounds = self._rounds(rt, campaign) if campaign else 0
        if rt.status.side_campaign_id is not None:
            self._start_measuring(rt)  # ana kanal değişti; arada geçen süre ölçümü bozmasın
        self._record_tracked_channels(rt, [actual])
        self._reset_progress_stall_tracker(rt, reward)
        return session

    async def _end_session(self, rt: _PlatformRuntime) -> None:
        session = rt.status.watch_session
        await rt.provider.stop_watch()
        rt.status.watch_session = None
        rt.consecutive_tick_failures = 0
        if session is not None and session.queue_item_id:
            self._release_live_queue_items(rt.provider.name)  # bitti ya da ertelendi diye işaretlenmediyse sırada kalsın

    def _retry_queue_item(self, item_id: str | None, reason: str) -> None:
        item = next((q for q in self.queue if q.id == item_id), None) if item_id else None
        if item is not None and item.status == "live":
            item.status = "retry"
            item.retry_after_ts = time.time() + _QUEUE_RETRY_SECONDS
            item.error = reason
            self._save_queue_now()

    async def _queue_channel(self, rt: _PlatformRuntime, item: QueueItem) -> LiveChannel | None:
        """Kuyruk öğesinin kanalı yayındaysa döndürür; değilse öğeyi 3 dakika sonraya erteler."""
        name = rt.provider.name
        item.last_checked_at = iso_now()
        try:
            channel = await rt.provider.resolve_channel(item.channel)
        except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
            raise
        except Exception as exc:
            channel, item.error = None, f"Kanal sorgulanamadı: {exc}"
            self.log("WARNING", name, f"Kuyruk kanalı sorgulanamadı ({item.label}): {exc}")
        else:
            if channel is not None and channel.is_live:
                return channel
            if item.status != "retry":  # çevrimdışı kanal her yoklamada günlüğe yazılmaz
                self.log("INFO", name, f"Kuyruk çevrimdışı, sonrakine geçiliyor: {item.label}")
            item.error = "Çevrimdışı — 3 dk sonra tekrar denenecek"
        item.status = "retry"
        item.retry_after_ts = time.time() + _QUEUE_RETRY_SECONDS
        return None

    def _queue_on(self, rt: _PlatformRuntime) -> bool:
        status = rt.status
        return self.queue_running and status.queue_active and not status.manual_channel_login and not status.manual_campaign_id

    async def _return_to_queue(self, rt: _PlatformRuntime) -> None:
        """Kuyruk kanalları çevrimdışıyken drop izleniyorsa, biri yayına girince kuyruğa geri döner."""
        session = rt.status.watch_session
        if session is None or session.queue_item_id or not self._queue_on(rt):
            return
        item = self._next_queue_item(rt.provider.name)
        if item is not None and await self._queue_channel(rt, item) is not None:
            self.log("INFO", rt.provider.name, f"Kuyruktaki kanal yayında, kuyruğa dönülüyor: {item.label}")
            await self._end_session(rt)

    async def _pick_and_start_watch(self, rt: _PlatformRuntime) -> bool:
        prov = rt.provider
        now_m = time.monotonic()
        rt.skipped_channels = {k: exp for k, exp in rt.skipped_channels.items() if exp > now_m}

        # 0) Özel izleme kuyruğu aktifse öncelik ver
        if self._queue_on(rt):
            while True:
                q_item = self._next_queue_item(prov.name)
                if q_item is None:
                    has_pending = any(q.platform == prov.name and q.status in ("queued", "retry") for q in self.queue)
                    if not has_pending:
                        rt.status.queue_active = False
                        if not any(r.status.queue_active for r in self._runtimes.values()):
                            self.queue_running = False
                        self.log("INFO", prov.name, "Özel izleme kuyruğu tamamlandı.")
                    break
                ch = await self._queue_channel(rt, q_item)
                if ch is None:
                    continue
                camp = next((c for c in rt.campaigns if c.id == q_item.campaign_id), None) if q_item.campaign_id else None
                start_error = "Yayın başlatılamadı"
                try:
                    started = await prov.start_watch(ch, camp)
                except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
                    raise
                except Exception as exc:
                    started, start_error = False, f"Yayın başlatılamadı: {exc}"
                    self.log("WARNING", prov.name, f"{q_item.label} başlatılamadı: {exc}")
                if started:
                    actual_ch = getattr(prov, "_current_channel", None) or ch
                    q_item.status = "live"
                    q_item.error = None
                    if not q_item.avatar_url and actual_ch.avatar_url:
                        q_item.avatar_url = actual_ch.avatar_url
                    self._save_queue_now()
                    session = self._begin_session(
                        rt, ch, camp, manual=True, queue_item=q_item, status_message=f"Kuyruk: {actual_ch.display_name}"
                    )
                    self.log("INFO", prov.name, f"Kuyruk izleme başladı: {q_item.label}")
                    with contextlib.suppress(Exception):
                        await self._notify_new_sub_rewards(focus_game=session.game_name)
                    self._schedule_state_broadcast()
                    return True
                q_item.status = "retry"
                q_item.retry_after_ts = time.time() + _QUEUE_RETRY_SECONDS
                q_item.error = start_error

        # 1) Manuel kanal seçimi varsa öncelik ver
        if rt.status.manual_channel_login:
            ch = await prov.resolve_channel(rt.status.manual_channel_login)
            if ch is not None and ch.is_live:
                camp = next((c for c in rt.campaigns if c.id == rt.status.manual_campaign_id), None)
                if await prov.start_watch(ch, camp):
                    self._begin_session(rt, ch, camp, manual=True, status_message=f"İzleniyor: {ch.display_name}")
                    self.log("INFO", prov.name, f"Manuel izleme başladı: {ch.display_name} ({ch.game_name or '-'})")
                    self._schedule_state_broadcast()
                    return True
            self.log("WARNING", prov.name, f"Manuel kanal ({rt.status.manual_channel_login}) şu an çevrimdışı.")
            rt.status.state = PlatformState.WAITING
            rt.status.status_message = f"{rt.status.manual_channel_login} yayını bekleniyor..."
            self._schedule_state_broadcast()
            return False

        # 2) Kampanyaları sırayla dene (elle seçilen en başta)
        candidates = self._watch_order(rt)

        # Canlı olayla bulunan daha iyi kanal varsa önce o denenir
        target, rt.next_target = rt.next_target, None
        if target is not None:
            candidates.sort(key=lambda c: c.id != target[0])

        if not candidates:
            rt.status.state = PlatformState.WAITING
            rt.status.status_message = "Uygun aktif kampanya yok — bekleniyor"
            self._schedule_state_broadcast()
            return False

        # İlk turda sorunlu kanallar atlanır; hiçbir kampanyada başka kanal yoksa ikinci turda onlar da denenir
        only_skipped: list[DropCampaign] = []
        for retry, camp in chain(((False, c) for c in candidates), ((True, c) for c in only_skipped)):
            if rt.stop_event.is_set():
                return False
            try:
                channels = await self._live_channels_for(rt, camp)
            except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
                raise
            except Exception as exc:
                self.log("WARNING", prov.name, f"{camp.game_name} için canlı kanal aranamadı: {exc}")
                continue

            filtered = [c for c in channels if c.login not in rt.skipped_channels]
            if not filtered and channels:
                if not retry:
                    only_skipped.append(camp)
                    continue
                filtered = channels
            if self.config.multi_drop:
                counts = drop_counts(candidates, utc_now())
                filtered.sort(key=lambda c: -drops_on(c, candidates, counts))
            if target is not None and camp.id == target[0]:
                filtered.sort(key=lambda c: c.login != target[1])

            for ch in filtered[:6]:
                if rt.stop_event.is_set():
                    return False
                try:
                    ok = await prov.start_watch(ch, camp)
                except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
                    raise
                except Exception as exc:
                    self.log("WARNING", prov.name, f"{ch.display_name} başlatılamadı: {exc}")
                    rt.skipped_channels[ch.login] = time.monotonic() + 300
                    continue
                if ok:
                    session = self._begin_session(
                        rt,
                        ch,
                        camp,
                        manual=(rt.status.manual_campaign_id == camp.id),
                        status_message=f"İzleniyor: {ch.display_name} ({camp.game_name})",
                    )
                    self.log(
                        "INFO",
                        prov.name,
                        f"İzleme başladı: {ch.display_name} — {camp.game_name} / "
                        f"{session.active_reward_name or camp.name} [{session.mode_label}]",
                    )
                    with contextlib.suppress(Exception):
                        await self._notify_new_sub_rewards(focus_game=camp.game_name)
                    self._schedule_state_broadcast()
                    return True
                rt.skipped_channels[ch.login] = time.monotonic() + 300

        rt.status.state = PlatformState.WAITING
        rt.status.status_message = "Kampanyalar için canlı yayıncı bulunamadı — bekleniyor"
        self._schedule_state_broadcast()
        return False

    async def _worker_loop(self, rt: _PlatformRuntime) -> None:
        prov = rt.provider
        failures = 0
        while not rt.stop_event.is_set():
            try:
                delay = await self._worker_step(rt)
                if prov.pending_challenge is not None:
                    # Sağlayıcının kendi içinde yuttuğu doğrulama yanıtları da burada yakalanır
                    raise ChallengeRequiredError(str(prov.pending_challenge))
                failures = 0
                rt.attention_notified = False
                rt.challenge_strikes = 0
                if rt.status.attention is not None:
                    rt.status.attention = None
                    rt.status.last_error = None
                    self._schedule_state_broadcast()
            except (AuthRequiredError, ChallengeRequiredError) as exc:
                await self._halt_for_attention(rt, exc)
                return
            except RateLimitedError as exc:
                delay = exc.retry_after + 1
                self.log("WARNING", prov.name, str(exc))
                self._note_waiting(rt, "rate_limit", str(exc), delay)
            except Exception as exc:
                failures += 1
                delay = backoff_seconds(failures, _CONNECTION_RECHECK_BASE, _CONNECTION_RECHECK_MAX)
                reason = str(exc) or type(exc).__name__
                self.log("ERROR", prov.name, f"Geçici hata, {round(delay)} sn sonra yeniden denenecek: {reason}")
                self._note_waiting(rt, "connection", reason, delay)
            if delay > 0:
                await self._sleep_interruptible(rt, delay)

    async def _worker_step(self, rt: _PlatformRuntime) -> float:
        """Madencilik döngüsünün tek adımı; sonraki adıma kadar beklenecek saniyeyi döner."""
        rt.wake_event.clear()
        prov = rt.provider
        await self._sync_realtime(rt)
        await self._refresh_if_due(rt)
        if rt.claim_due:
            rt.claim_due = False
            if self.config.auto_claim:
                await self._process_auto_claims(rt)
            rt.last_progress_mono = NEVER  # Sıradaki ödülü beklemeden belirle
            rt.last_progress_event_mono = NEVER
        await self._verify_online_channels(rt)
        if rt.switch_check:
            rt.switch_check = False
            await self._switch_if_better(rt)
        await self._return_to_queue(rt)

        if rt.status.watch_session is None:
            started = await self._pick_and_start_watch(rt) or await self._start_points_watch(rt)
            if not started:
                await self._rebuild_channel_pool(rt)
                return self._next_wakeup(rt, 90.0)
            rt.consecutive_tick_failures = 0
            rt.last_progress_mono = time.monotonic()

        interval = float(prov.get_watch_interval_seconds())
        forced = rt.consecutive_tick_failures >= 99
        if forced or time.monotonic() - rt.last_tick_mono >= interval - 1.0:
            rt.last_tick_mono = time.monotonic()
            next_delay = await self._tick_session(rt, interval, forced=forced)
            if next_delay is not None:
                return next_delay
            await self._sync_side_watch(rt)
            await self._follow_raids(rt)
            if rt.codes_due:
                await self._collect_codes(rt)

        next_delay = await self._check_progress(rt)
        if next_delay is not None:
            return next_delay
        await self._poll_higher_priority(rt)
        if rt.status.watch_session is None:
            return 0.0
        await self._rebuild_channel_pool(rt)
        self._schedule_state_broadcast()
        return self._next_wakeup(rt, interval - (time.monotonic() - rt.last_tick_mono))

    def _next_wakeup(self, rt: _PlatformRuntime, default: float) -> float:
        """Sıradaki düzenli adım ile zamanı belli işlerden en yakın olanı seçer."""
        now_m = time.monotonic()
        delays = [default]
        if rt.online_due:
            delays.append(min(rt.online_due.values()) - now_m)
        refresh_gate = max(rt.last_refresh_mono + _MIN_REFRESH_GAP, rt.refresh_retry_mono) - now_m
        if rt.refresh_requested:
            delays.append(refresh_gate)
        if rt.boundary_ts is not None:
            delays.append(max(rt.boundary_ts + _BOUNDARY_MARGIN - time.time(), refresh_gate))
        return max(1.0, min(delays))

    async def _refresh_if_due(self, rt: _PlatformRuntime) -> None:
        now_m = time.monotonic()
        refresh_sec = float(self.config.refresh_interval_minutes * 60)
        if not rt.campaigns:
            refresh_sec = min(refresh_sec, _EMPTY_CAMPAIGNS_REFRESH_SECONDS)
        age = now_m - rt.last_refresh_mono
        boundary_passed = rt.boundary_ts is not None and time.time() >= rt.boundary_ts + _BOUNDARY_MARGIN
        due = (
            rt.last_refresh_mono <= 0
            or age >= refresh_sec
            or (age >= _MIN_REFRESH_GAP and (rt.refresh_requested or boundary_passed))
        )
        if not due or (rt.status.watch_session is not None and now_m < rt.refresh_retry_mono):
            return
        try:
            await self.refresh_campaigns(rt.provider.name)
            rt.refresh_failures = 0
        except (AuthRequiredError, ChallengeRequiredError):
            raise
        except Exception as exc:
            if rt.status.watch_session is None:
                raise
            # İzleme sürüyor: yayını kesmeden taramayı daha sonra tekrar dene
            rt.refresh_failures += 1
            wait = exc.retry_after if isinstance(exc, RateLimitedError) else backoff_seconds(rt.refresh_failures, 60, 900)
            rt.refresh_retry_mono = now_m + wait
            self.log("WARNING", rt.provider.name, f"Kampanyalar yenilenemedi, {round(wait)} sn sonra denenecek: {exc}")

    async def _tick_session(self, rt: _PlatformRuntime, interval: float, *, forced: bool) -> float | None:
        """Bir izleme sinyali gönderir; kanal bırakıldıysa sonraki adıma kadar bekleme süresini döner."""
        prov = rt.provider
        try:
            ok, err = (False, None) if forced else await prov.tick_watch()
        except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
            raise
        except Exception as exc:
            ok, err = False, str(exc)

        session = rt.status.watch_session
        if session is None:
            return None
        if ok:
            rt.consecutive_tick_failures = 0
            session.heartbeats_sent += 1
            session.last_heartbeat_at = iso_now()
            session.blocked_media_requests = prov.blocked_media_requests
            self.bandwidth.record_watch_seconds(prov.name, int(interval))
            self._today().watch_seconds += int(interval)
            self._count_watched(rt, session, int(interval))
            return await self._advance_queue_item(rt, session, int(interval))

        rt.consecutive_tick_failures += 1
        session.heartbeats_failed += 1
        if rt.consecutive_tick_failures < 3:
            return None
        if rt.consecutive_tick_failures < 99:
            self._retry_queue_item(session.queue_item_id, err or "Yayın kesildi")
            if err:
                self.log("WARNING", prov.name, f"Kanal değiştiriliyor ({session.channel.display_name}): {err}")
                rt.skipped_channels[session.channel.login] = time.monotonic() + 300
        await self._end_session(rt)
        self._schedule_state_broadcast()
        return 0.0 if forced else 3.0

    async def _advance_queue_item(self, rt: _PlatformRuntime, session: WatchSession, seconds: int) -> float | None:
        item = next((q for q in self.queue if q.id == session.queue_item_id), None) if session.queue_item_id else None
        if item is None or item.status != "live":
            return None
        item.elapsed_seconds += seconds
        if (time.monotonic() - self._last_queue_save_mono) >= 45:
            self._save_queue_now()
        if item.target_minutes <= 0 or item.elapsed_seconds < item.target_minutes * 60:
            return None
        return await self._finish_queue_item(rt, item, f"{item.target_minutes} dk hedefine ulaşıldı")

    async def _finish_queue_item(self, rt: _PlatformRuntime, item: QueueItem, reason: str) -> float:
        item.status = "finished"
        item.error = None
        self._save_queue_now()
        self.log("INFO", rt.provider.name, f"Kuyruk öğesi tamamlandı: {item.label} ({reason}).")
        await self._end_session(rt)
        self._schedule_state_broadcast()
        await self._send_notification(
            event="queue",
            title=f"Kuyruk Tamamlandı — {rt.provider.display_name}",
            message=f"**{item.label}** ({reason}).",
            color=0x22C55E,
        )
        return 0.0

    # --- İlerleme ---

    async def _check_progress(self, rt: _PlatformRuntime) -> float | None:
        """Gerekirse ilerlemeyi yoklar, hazır ödülleri alır ve aktif ödülü günceller."""
        prov = rt.provider
        session = rt.status.watch_session
        if session is None:
            return None
        now_m = time.monotonic()
        await self._collect_channel_points(rt, session, now_m)
        if session.purpose == "points":
            if now_m - rt.points_review_mono < 60:
                return None
            rt.points_review_mono = now_m
            return await self._review_points_session(rt, session)
        poll_sec = float(self.config.progress_poll_seconds)
        if (now_m - rt.last_progress_mono) < poll_sec:
            return None
        rt.last_progress_mono = now_m

        # Canlı bildirim akarken aynı bilgiyi ayrıca istemeye gerek yok
        live_progress = prov.is_realtime_active() and (now_m - rt.last_progress_event_mono) < poll_sec * 1.5
        if not live_progress:
            try:
                p_ok, updates = await prov.refresh_progress(rt.campaigns, session.channel)
            except (AuthRequiredError, ChallengeRequiredError):
                raise
            except Exception:
                p_ok, updates = False, {}
            if p_ok and updates:
                self._apply_progress(rt, updates)
                if self.config.auto_claim:
                    await self._process_auto_claims(rt)
        return await self._review_session(rt, session, now_m)

    def _apply_progress(self, rt: _PlatformRuntime, updates: dict[str, int]) -> None:
        """Platformdan gelen kesin dakikaları işler; gerçekte ilerleyen kampanyayı oturuma yansıtır."""
        now = utc_now()
        session = rt.status.watch_session
        gained, confirmed = 0, set()
        for camp in rt.campaigns:
            before = {r.id: r.current_minutes for r in camp.rewards}
            if not camp.apply_progress(updates, now):
                continue
            confirmed.add(camp.id)
            if self._is_side_only(rt, camp):
                continue  # ikinci kanalın dakikaları ana kanaldaki kampanyalara eklenmez
            gained = max(gained, *(r.current_minutes - before[r.id] for r in camp.rewards))
            advanced = any(r.current_minutes > before[r.id] for r in camp.rewards if r.id in updates)
            if (
                advanced
                and len(updates) == 1
                and session is not None
                and camp.id != session.campaign_id
                and not session.manual_override
                and camp.can_watch_on(session.channel)
            ):
                # Aynı oyunun başka kampanyası ilerliyor: paneli ve durma denetimini ona göre güncelle
                session.campaign_id, session.campaign_name = camp.id, camp.name
                session.game_name = camp.game_name
                session.acl_based = not camp.is_general
        if session is not None and gained > 0:
            self._estimate_siblings(rt, [c for c in self._progressing_campaigns(rt, session) if c.id not in confirmed], gained)
        self._update_campaign_counters(rt)

    def _estimate_siblings(self, rt: _PlatformRuntime, campaigns: list[DropCampaign], gained: int) -> None:
        """Platform yalnızca bir ödülü bildirir; aynı kanaldaki öbür kampanyalar taramaya kadar tahminle ilerletilir."""
        for reward in (r for c in campaigns for r in c.earnable_rewards(utc_now())):
            left = reward.remaining_minutes
            before = reward.extra_minutes
            reward.extra_minutes = min(before + gained, _MAX_EXTRA_MINUTES, left)
            if before < left <= reward.extra_minutes:
                rt.refresh_requested = True  # süresi dolmuş görünüyor; ödül beklemeden alınabilsin

    async def _review_session(self, rt: _PlatformRuntime, session: WatchSession, now_m: float) -> float | None:
        """Aktif ödül değişti mi, kampanya bitti mi, ilerleme durdu mu?"""
        prov = rt.provider
        camp = next((c for c in rt.campaigns if c.id == session.campaign_id), None)
        item = next((q for q in self.queue if q.id == session.queue_item_id), None) if session.queue_item_id else None
        # Kanalı kullanıcı seçtiyse (ya da kuyrukta süre verdiyse) ödül durumu izlemeyi bitirmez
        stays = bool(rt.status.manual_channel_login) or (item is not None and item.target_minutes > 0)
        if camp is None:
            if stays or item is not None or session.campaign_id is None or not rt.campaigns:
                return None
            self.log("INFO", prov.name, f"{session.campaign_name} artık listede yok, sonrakine geçiliyor.")
            await self._end_session(rt)
            return 0.0
        watchable = camp.next_watchable_reward(utc_now())
        # Dakikalar geç onaylandığı için sınırdaki ödül hemen bırakılmaz; elle seçilen kampanya hiç bırakılmaz
        reward = watchable if session.manual_override else self._next_reward(camp, slack=5)
        if reward is None:
            if stays:
                return None
            if item is not None:
                return await self._finish_queue_item(rt, item, "ödüllerin süresi doldu")
            if watchable is not None:
                reason = f"{camp.name}: kalan ödül kampanya bitmeden yetişmiyor, sıradakine geçiliyor."
            elif camp.ready_count > 0:
                reason = f"{camp.name}: ödül alınmayı bekliyor, sıradaki kampanyaya geçiliyor."
            else:
                reason = f"Kampanya tamamlandı: {camp.name}. Sonrakine geçiliyor."
            self.log("INFO", prov.name, reason)
            await self._end_session(rt)
            rt.refresh_requested = True
            self._schedule_state_broadcast()
            return 0.0
        session.active_reward_id = reward.id
        session.active_reward_name = reward.name
        if prov.tier != "full" and not camp.reports_progress:
            return await self._take_turns(rt, session, camp)
        if (delay := await self._next_turn(rt, session, camp, reward)) is not None:
            return delay

        if rt.last_progress_key != reward.id or reward.current_minutes > rt.last_progress_value:
            if rt.last_progress_key == reward.id:
                rt.stalls.pop(session.channel.login, None)  # ilerleme geldi, kanal sağlam
            self._reset_progress_stall_tracker(rt, reward)
            return None
        stalled = now_m - rt.last_progress_changed_mono
        reward.extra_minutes = min(int(stalled // 60), _MAX_EXTRA_MINUTES, reward.remaining_minutes)
        if stays or stalled < self.config.stall_rotate_minutes * 60:
            return None
        if await self._second_game_took_over(rt):
            self._reset_progress_stall_tracker(rt, reward)
            return None
        hint = ""
        if platform_of(prov.name) == "kick" and self.config.kick_watch_mode == KickWatchMode.WS_HLS:
            hint = " (İlerleme hiç artmıyorsa Ayarlar > Kick İzleme Modu'ndan 'Tarayıcı Lite' seçin.)"
        self.log(
            "WARNING",
            prov.name,
            f"{session.channel.display_name} kanalında {self.config.stall_rotate_minutes} dk boyunca "
            f"ilerleme artmadı, başka kanala geçiliyor.{hint}",
        )
        reward.extra_minutes = 0
        strikes = rt.stalls[session.channel.login] = rt.stalls.get(session.channel.login, 0) + 1
        rt.skipped_channels[session.channel.login] = now_m + min(
            _STALL_SKIP_SECONDS * 2 ** (strikes - 1), _STALL_SKIP_MAX_SECONDS
        )
        self._retry_queue_item(session.queue_item_id, "İlerleme artmadı")
        await self._end_session(rt)
        self._schedule_state_broadcast()
        return 0.0

    async def _collect_channel_points(self, rt: _PlatformRuntime, session: WatchSession, now_m: float) -> None:
        if not self.config.auto_claim_channel_points or not self._earns_points(rt):
            rt.points_claims.clear()
            return
        prov = rt.provider
        while rt.points_claims:
            channel_id, claim_id = rt.points_claims.popitem()
            if await prov.claim_channel_points(channel_id, claim_id):
                rt.status.channel_points_claimed += 1
                self.log("INFO", prov.name, "Bonus kanal puanı toplandı.")
        # Bonuslar canlı haber veriliyorsa seyrek yoklama yalnızca güvence içindir
        gap = _REALTIME_POINTS_POLL if prov.is_realtime_active() else float(self.config.progress_poll_seconds)
        if now_m - rt.last_points_poll_mono < gap:
            return
        rt.last_points_poll_mono = now_m
        with contextlib.suppress(Exception):
            rt.status.channel_points_claimed += max(0, await prov.check_and_claim_channel_points(session.channel))

    # --- Canlı olaylar ve takip edilen kanallar (TwitchDropsMiner çalışma biçimi) ---

    async def _sync_realtime(self, rt: _PlatformRuntime) -> None:
        prov = rt.provider
        if not prov.supports_realtime:
            return
        active = prov.realtime_status() is not None
        if self.config.realtime_updates and not active:
            await prov.start_realtime()
            rt.topics_dirty = True
        elif active and not self.config.realtime_updates:
            await prov.stop_realtime()
            rt.online_due.clear()
        rt.status.realtime = prov.realtime_status()

    def _on_provider_event(self, rt: _PlatformRuntime, event: ProviderEvent) -> None:
        """Sağlayıcıdan gelen canlı olayı işler. Ağ isteği yapmaz; işleri işçi döngüsüne bırakır."""
        data = event.data
        if event.kind == "realtime_status":
            rt.status.realtime = rt.provider.realtime_status()
            self._schedule_state_broadcast()
        elif event.kind in ("drop_progress", "drop_claim"):
            self._on_drop_event(rt, data)
        elif event.kind == "inventory_changed":
            rt.refresh_requested = True
            rt.wake_event.set()
        elif event.kind in ("points_earned", "points_balance"):
            self._on_points_event(rt, event)
        elif event.kind == "raid":
            rt.raids[data["raid_id"]] = data["target_login"]
            rt.wake_event.set()
        elif event.kind == "codes_changed":
            rt.codes_due = True
        elif event.kind == "points_claimable":
            rt.points_claims[data["channel_id"]] = data["claim_id"]
        else:
            channel = next((c for c in rt.tracked_channels.values() if c.id == data["channel_id"]), None)
            if channel is not None:
                self._on_channel_event(rt, channel, event)

    def _on_drop_event(self, rt: _PlatformRuntime, data: dict[str, Any]) -> None:
        camp, reward = next(((c, r) for c in rt.campaigns for r in c.rewards if r.id == data["reward_id"]), (None, None))
        if camp is None or reward is None:
            if data["reward_id"] not in rt.unknown_rewards:
                rt.unknown_rewards.add(data["reward_id"])
                rt.refresh_requested = True  # Taramadan sonra yayınlanmış yeni bir kampanya olabilir
                rt.wake_event.set()
            return
        rt.last_progress_event_mono = time.monotonic()
        if claim_id := data.get("claim_id"):
            reward.claim_id = claim_id
        self._apply_progress(rt, {reward.id: data.get("minutes", reward.required_minutes)})
        session = rt.status.watch_session
        if session is not None and not reward.is_claimed and not self._is_side_only(rt, camp):
            session.active_reward_id, session.active_reward_name = reward.id, reward.name
            if rt.last_progress_key != reward.id or reward.current_minutes > rt.last_progress_value:
                self._reset_progress_stall_tracker(rt, reward)
        if reward.is_ready_to_claim:
            rt.claim_due = True
            rt.wake_event.set()
        self._schedule_state_broadcast()

    def _on_channel_event(self, rt: _PlatformRuntime, channel: LiveChannel, event: ProviderEvent) -> None:
        data = event.data
        login = channel.login.lower()
        session = rt.status.watch_session
        watching = session is not None and session.channel.login.lower() == login
        delay = float(self.config.online_delay_seconds)
        if event.kind == "viewers":
            channel.viewers = data["viewers"]
            if watching and session is not None:
                session.channel.viewers = channel.viewers
            if not channel.is_live and channel.viewers > 0:
                rt.online_due.setdefault(login, time.monotonic() + delay)
        elif event.kind == "stream_up":
            rt.online_due.setdefault(login, time.monotonic() + delay)
            if delay < 30:
                rt.wake_event.set()
        elif event.kind == "stream_down":
            channel.is_live = False
            channel.viewers = 0
            rt.online_due.pop(login, None)
            if watching and session is not None:
                self.log("INFO", rt.provider.name, f"{channel.display_name} yayını kapattı, kanal değiştiriliyor.")
                self._retry_queue_item(session.queue_item_id, "Yayın kapandı")
                rt.skipped_channels[channel.login] = time.monotonic() + _OFFLINE_SKIP_SECONDS
                rt.request_rewatch()
        elif event.kind == "channel_updated":
            channel.title = data["title"] or channel.title
            if not data["game_id"] or data["game_id"] == channel.game_id:
                return
            channel.game_id, channel.game_name = data["game_id"], data["game_name"]
            if not watching or session is None:
                rt.switch_check = rt.switch_check or channel.is_live
                return
            session.channel.game_id, session.channel.game_name = channel.game_id, channel.game_name
            camp = next((c for c in rt.campaigns if c.id == session.campaign_id), None)
            if camp is not None and not session.queue_item_id and not camp.can_watch_on(channel):
                self.log(
                    "INFO",
                    rt.provider.name,
                    f"{channel.display_name} oyunu değiştirdi ({channel.game_name}), kanal değiştiriliyor.",
                )
                rt.request_rewatch()

    async def _verify_online_channels(self, rt: _PlatformRuntime) -> None:
        """Yayın açan kanalı, başlık ve oyun yerleşsin diye kısa bir gecikmeden sonra doğrular."""
        now_m = time.monotonic()
        for login in [name for name, due in rt.online_due.items() if due <= now_m][:10]:
            rt.online_due.pop(login, None)
            tracked = rt.tracked_channels.get(login)
            if tracked is None:
                continue
            try:
                fresh = await rt.provider.resolve_channel(tracked.login)
            except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
                raise
            except Exception as exc:
                self.log("DEBUG", rt.provider.name, f"{tracked.display_name} doğrulanamadı: {exc}")
                rt.online_due[login] = now_m + 60
                continue
            tracked.is_live = fresh is not None
            if fresh is None:
                continue
            fresh.acl_based = tracked.acl_based
            fresh.avatar_url = fresh.avatar_url or tracked.avatar_url
            rt.tracked_channels[login] = fresh
            rt.skipped_channels.pop(tracked.login, None)
            rt.switch_check = True
            self.log("DEBUG", rt.provider.name, f"{fresh.display_name} yayına girdi ({fresh.game_name}).")

    async def _switch_if_better(self, rt: _PlatformRuntime) -> None:
        """Daha öncelikli bir oyun, aynı oyunun özel yayıncısı ya da daha çok ödül veren kanalı canlıysa ona geçer."""
        session = rt.status.watch_session
        if (
            session is None
            or session.manual_override
            or session.queue_item_id
            or not self.config.preempt_higher_priority
        ):
            return
        ordered = self._candidates(rt)
        ranks = self._ranks(rt, ordered)
        current = self._session_rank(session, ordered, ranks)
        now_m = time.monotonic()
        counts = drop_counts(ordered, utc_now()) if self.config.multi_drop else dict.fromkeys(ranks, 0)
        here = drops_on(session.channel, ordered, counts)
        best: tuple[tuple[int, int, int, int], DropCampaign, LiveChannel] | None = None
        for channel in rt.tracked_channels.values():
            if not channel.is_live or rt.skipped_channels.get(channel.login, 0.0) > now_m:
                continue
            match = match_channel(channel, ordered, ranks)
            if match is None or match[0] > current:
                continue
            drops = drops_on(channel, ordered, counts)
            if match[0] == current and drops <= here:
                continue
            key = (*match[0], -drops, -channel.viewers)
            if best is None or key < best[0]:
                best = (key, match[1], channel)
        if best is None:
            return
        _, camp, channel = best
        self.log(
            "INFO",
            rt.provider.name,
            f"{'Daha öncelikli' if best[0][:2] < current else 'Daha çok ödül veren'} kanal canlı: "
            f"{channel.display_name} ({camp.game_name} — {camp.name}); geçiş yapılıyor.",
        )
        await self._end_session(rt)
        rt.next_target = (camp.id, channel.login)

    async def _live_channels_for(self, rt: _PlatformRuntime, camp: DropCampaign) -> list[LiveChannel]:
        """Canlı takip edilen kanalları ağ isteği yapmadan kullanır; yetmezse platformda arar."""
        if rt.provider.is_realtime_active():
            tracked = list(rt.tracked_channels.values())
            live = [c for c in tracked if c.is_live and c.login not in rt.skipped_channels and camp.can_watch_on(c)]
            if live:
                return sorted(live, key=lambda c: -c.viewers)
            known = {c.id for c in tracked}
            if not camp.is_general and camp.allowed_channel_ids and known.issuperset(camp.allowed_channel_ids):
                return []  # Yayıncıların tamamı dinleniyor; yayın açılınca haber gelecek
        channels = await rt.provider.find_live_channels(camp)
        if rt.provider.supports_realtime:
            channels = [c for c in channels if camp.can_watch_on(c)]
        for ch in channels:
            ch.acl_based = not camp.is_general
        if camp.is_general:
            self._record_tracked_channels(rt, channels)
        else:
            self._note_live(camp, channels)
            self._record_tracked_channels(rt, channels[: max(6, self._pool_limit(rt) // 3)])
        return channels

    @staticmethod
    def _note_live(camp: DropCampaign, channels: list[LiveChannel]) -> None:
        live = [c.login for c in channels if c.is_live and camp.progresses_on(c)]
        camp.live_channels, camp.extra["live"] = len(live), live

    async def get_campaign_channels(self, platform: str, campaign_id: str) -> dict[str, Any]:
        """Kampanyanın geçerli olduğu kanallar: önce ödülü şu an verenler, sonra diğerleri."""
        rt = self._require_runtime(platform)
        camp = next((c for c in rt.campaigns if c.id == campaign_id), None)
        if camp is None:
            raise ValueError("Kampanya bulunamadı.")
        error = ""
        found: dict[str, LiveChannel] = {}
        try:
            for ch in await rt.provider.list_campaign_channels(camp, _LISTED_CHANNELS):
                found.setdefault(ch.login.lower(), ch)
            if not camp.is_general:
                self._note_live(camp, list(found.values()))
                self._schedule_state_broadcast()
        except ProviderError as exc:
            error = str(exc)
        rows = [
            {
                "login": ch.login, "display_name": ch.display_name, "url": ch.url, "game_name": ch.game_name,
                "viewers": ch.viewers, "is_live": ch.is_live, "gives_drops": ch.is_live and camp.progresses_on(ch),
            }
            for ch in found.values()
        ]
        names = [(p.login, p.display_name, p.url) for p in camp.allowed_channels] or [(x, x, "") for x in camp.allowed_channel_logins]
        rows += [
            {"login": login, "display_name": name, "url": url, "game_name": "", "viewers": 0, "is_live": False, "gives_drops": False}
            for login, name, url in names
            if login.lower() not in found
        ]
        rows.sort(key=lambda r: (not r["gives_drops"], not r["is_live"], -r["viewers"], r["login"].lower()))
        return {"channels": rows, "live": sum(r["gives_drops"] for r in rows), "total": len(rows), "error": error}

    async def _rebuild_channel_pool(self, rt: _PlatformRuntime) -> None:
        """Öncelik sırasındaki kampanyaların kanallarını toplayıp canlı olarak dinlemeye alır."""
        prov = rt.provider
        if prov.realtime_status() is None:
            return
        if rt.pool_dirty:
            rt.pool_dirty = False
            await self._collect_channel_pool(rt)
        if rt.topics_dirty:
            rt.topics_dirty = False
            session = rt.status.watch_session
            ids = [session.channel.id] if session else []
            ids += [c.id for c in rt.tracked_channels.values() if c.id]
            await prov.track_channels(ids)

    async def _collect_channel_pool(self, rt: _PlatformRuntime) -> None:
        prov = rt.provider
        ordered = self._candidates(rt)
        limit = self._pool_limit(rt)
        per_game = max(6, limit // 6)
        pool: dict[str, LiveChannel] = {}
        session = rt.status.watch_session
        if session is not None:
            pool[session.channel.login.lower()] = session.channel
        searched: set[str] = set()
        waiting: list[LiveChannel] = []
        # Özel yayıncı listeleri önce: bu kanallar kampanyanın tek yolu. Yine de genel kampanyalara üçte bir yer kalır
        for camp in sorted(ordered, key=lambda c: c.is_general):
            room = limit - len(pool)
            game = game_key(camp.game_name)
            if room <= 0 or rt.stop_event.is_set():
                break
            if camp.is_general and game in searched:
                continue
            try:
                found = await prov.list_campaign_channels(camp, min(room, per_game) if camp.is_general else _LISTED_CHANNELS)
            except (AuthRequiredError, ChallengeRequiredError, RateLimitedError):
                rt.pool_dirty = True
                raise
            except Exception as exc:
                self.log("DEBUG", prov.name, f"{camp.game_name} kanalları toplanamadı: {exc}")
                continue
            if camp.is_general:
                searched.add(game)
            else:
                self._note_live(camp, found)
                share = max(0, min(per_game, limit * 2 // 3 - len(pool)))
                found, rest = found[:share], found[share:]
                waiting += rest
            for ch in found:
                known = pool.setdefault(ch.login.lower(), ch)
                known.acl_based = known.acl_based or not camp.is_general
        for ch in waiting:  # boş kalan yer uzun listelerin sıradaki yayıncılarına
            if len(pool) >= limit:
                break
            ch.acl_based = True
            pool.setdefault(ch.login.lower(), ch)
        rt.online_due = {login: due for login, due in rt.online_due.items() if login in pool}
        rt.tracked_channels = pool
        rt.status.tracked_channels_count = len(pool)
        rt.topics_dirty = True
        rt.switch_check = True
        rt.wake_event.set()

    async def _poll_higher_priority(self, rt: _PlatformRuntime) -> None:
        """Canlı bildirimi olmayan platformlarda daha öncelikli kampanyaları aralıklarla yoklar."""
        prov = rt.provider
        now_m = time.monotonic()
        session = rt.status.watch_session
        gap = max(180, self.config.progress_poll_seconds * 3)
        if prov.is_realtime_active():
            gap = max(gap, 600)  # Kanallar zaten dinleniyor; bu yalnızca yeni açılan yayınlar için
        if (
            not self.config.preempt_higher_priority
            or session is None
            or session.manual_override
            or session.queue_item_id
            or (now_m - rt.last_preempt_check_mono) < gap
        ):
            return
        rt.last_preempt_check_mono = now_m
        ordered = self._watch_order(rt)
        ranks = self._ranks(rt, ordered)
        current_rank = self._session_rank(session, ordered, ranks)[0]
        cur_idx = next((i for i, c in enumerate(ordered) if c.id == session.campaign_id), len(ordered))
        realtime = prov.is_realtime_active()
        for higher in ordered[:cur_idx]:
            if prov.supports_realtime and ranks[higher.id][0] >= current_rank:
                continue  # Aynı oyunun kampanyaları aynı kanalda birlikte ilerler
            try:
                channels = await prov.find_live_channels(higher)
                if not higher.is_general:
                    self._note_live(higher, channels)
                    channels = channels[: max(6, self._pool_limit(rt) // 3)]
                self._record_tracked_channels(rt, channels)
            except Exception:
                channels = []
            if not channels:
                rt.candidate_first_seen.pop(higher.id, None)
                continue
            if realtime:
                rt.switch_check = True
                rt.wake_event.set()
                return
            first = rt.candidate_first_seen.setdefault(higher.id, now_m)
            if (now_m - first) >= self.config.online_delay_seconds:
                self.log(
                    "INFO",
                    prov.name,
                    f"Daha yüksek öncelikli kampanya canlı ({higher.game_name} — {higher.name}); geçiş yapılıyor.",
                )
                rt.candidate_first_seen.pop(higher.id, None)
                await self._end_session(rt)
                return

    # --- Duraklatma ve kendiliğinden devam etme ---

    def _release_live_queue_items(self, platform: str) -> None:
        for q in self.queue:
            if q.platform == platform and q.status == "live":
                q.status = "queued"

    def _set_attention(self, rt: _PlatformRuntime, kind: AttentionKind, message: str) -> None:
        prev = rt.status.attention
        same = prev is not None and prev.kind == kind
        rt.status.attention = PlatformAttention(
            kind=kind,
            message=message,
            since=prev.since if same and prev else iso_now(),
            retry_at=prev.retry_at if same and prev else None,
            mining_paused=rt.resume_pending,
            action_url=rt.provider.get_site_url() if kind == "challenge" else None,
        )
        rt.status.last_error = message
        rt.status.status_message = _ATTENTION_TITLES[kind]
        if kind in ("auth", "challenge"):
            rt.status.state = PlatformState.AUTH_REQUIRED

    def _set_retry_at(self, rt: _PlatformRuntime, delay: float) -> None:
        if rt.status.attention is not None:
            rt.status.attention.retry_at = (utc_now() + timedelta(seconds=delay)).isoformat()

    def _clear_attention(self, rt: _PlatformRuntime) -> None:
        rt.status.attention = None
        rt.status.last_error = None
        if rt.status.state == PlatformState.AUTH_REQUIRED:
            rt.status.state = PlatformState.IDLE

    def _note_waiting(self, rt: _PlatformRuntime, kind: AttentionKind, message: str, delay: float) -> None:
        """Madencilik açıkken geçici bekleme durumunu gösterir; izleme varsa durum etiketi korunur."""
        prev_message = rt.status.status_message
        self._set_attention(rt, kind, message)
        self._set_retry_at(rt, delay)
        if rt.status.watch_session is not None:
            rt.status.status_message = prev_message
        else:
            rt.status.state = PlatformState.WAITING if kind == "rate_limit" else PlatformState.ERROR
        self._schedule_state_broadcast()

    async def _notify_attention(self, rt: _PlatformRuntime) -> None:
        """Aynı sorun için yalnızca bir kez masaüstü/Discord/Telegram bildirimi gönderir."""
        attention = rt.status.attention
        if attention is None or rt.attention_notified:
            return
        rt.attention_notified = True
        await self._send_notification(
            event="attention",
            title=f"{_ATTENTION_TITLES[attention.kind]} — {rt.provider.display_name}",
            message=attention.message,
            color=0xF59E0B,
            url=attention.action_url,
        )

    async def _halt_for_attention(self, rt: _PlatformRuntime, exc: Exception) -> None:
        """Oturum/doğrulama sorununda madenciliği güvenle duraklatır ve kullanıcıya haber verir."""
        prov = rt.provider
        for stop in (prov.stop_watch, partial(self._stop_side_watch, rt), prov.stop_realtime):
            with contextlib.suppress(Exception):
                await stop()
        rt.reset_live_state()
        rt.status.realtime = None
        rt.status.watch_session = None
        rt.status.running = False
        rt.resume_pending = True
        self._release_live_queue_items(prov.name)
        self.log("WARNING", prov.name, f"Madencilik duraklatıldı: {exc}")
        if isinstance(exc, ChallengeRequiredError):
            self._set_attention(rt, "challenge", str(exc))
            rt.challenge_strikes += 1
            self._schedule_recheck(rt, "challenge")
        else:
            self._set_attention(rt, "auth", str(exc))
            rt.status.account.authenticated = False
        self._schedule_state_broadcast()
        await self._notify_attention(rt)

    def _cancel_recheck(self, rt: _PlatformRuntime) -> None:
        task, rt.recheck_task = rt.recheck_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _cancel_recovery(self, rt: _PlatformRuntime) -> None:
        self._cancel_recheck(rt)
        rt.resume_pending = False
        attention = rt.status.attention
        if attention is None:
            return
        if attention.kind in ("rate_limit", "connection"):
            self._clear_attention(rt)
        else:
            attention.retry_at = None
            attention.mining_paused = False

    def _schedule_recheck(self, rt: _PlatformRuntime, kind: AttentionKind) -> None:
        self._cancel_recheck(rt)
        rt.recheck_task = asyncio.create_task(self._recheck_loop(rt, kind), name=f"recheck-{rt.provider.name}")

    async def _recheck_loop(self, rt: _PlatformRuntime, kind: AttentionKind) -> None:
        """Platformu rahat bırakıp uzun aralıklarla tek istekle yoklar; düzelince devam eder."""
        attempt = 0
        min_delay = 0.0
        while True:
            if kind == "challenge":
                delay = backoff_seconds(
                    max(1, rt.challenge_strikes) + attempt, _CHALLENGE_RECHECK_BASE, _CHALLENGE_RECHECK_MAX
                )
            else:
                delay = backoff_seconds(attempt + 1, _CONNECTION_RECHECK_BASE, _CONNECTION_RECHECK_MAX)
            delay = max(delay, min_delay)
            attempt += 1
            min_delay = 0.0
            self._set_retry_at(rt, delay)
            self._schedule_state_broadcast()
            await asyncio.sleep(delay)
            while rt.login_task_active:  # Kullanıcı doğrulamayı yaparken araya girme
                await asyncio.sleep(_LOGIN_WINDOW_POLL_SECONDS)
            try:
                await self._recover(rt)
                return
            except ChallengeRequiredError:
                if kind != "challenge":
                    kind, attempt = "challenge", 0
                await self._notify_attention(rt)
            except AuthRequiredError:
                self._schedule_state_broadcast()
                await self._notify_attention(rt)
                return
            except RateLimitedError as exc:
                min_delay = exc.retry_after
            except Exception as exc:
                self.log("DEBUG", rt.provider.name, f"Yeniden deneme başarısız: {exc}")

    async def _recover(self, rt: _PlatformRuntime) -> None:
        """Oturumu tek istekle doğrular; geçerliyse duraklatılmış madenciliği sürdürür."""
        name = rt.provider.name
        acc = await self.validate_platform(name)
        if not acc.authenticated:
            message = acc.error or f"{rt.provider.display_name} için tekrar giriş yapın."
            self._cancel_recheck(rt)  # Süresi dolan oturum beklemekle düzelmez; yeni giriş gerekir
            self._set_attention(rt, "auth", message)
            rt.status.attention.retry_at = None
            raise AuthRequiredError(message)
        other_running = any(r.status.running for r in self._runtimes.values() if r is not rt)
        if rt.resume_pending and (self.config.simultaneous_mining or not other_running):
            self.log("INFO", name, "Madencilik kaldığı yerden devam ediyor.")
            await self.start_platform(name)
            return
        self._cancel_recovery(rt)
        self._clear_attention(rt)
        with contextlib.suppress(Exception):
            await self.refresh_campaigns(name, quiet=True)
        self._schedule_state_broadcast()

    async def resume_platform(self, platform: str) -> None:
        """Kullanıcı doğrulamayı tamamladığında duraklatılmış madenciliği hemen sürdürür."""
        rt = self._require_runtime(platform)
        if rt.status.running:
            return
        was_pending = rt.resume_pending
        rt.resume_pending = True
        try:
            await self._recover(rt)
        except Exception:
            rt.resume_pending = was_pending
            if rt.status.attention is not None:
                rt.status.attention.mining_paused = was_pending
            self._schedule_state_broadcast()
            raise
