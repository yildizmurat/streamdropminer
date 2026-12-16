from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

from .autostart import set_os_autostart
from .bandwidth import BandwidthTracker
from .cookies_io import cookies_to_login_payload, import_cookies_from_browser, parse_netscape_cookies
from .desktop import build_helper_cmd, has_webengine, subprocess_kwargs
from .env_config import RuntimeEnv
from .models import (
    AppConfig,
    CampaignStatus,
    ChannelPreview,
    ClaimedRecord,
    DropCampaign,
    DropReward,
    KickDropScope,
    KickWatchMode,
    LiveChannel,
    LogEntry,
    PlatformAccount,
    PlatformState,
    PlatformStatus,
    PriorityMode,
    QueueItem,
    SubRewardReminder,
    WatchSession,
    iso_now,
)
from . import APP_NAME, __version__
from .notifications import Notifier
from .providers import AuthRequiredError, ChallengeRequiredError, PlatformProvider, ProviderError, create_providers
from .storage import LocalStore


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


_LOG_LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
_GENERIC_GAME_NAMES = {
    "", "twitch", "kick", "chzzk", "soop", "steam", "youtube",
    "vkvideo", "vk video live", "bilibili", "bilibili live", "douyu", "facebook", "facebook gaming",
    "just chatting",
}


def _norm(text: str) -> str:
    return text.strip().lower()


def _games_match(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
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
        if "sooplive.com" in host and parts:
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
    now: datetime | None = None,
) -> list[DropCampaign]:
    """Öncelik listesi ve öncelik moduna göre uygun aktif kampanyaları sıralar."""
    ref_now = now or datetime.now(timezone.utc)
    priority_map = {_norm(g): idx for idx, g in enumerate(config.priority_games) if g.strip()}
    excluded = {_norm(g) for g in config.excluded_games if g.strip()}

    eligible: list[DropCampaign] = []
    for camp in campaigns:
        if camp.status != CampaignStatus.ACTIVE:
            continue
        if camp.is_finished:
            continue
        if _norm(camp.game_name) in excluded or _norm(camp.name) in excluded:
            continue
        if config.skip_unlinked_campaigns and not camp.is_account_linked:
            continue
        if not config.include_badges_emotes and camp.has_only_badges_or_emotes:
            continue
        if camp.next_earnable_reward() is None:
            continue
        if camp.platform == "kick":
            scope = getattr(config, "kick_drop_scope", KickDropScope.ALL)
            if scope == KickDropScope.STREAMERS_ONLY and camp.is_general:
                continue
            if scope == KickDropScope.GENERAL_ONLY and not camp.is_general:
                continue
        in_priority = _norm(camp.game_name) in priority_map
        if config.priority_mode == PriorityMode.PRIORITY_ONLY and not in_priority:
            continue
        eligible.append(camp)

    def _sort_key(camp: DropCampaign) -> tuple[Any, ...]:
        g_norm = _norm(camp.game_name)
        in_prio = g_norm in priority_map
        prio_rank = priority_map.get(g_norm, 10_000)
        ends_dt = _parse_iso(camp.ends_at)
        ends_ts = ends_dt.timestamp() if ends_dt else float("inf")
        rem_min = max(1, camp.total_remaining_minutes)
        kick_scope_rank = (
            0
            if (camp.platform == "kick" and getattr(config, "kick_drop_scope", KickDropScope.ALL) == KickDropScope.STREAMERS_FIRST and not camp.is_general)
            else (
                1
                if (camp.platform == "kick" and getattr(config, "kick_drop_scope", KickDropScope.ALL) == KickDropScope.STREAMERS_FIRST)
                else 0
            )
        )

        if config.priority_mode == PriorityMode.LOWEST_AVAILABILITY:
            if ends_dt is not None:
                avail_min = max(0.0, (ends_dt - ref_now).total_seconds() / 60.0)
                ratio = avail_min / rem_min
            else:
                ratio = float("inf")
            return (0 if in_prio else 1, prio_rank, kick_scope_rank, ratio, ends_ts, camp.name.lower())

        # PRIORITY_ONLY veya ENDING_SOONEST
        return (0 if in_prio else 1, prio_rank, kick_scope_rank, ends_ts, camp.name.lower())

    eligible.sort(key=_sort_key)
    return eligible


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
    skipped_channels: dict[str, float] = field(default_factory=dict)  # login -> expire monotonic
    last_refresh_mono: float = 0.0
    last_progress_mono: float = 0.0
    last_preempt_check_mono: float = 0.0
    last_progress_key: str | None = None
    last_progress_value: int = -1
    last_progress_changed_mono: float = 0.0
    consecutive_tick_failures: int = 0
    login_task_active: bool = False


class MinerEngine:
    """Tüm platform sağlayıcılarını eşzamanlı yöneten ana drop madencisi motoru."""

    def __init__(self, store: LocalStore | None = None, runtime_env: RuntimeEnv | None = None) -> None:
        self.runtime_env = runtime_env or RuntimeEnv()
        self.store = store or LocalStore(self.runtime_env.data_dir)
        self.config: AppConfig = self.store.load_config()
        if self.runtime_env.config_overrides:
            merged_cfg = self.config.model_dump()
            merged_cfg.update(self.runtime_env.config_overrides)
            with contextlib.suppress(Exception):
                self.config = AppConfig.model_validate(merged_cfg)
        self.bandwidth = BandwidthTracker(self.store.load_stats())
        self.notifier = Notifier()
        self.claimed_history: list[ClaimedRecord] = self.store.load_claimed_history()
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
        self._started = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._broadcast_scheduled = False
        self.browser_support_available = (not self.runtime_env.headless) and has_webengine()

        providers = create_providers(
            config_getter=lambda: self.config,
            bandwidth=self.bandwidth,
            log_fn=self.log,
            save_session_fn=self._save_session,
            saved_sessions=self._sessions,
        )
        self._runtimes: dict[str, _PlatformRuntime] = {}
        for name, prov in providers.items():
            prov.data_dir = self.store.data_dir
            enabled = bool(self.config.enabled_platforms.get(name, True))
            status = PlatformStatus(
                platform=name,
                display_name=prov.display_name,
                accent_color=prov.accent_color,
                enabled=enabled,
                running=False,
                state=PlatformState.IDLE,
                status_message="Hazır",
                account=PlatformAccount(platform=name),
                watch_mode=prov.get_watch_mode_label(),
                supports_public_campaigns=prov.supports_public_campaigns,
                capabilities=list(prov.capabilities),
                tier=prov.tier,
                tagline=prov.tagline,
                login_spec=prov.get_login_spec(),
            )
            self._runtimes[name] = _PlatformRuntime(provider=prov, status=status)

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

        loop.call_soon(_flush)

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
        rt.status.ready_rewards_count = sum(c.ready_count for c in rt.campaigns if c.status != CampaignStatus.EXPIRED or c.ready_count > 0)

    def get_state_snapshot(self) -> dict[str, Any]:
        # Not: Qt sistem tepsisi bu metodu farklı iş parçacığından çağırabilir;
        # rt.status alanlarını burada mutate etmeden salt-okunur kopya üretiriz.
        platforms: dict[str, Any] = {}
        all_games: set[str] = set()
        cfg = self.config
        for name, rt in list(self._runtimes.items()):
            dump = rt.status.model_dump(mode="json")
            dump["watch_mode"] = rt.provider.get_watch_mode_label()
            dump["enabled"] = bool(cfg.enabled_platforms.get(name, True))
            if dump.get("watch_session") is not None:
                dump["watch_session"]["blocked_media_requests"] = rt.provider.blocked_media_requests
            dump["login_in_progress"] = rt.login_task_active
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
            "sub_rewards": sub_list,
            "sub_rewards_count": len(sub_list),
            "sub_rewards_matched_count": matched_subs,
            "sub_rewards_unread_count": unread_subs,
            "queue": [q.to_public_dict() for q in list(self.queue)],
            "queue_running": self.queue_running,
            "browser_support_available": self.browser_support_available,
            "sessions_encrypted": self.store.sessions_encrypted,
            "is_remote_exposed": self.runtime_env.is_remote_exposed,
            "panel_auth_enabled": bool(self.runtime_env.web_password),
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
        rows: list[dict[str, Any]] = []
        for rt in targets:
            for ch in list(rt.tracked_channels.values()):
                rows.append(ch.model_dump(mode="json", exclude={"extra"}))
        rows.sort(key=lambda c: (-int(c.get("viewers") or 0), str(c.get("login") or "")))
        return rows

    def _record_tracked_channels(self, rt: _PlatformRuntime, channels: list[LiveChannel]) -> None:
        if not channels:
            return
        max_keep = min(199, max(40, int(self.config.connection_quality or 1) * 35))
        for ch in channels:
            rt.tracked_channels[ch.login.lower()] = ch
        if len(rt.tracked_channels) > max_keep:
            top = sorted(rt.tracked_channels.values(), key=lambda c: c.viewers, reverse=True)[:max_keep]
            rt.tracked_channels = {c.login.lower(): c for c in top}
        rt.status.tracked_channels_count = len(rt.tracked_channels)

    def _collect_user_game_sets(self) -> tuple[list[str], list[str], list[str], list[str]]:
        prio = [g for g in self.config.priority_games if g.strip()]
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
        title: str,
        message: str,
        color: int = 0x53FC18,
        url: str | None = None,
    ) -> tuple[bool, str | None]:
        return await self.notifier.notify(
            title=title,
            message=message,
            color=color,
            webhook_url=self.config.discord_webhook_url,
            telegram_bot_token=self.config.telegram_bot_token,
            telegram_chat_id=self.config.telegram_chat_id,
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
                g_key = f"{item.id}:{_norm(focus_game or '')}"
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
        plat, channel, url = parse_queue_target(target, platform)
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
                rt.consecutive_tick_failures = 99
                rt.wake_event.set()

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
                        rt.consecutive_tick_failures = 99
                        rt.wake_event.set()
        else:
            raise ValueError(f"Geçersiz kuyruk işlemi: {action}")
        self._save_queue_now()
        self._schedule_state_broadcast()
        return item

    async def start_queue(self, platform: str | None = None) -> dict[str, str]:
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
                    rt.consecutive_tick_failures = 99
                    rt.wake_event.set()
                results[plat] = "baslatildi"
            except Exception as exc:
                results[plat] = f"hata: {exc}"
        if not results:
            self.queue_running = False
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
                rt.consecutive_tick_failures = 99
                rt.wake_event.set()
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
        cookies = parse_netscape_cookies(raw_text, platform)
        payload = cookies_to_login_payload(platform, cookies)
        return await self.login_with_token(platform, payload)

    async def import_browser_cookies(self, platform: str, browser: str = "auto") -> PlatformAccount:
        self._require_runtime(platform)
        cookies = await asyncio.to_thread(import_cookies_from_browser, platform, browser)
        payload = cookies_to_login_payload(platform, cookies)
        return await self.login_with_token(platform, payload)

    def get_debug_dump(self) -> dict[str, Any]:
        """Hata ayıklama için token/şifrelerden arındırılmış JSON özeti üretir."""
        cfg = self.config.model_dump(mode="json")
        if cfg.get("discord_webhook_url"):
            cfg["discord_webhook_url"] = "***REDACTED***"
        if cfg.get("telegram_bot_token"):
            cfg["telegram_bot_token"] = "***REDACTED***"
        if cfg.get("proxy_url") and "@" in cfg["proxy_url"]:
            cfg["proxy_url"] = "***REDACTED***"
        snap = self.get_state_snapshot()
        snap["config"] = cfg
        return {
            "generated_at": iso_now(),
            "app": APP_NAME,
            "version": __version__,
            "state": snap,
            "campaigns": self.get_campaigns_list(),
            "sub_rewards_all": self.get_sub_rewards(include_dismissed=True),
            "tracked_channels": self.get_tracked_channels()[:100],
            "logs": self.get_logs(150),
        }

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        self._loop = asyncio.get_running_loop()
        self.log("INFO", "system", "streamdropminer başlatılıyor...")

        async def _init_one(rt: _PlatformRuntime) -> None:
            prov = rt.provider
            if prov.has_saved_credentials():
                rt.status.state = PlatformState.AUTHENTICATING
                rt.status.status_message = "Kayıtlı oturum doğrulanıyor..."
                try:
                    acc = await prov.validate_session()
                    rt.status.account = acc
                    if acc.authenticated:
                        rt.status.status_message = f"Bağlı ({acc.username})"
                        self.log("INFO", prov.name, f"Kayıtlı oturum doğrulandı: {acc.username}")
                    else:
                        rt.status.state = PlatformState.AUTH_REQUIRED
                        rt.status.status_message = acc.error or "Tekrar giriş gerekiyor"
                except ChallengeRequiredError as exc:
                    rt.status.state = PlatformState.AUTH_REQUIRED
                    rt.status.last_error = str(exc)
                    rt.status.status_message = "Doğrulama gerekiyor"
                    self.log("WARNING", prov.name, str(exc))
                except Exception as exc:
                    rt.status.last_error = str(exc)
                    rt.status.status_message = "Oturum doğrulanamadı"
                    self.log("WARNING", prov.name, f"Oturum kontrol hatası: {exc}")
            else:
                rt.status.status_message = "Hesap bağlı değil"

            if rt.status.account.authenticated or prov.supports_public_campaigns:
                with contextlib.suppress(Exception):
                    await self.refresh_campaigns(prov.name, quiet=True)
            if rt.status.state in (PlatformState.AUTHENTICATING, PlatformState.FETCHING):
                rt.status.state = PlatformState.IDLE

        await asyncio.gather(*[_init_one(rt) for rt in self._runtimes.values()])
        self._stats_task = asyncio.create_task(self._persist_stats_loop())

        if self.config.auto_start_mining:
            for name, rt in self._runtimes.items():
                if rt.status.enabled and rt.status.account.authenticated:
                    await self.start_platform(name)
                    if not self.config.simultaneous_mining:
                        break

        self._schedule_state_broadcast()
        self.log("INFO", "system", "Hazır. Panel üzerinden madenciliği başlatabilirsiniz.")

    async def shutdown(self) -> None:
        if not self._started:
            return
        self._started = False
        self.log("INFO", "system", "Kapatılıyor, aktif bağlantılar temizleniyor...")
        await self.stop_all()
        if self._stats_task is not None:
            self._stats_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stats_task
            self._stats_task = None
        for rt in self._runtimes.values():
            with contextlib.suppress(Exception):
                await rt.provider.close()
        self.store.save_stats(self.bandwidth.export_raw())
        self.store.save_queue(self.queue)

    async def _persist_stats_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            with contextlib.suppress(Exception):
                self.store.save_stats(self.bandwidth.export_raw())
        self.store.save_queue(self.queue)

    def update_config(self, updates: dict[str, Any]) -> AppConfig:
        old_cfg = self.config
        merged = old_cfg.model_dump()
        for key, value in updates.items():
            if key == "enabled_platforms" and isinstance(value, dict):
                base_map = {name: True for name in self._runtimes}
                base_map.update(merged.get("enabled_platforms") or {})
                base_map.update({str(k): bool(v) for k, v in value.items()})
                merged["enabled_platforms"] = base_map
            else:
                merged[key] = value

        new_cfg = AppConfig.model_validate(merged)
        self.config = new_cfg
        self.store.save_config(new_cfg)
        self.log("INFO", "system", "Ayarlar kaydedildi.")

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
            now_enabled = bool(new_cfg.enabled_platforms.get(name, True))
            rt.status.enabled = now_enabled
            rt.status.watch_mode = rt.provider.get_watch_mode_label()
            if not now_enabled and rt.status.running and loop and not loop.is_closed():
                loop.create_task(self.stop_platform(name))
            rt.wake_event.set()

        # İzleme modu değiştiyse çalışan platformun yeni modda yeniden bağlanmasını tetikle
        if old_cfg.twitch_watch_mode != new_cfg.twitch_watch_mode and "twitch" in self._runtimes:
            rt = self._runtimes["twitch"]
            if rt.status.running and rt.status.watch_session is not None:
                rt.skipped_channels.clear()
                rt.consecutive_tick_failures = 99
                rt.wake_event.set()
        kick_mode_changed = (
            old_cfg.kick_watch_mode != new_cfg.kick_watch_mode
            or (
                new_cfg.kick_watch_mode == KickWatchMode.BROWSER_LITE
                and (
                    old_cfg.kick_browser_media_mode != new_cfg.kick_browser_media_mode
                    or old_cfg.kick_browser_enforce_mute != new_cfg.kick_browser_enforce_mute
                    or old_cfg.kick_browser_hide_player != new_cfg.kick_browser_hide_player
                    or old_cfg.kick_browser_mini_player != new_cfg.kick_browser_mini_player
                    or old_cfg.kick_browser_persistent_profile != new_cfg.kick_browser_persistent_profile
                )
            )
        )
        if kick_mode_changed and "kick" in self._runtimes:
            rt = self._runtimes["kick"]
            if rt.status.running and rt.status.watch_session is not None:
                rt.skipped_channels.clear()
                rt.consecutive_tick_failures = 99
                rt.wake_event.set()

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
        for plat_name, changed in watchlist_checks:
            if changed and plat_name in self._runtimes:
                rt = self._runtimes[plat_name]
                rt.last_refresh_mono = 0.0
                if rt.status.running:
                    rt.wake_event.set()
                elif loop and not loop.is_closed():
                    async def _safe_refresh(pn: str = plat_name) -> None:
                        with contextlib.suppress(Exception):
                            await self.refresh_campaigns(pn, quiet=True)
                    loop.create_task(_safe_refresh())

        if (not old_cfg.remind_sub_rewards) and new_cfg.remind_sub_rewards:
            for rt in self._runtimes.values():
                rt.last_refresh_mono = 0.0
                if rt.status.running:
                    rt.wake_event.set()
        self._schedule_state_broadcast()
        return new_cfg

    async def login_with_token(self, platform: str, payload: dict[str, Any]) -> PlatformAccount:
        rt = self._require_runtime(platform)
        rt.status.state = PlatformState.AUTHENTICATING
        rt.status.last_error = None
        rt.status.status_message = "Giriş doğrulanıyor..."
        self._schedule_state_broadcast()
        try:
            account = await rt.provider.login_with_credentials(payload)
            rt.status.account = account
            rt.status.state = PlatformState.IDLE
            rt.status.status_message = f"Bağlı ({account.username})"
            self._schedule_state_broadcast()
            with contextlib.suppress(Exception):
                await self.refresh_campaigns(platform, quiet=True)
            return account
        except Exception as exc:
            rt.status.state = PlatformState.AUTH_REQUIRED
            rt.status.last_error = str(exc)
            rt.status.status_message = "Giriş başarısız"
            self._schedule_state_broadcast()
            raise

    async def launch_browser_login(self, platform: str) -> PlatformAccount:
        rt = self._require_runtime(platform)
        if not self.browser_support_available:
            raise ProviderError(
                "PyQt6-WebEngine yüklü değil. Lütfen `pip install PyQt6 PyQt6-WebEngine` çalıştırın "
                "veya manuel token girişini kullanın."
            )
        if rt.login_task_active:
            raise ProviderError(f"{rt.provider.display_name} giriş penceresi zaten açık.")

        cmd = build_helper_cmd("login", ["--platform", platform])
        rt.login_task_active = True
        rt.status.status_message = "Tarayıcı giriş penceresi açık..."
        self._schedule_state_broadcast()
        self.log("INFO", platform, "Tarayıcı giriş penceresi açıldı. Lütfen hesabınızla giriş yapın.")
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **subprocess_kwargs(),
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
            raise ProviderError("Giriş penceresi zaman aşımına uğradı (10 dk).")
        finally:
            rt.login_task_active = False
            self._schedule_state_broadcast()

    async def logout_platform(self, platform: str) -> None:
        await self.stop_platform(platform)
        rt = self._require_runtime(platform)
        await rt.provider.logout()
        rt.status.account = PlatformAccount(platform=platform)
        rt.status.state = PlatformState.IDLE
        rt.status.last_error = None
        rt.status.status_message = "Hesap bağlı değil"
        rt.status.manual_campaign_id = None
        rt.status.manual_channel_login = None
        if not rt.provider.supports_public_campaigns:
            rt.campaigns.clear()
            self._update_campaign_counters(rt)
        else:
            with contextlib.suppress(Exception):
                await self.refresh_campaigns(platform, quiet=True)
        self._schedule_state_broadcast()

    async def validate_platform(self, platform: str) -> PlatformAccount:
        rt = self._require_runtime(platform)
        acc = await rt.provider.validate_session()
        rt.status.account = acc
        rt.status.last_error = acc.error
        if acc.authenticated:
            rt.status.status_message = f"Bağlı ({acc.username})"
        else:
            rt.status.status_message = acc.error or "Oturum geçersiz"
        self._schedule_state_broadcast()
        return acc

    async def refresh_campaigns(self, platform: str, *, quiet: bool = False) -> list[DropCampaign]:
        rt = self._require_runtime(platform)
        prev_state = rt.status.state
        if not rt.status.watch_session:
            rt.status.state = PlatformState.FETCHING
            rt.status.status_message = "Kampanyalar taranıyor..."
            self._schedule_state_broadcast()
        try:
            campaigns = await rt.provider.fetch_campaigns()
            rt.campaigns = campaigns
            rt.sub_rewards = list(getattr(rt.provider, "last_sub_rewards", []) or [])
            rt.last_refresh_mono = time.monotonic()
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
            if not rt.status.watch_session:
                rt.status.state = prev_state if prev_state != PlatformState.FETCHING else PlatformState.IDLE
                if not rt.status.running:
                    if rt.status.account.authenticated:
                        rt.status.status_message = f"Bağlı ({rt.status.account.username})"
                    elif rt.status.state != PlatformState.AUTH_REQUIRED:
                        rt.status.status_message = "Hesap bağlı değil"
            self._schedule_state_broadcast()
            return campaigns
        except (AuthRequiredError, ChallengeRequiredError) as exc:
            rt.status.state = PlatformState.AUTH_REQUIRED
            rt.status.last_error = str(exc)
            rt.status.status_message = "Giriş / doğrulama gerekiyor"
            self.log("WARNING", platform, str(exc))
            self._schedule_state_broadcast()
            raise
        except Exception as exc:
            rt.status.last_error = str(exc)
            if not rt.status.watch_session:
                rt.status.state = PlatformState.ERROR if rt.status.running else PlatformState.IDLE
                rt.status.status_message = "Kampanya tarama hatası"
            self.log("ERROR", platform, f"Kampanyalar alınamadı: {exc}")
            self._schedule_state_broadcast()
            raise

    async def _process_auto_claims(self, rt: _PlatformRuntime) -> None:
        now_m = time.monotonic()
        for camp in rt.campaigns:
            for reward in camp.rewards:
                if not reward.is_ready_to_claim or reward.is_claimed:
                    continue
                if rt.claim_cooldowns.get(reward.id, 0) > now_m:
                    continue
                ok, msg = await self._claim_single(rt, camp, reward)
                if not ok:
                    rt.claim_cooldowns[reward.id] = now_m + 300  # 5 dk sonra tekrar dene
                    self.log("WARNING", rt.provider.name, f"Otomatik ödül alımı başarısız ({reward.name}): {msg}")

    async def _claim_single(
        self, rt: _PlatformRuntime, camp: DropCampaign, reward: DropReward
    ) -> tuple[bool, str]:
        ok, msg = await rt.provider.claim_reward(camp, reward)
        if ok:
            reward.is_claimed = True
            reward.current_minutes = max(reward.current_minutes, reward.required_minutes)
            rt.status.claimed_session_count += 1
            rec = ClaimedRecord(
                platform=rt.provider.name,
                campaign_name=camp.name,
                game_name=camp.game_name,
                reward_name=reward.name,
            )
            self.claimed_history.append(rec)
            self.store.append_claimed(rec)
            self._update_campaign_counters(rt)
            self.log("INFO", rt.provider.name, f"ÖDÜL ALINDI: {reward.name} ({camp.game_name})")
            try:
                color = int(rt.provider.accent_color.lstrip("#"), 16)
            except ValueError:
                color = 0x38BDF8
            await self._send_notification(
                title=f"Drop Kazanıldı — {rt.provider.display_name}",
                message=f"**{camp.game_name}**\n{reward.name}",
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
        if not rt.status.account.authenticated:
            if rt.provider.has_saved_credentials():
                acc = await self.validate_platform(platform)
                if not acc.authenticated:
                    raise AuthRequiredError(acc.error or f"{rt.provider.display_name} için giriş yapmalısınız.")
            else:
                raise AuthRequiredError(f"{rt.provider.display_name} madenciliğini başlatmak için önce giriş yapın.")

        if not self.config.simultaneous_mining:
            for other_name, other_rt in self._runtimes.items():
                if other_name != platform and other_rt.status.running:
                    await self.stop_platform(other_name)

        rt.stop_event.clear()
        rt.wake_event.clear()
        rt.status.running = True
        rt.status.last_error = None
        rt.status.status_message = "Başlatılıyor..."
        rt.consecutive_tick_failures = 0
        rt.task = asyncio.create_task(self._worker_loop(rt), name=f"miner-{platform}")
        self.log("INFO", platform, f"Madencilik başlatıldı ({rt.provider.get_watch_mode_label()}).")
        self._schedule_state_broadcast()

    async def stop_platform(self, platform: str) -> None:
        rt = self._require_runtime(platform)
        rt.stop_event.set()
        rt.wake_event.set()
        task = rt.task
        rt.task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await rt.provider.stop_watch()
        rt.status.running = False
        rt.status.watch_session = None
        rt.status.queue_active = False
        for q in self.queue:
            if q.platform == platform and q.status == "live":
                q.status = "queued"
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
        rt.status.manual_campaign_id = campaign_id or None
        rt.status.manual_channel_login = channel_login.strip() if channel_login else None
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
        rt.status.manual_campaign_id = None
        rt.status.manual_channel_login = None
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
        rt.wake_event.clear()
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

    async def _pick_and_start_watch(self, rt: _PlatformRuntime) -> bool:
        prov = rt.provider
        now_m = time.monotonic()
        rt.skipped_channels = {k: exp for k, exp in rt.skipped_channels.items() if exp > now_m}

        # 0) Özel izleme kuyruğu aktifse öncelik ver
        if self.queue_running and rt.status.queue_active and not rt.status.manual_channel_login and not rt.status.manual_campaign_id:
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
                q_item.last_checked_at = iso_now()
                ch = await prov.resolve_channel(q_item.channel)
                if ch is None or not ch.is_live:
                    q_item.status = "retry"
                    q_item.retry_after_ts = time.time() + 180
                    q_item.error = "Çevrimdışı — 3 dk sonra tekrar denenecek"
                    self.log("INFO", prov.name, f"Kuyruk çevrimdışı, sonrakine geçiliyor: {q_item.label}")
                    continue
                camp = next((c for c in rt.campaigns if c.id == q_item.campaign_id), None) if q_item.campaign_id else None
                if await prov.start_watch(ch, camp):
                    actual_ch = getattr(prov, "_current_channel", None) or ch
                    q_item.status = "live"
                    q_item.error = None
                    if not q_item.avatar_url and actual_ch.avatar_url:
                        q_item.avatar_url = actual_ch.avatar_url
                    self._save_queue_now()
                    active_reward = camp.next_earnable_reward() if camp else None
                    rt.status.watch_session = WatchSession(
                        platform=prov.name,
                        channel=actual_ch,
                        campaign_id=camp.id if camp else None,
                        campaign_name=camp.name if camp else None,
                        game_name=(camp.game_name if camp else None) or actual_ch.game_name,
                        active_reward_id=active_reward.id if active_reward else None,
                        active_reward_name=active_reward.name if active_reward else None,
                        queue_item_id=q_item.id,
                        mode_label=prov.get_watch_mode_label(),
                        manual_override=True,
                    )
                    rt.status.state = PlatformState.WATCHING
                    rt.status.status_message = f"Kuyruk: {actual_ch.display_name}"
                    self._reset_progress_stall_tracker(rt, active_reward)
                    self.log("INFO", prov.name, f"Kuyruk izleme başladı: {q_item.label}")
                    with contextlib.suppress(Exception):
                        await self._notify_new_sub_rewards(focus_game=rt.status.watch_session.game_name)
                    self._schedule_state_broadcast()
                    return True
                q_item.status = "retry"
                q_item.retry_after_ts = time.time() + 180
                q_item.error = "Yayın başlatılamadı"

        # 1) Manuel kanal seçimi varsa öncelik ver
        if rt.status.manual_channel_login:
            ch = await prov.resolve_channel(rt.status.manual_channel_login)
            if ch is not None and ch.is_live:
                camp = next((c for c in rt.campaigns if c.id == rt.status.manual_campaign_id), None)
                if await prov.start_watch(ch, camp):
                    actual_ch = getattr(prov, "_current_channel", None) or ch
                    active_reward = camp.next_earnable_reward() if camp else None
                    rt.status.watch_session = WatchSession(
                        platform=prov.name,
                        channel=actual_ch,
                        campaign_id=camp.id if camp else None,
                        campaign_name=camp.name if camp else None,
                        game_name=camp.game_name if camp else ch.game_name,
                        active_reward_id=active_reward.id if active_reward else None,
                        active_reward_name=active_reward.name if active_reward else None,
                        mode_label=prov.get_watch_mode_label(),
                        manual_override=True,
                    )
                    rt.status.state = PlatformState.WATCHING
                    rt.status.status_message = f"İzleniyor: {ch.display_name}"
                    self._reset_progress_stall_tracker(rt, active_reward)
                    self.log("INFO", prov.name, f"Manuel izleme başladı: {ch.display_name} ({ch.game_name or '-'})")
                    self._schedule_state_broadcast()
                    return True
            self.log("WARNING", prov.name, f"Manuel kanal ({rt.status.manual_channel_login}) şu an çevrimdışı.")
            rt.status.state = PlatformState.WAITING
            rt.status.status_message = f"{rt.status.manual_channel_login} yayını bekleniyor..."
            self._schedule_state_broadcast()
            return False

        # 2) Kampanya listesini sırala (manuel kampanya varsa en başa al)
        candidates = select_candidate_campaigns(rt.campaigns, self.config)
        if rt.status.manual_campaign_id:
            pinned = next((c for c in rt.campaigns if c.id == rt.status.manual_campaign_id and not c.is_finished), None)
            if pinned is not None:
                candidates = [pinned] + [c for c in candidates if c.id != pinned.id]
            else:
                rt.status.manual_campaign_id = None

        if not candidates:
            rt.status.state = PlatformState.WAITING
            rt.status.status_message = "Uygun aktif kampanya yok — bekleniyor"
            self._schedule_state_broadcast()
            return False

        for camp in candidates:
            if rt.stop_event.is_set():
                return False
            try:
                channels = await prov.find_live_channels(camp)
                self._record_tracked_channels(rt, channels)
            except (AuthRequiredError, ChallengeRequiredError):
                raise
            except Exception as exc:
                self.log("WARNING", prov.name, f"{camp.game_name} için canlı kanal aranamadı: {exc}")
                continue

            filtered = [c for c in channels if c.login not in rt.skipped_channels]
            if not filtered and channels:
                filtered = channels  # Hepsi atlandıysa tekrar dene

            for ch in filtered[:6]:
                if rt.stop_event.is_set():
                    return False
                try:
                    ok = await prov.start_watch(ch, camp)
                except (AuthRequiredError, ChallengeRequiredError):
                    raise
                except Exception as exc:
                    self.log("WARNING", prov.name, f"{ch.display_name} başlatılamadı: {exc}")
                    rt.skipped_channels[ch.login] = time.monotonic() + 300
                    continue
                if ok:
                    actual_ch = getattr(prov, "_current_channel", None) or ch
                    active_reward = camp.next_earnable_reward()
                    rt.status.watch_session = WatchSession(
                        platform=prov.name,
                        channel=actual_ch,
                        campaign_id=camp.id,
                        campaign_name=camp.name,
                        game_name=camp.game_name,
                        active_reward_id=active_reward.id if active_reward else None,
                        active_reward_name=active_reward.name if active_reward else None,
                        mode_label=prov.get_watch_mode_label(),
                        manual_override=(rt.status.manual_campaign_id == camp.id),
                    )
                    rt.status.state = PlatformState.WATCHING
                    rt.status.status_message = f"İzleniyor: {ch.display_name} ({camp.game_name})"
                    self._reset_progress_stall_tracker(rt, active_reward)
                    self.log(
                        "INFO",
                        prov.name,
                        f"İzleme başladı: {ch.display_name} — {camp.game_name} / "
                        f"{active_reward.name if active_reward else camp.name} [{prov.get_watch_mode_label()}]",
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
        try:
            while not rt.stop_event.is_set():
                now_m = time.monotonic()
                refresh_sec = self.config.refresh_interval_minutes * 60
                if not rt.campaigns or (now_m - rt.last_refresh_mono) >= refresh_sec:
                    try:
                        await self.refresh_campaigns(prov.name)
                    except (AuthRequiredError, ChallengeRequiredError) as exc:
                        await self._send_notification(
                            title=f"Oturum Uyarısı — {prov.display_name}",
                            message=str(exc),
                            color=0xF59E0B,
                        )
                        rt.status.running = False
                        await prov.stop_watch()
                        rt.status.watch_session = None
                        self._schedule_state_broadcast()
                        return
                    except Exception:
                        if rt.status.watch_session is None:
                            await self._sleep_interruptible(rt, 60)
                            continue

                if rt.status.watch_session is None:
                    try:
                        started = await self._pick_and_start_watch(rt)
                    except (AuthRequiredError, ChallengeRequiredError) as exc:
                        rt.status.state = PlatformState.AUTH_REQUIRED
                        rt.status.last_error = str(exc)
                        rt.status.status_message = "Giriş / doğrulama gerekiyor"
                        rt.status.running = False
                        self.log("WARNING", prov.name, str(exc))
                        self._schedule_state_broadcast()
                        return
                    if not started:
                        wait_sec = 90.0
                        now_utc = datetime.now(timezone.utc)
                        for c in rt.campaigns:
                            if c.status == CampaignStatus.UPCOMING and c.starts_at:
                                sdt = _parse_iso(c.starts_at)
                                if sdt and sdt > now_utc:
                                    delta = (sdt - now_utc).total_seconds() + 5.0
                                    if delta < wait_sec:
                                        wait_sec = max(5.0, delta)
                                        rt.last_refresh_mono = 0.0
                        await self._sleep_interruptible(rt, wait_sec)
                        continue
                    rt.consecutive_tick_failures = 0
                    rt.last_progress_mono = time.monotonic()

                interval = prov.get_watch_interval_seconds()
                try:
                    if rt.consecutive_tick_failures >= 99:
                        ok, err = False, "Hedef veya izleme modu değiştirildi."
                    else:
                        ok, err = await prov.tick_watch()
                except (AuthRequiredError, ChallengeRequiredError) as exc:
                    rt.status.state = PlatformState.AUTH_REQUIRED
                    rt.status.last_error = str(exc)
                    rt.status.status_message = "Giriş / doğrulama gerekiyor"
                    rt.status.running = False
                    await prov.stop_watch()
                    rt.status.watch_session = None
                    self._schedule_state_broadcast()
                    return
                except Exception as exc:
                    ok, err = False, str(exc)

                session = rt.status.watch_session
                if session is not None:
                    if ok:
                        rt.consecutive_tick_failures = 0
                        session.heartbeats_sent += 1
                        session.last_heartbeat_at = iso_now()
                        session.blocked_media_requests = prov.blocked_media_requests
                        self.bandwidth.record_watch_seconds(prov.name, interval)
                        if session.queue_item_id:
                            q_item = next((q for q in self.queue if q.id == session.queue_item_id), None)
                            if q_item is not None and q_item.status == "live":
                                q_item.elapsed_seconds += interval
                                if (time.monotonic() - self._last_queue_save_mono) >= 45:
                                    self._save_queue_now()
                                if q_item.target_minutes > 0 and q_item.elapsed_seconds >= q_item.target_minutes * 60:
                                    q_item.status = "finished"
                                    q_item.error = None
                                    self._save_queue_now()
                                    self.log("INFO", prov.name, f"Kuyruk hedefi tamamlandı: {q_item.label} ({q_item.target_minutes} dk).")
                                    await self._send_notification(
                                        title=f"Kuyruk Tamamlandı — {prov.display_name}",
                                        message=f"**{q_item.label}** ({q_item.target_minutes} dk hedefine ulaşıldı).",
                                        color=0x22C55E,
                                    )
                                    await prov.stop_watch()
                                    rt.status.watch_session = None
                                    rt.consecutive_tick_failures = 0
                                    self._schedule_state_broadcast()
                                    continue
                    else:
                        rt.consecutive_tick_failures += 1
                        session.heartbeats_failed += 1
                        if rt.consecutive_tick_failures >= 3:
                            if session.queue_item_id and rt.consecutive_tick_failures < 99:
                                q_item = next((q for q in self.queue if q.id == session.queue_item_id), None)
                                if q_item is not None and q_item.status == "live":
                                    q_item.status = "retry"
                                    q_item.retry_after_ts = time.time() + 180
                                    q_item.error = err or "Yayın kesildi"
                                    self._save_queue_now()
                            if err and rt.consecutive_tick_failures < 99:
                                self.log("WARNING", prov.name, f"Kanal değiştiriliyor ({session.channel.display_name}): {err}")
                                rt.skipped_channels[session.channel.login] = time.monotonic() + 300
                            await prov.stop_watch()
                            rt.status.watch_session = None
                            rt.consecutive_tick_failures = 0
                            self._schedule_state_broadcast()
                            await self._sleep_interruptible(rt, 3)
                            continue

                # İlerleme kontrolü
                now_m = time.monotonic()
                session = rt.status.watch_session
                if session is not None and (now_m - rt.last_progress_mono) >= self.config.progress_poll_seconds:
                    rt.last_progress_mono = now_m
                    try:
                        p_ok, updates = await prov.refresh_progress(rt.campaigns, session.channel)
                    except (AuthRequiredError, ChallengeRequiredError) as exc:
                        rt.status.state = PlatformState.AUTH_REQUIRED
                        rt.status.last_error = str(exc)
                        rt.status.running = False
                        await prov.stop_watch()
                        rt.status.watch_session = None
                        self._schedule_state_broadcast()
                        return
                    except Exception:
                        p_ok, updates = False, {}

                    if p_ok and updates:
                        for camp in rt.campaigns:
                            for r in camp.rewards:
                                if r.id in updates and not r.is_claimed:
                                    r.current_minutes = (
                                        min(updates[r.id], r.required_minutes)
                                        if r.required_minutes > 0
                                        else updates[r.id]
                                    )
                        self._update_campaign_counters(rt)
                        if self.config.auto_claim:
                            await self._process_auto_claims(rt)

                    if self.config.auto_claim_channel_points:
                        with contextlib.suppress(Exception):
                            cp_n = await prov.check_and_claim_channel_points(session.channel)
                            if cp_n > 0:
                                rt.status.channel_points_claimed += cp_n

                    # Aktif ödül değişti mi / kampanya bitti mi / durakladı mı kontrol et
                    active_camp = next((c for c in rt.campaigns if c.id == session.campaign_id), None)
                    if active_camp is not None:
                        next_r = active_camp.next_earnable_reward()
                        if next_r is None:
                            self.log("INFO", prov.name, f"Kampanya tamamlandı: {active_camp.name}. Sonrakine geçiliyor.")
                            await prov.stop_watch()
                            rt.status.watch_session = None
                            rt.last_refresh_mono = 0.0
                            self._schedule_state_broadcast()
                            continue
                        session.active_reward_id = next_r.id
                        session.active_reward_name = next_r.name

                        if prov.tier == "full":
                            if rt.last_progress_key != next_r.id or next_r.current_minutes > rt.last_progress_value:
                                rt.last_progress_key = next_r.id
                                rt.last_progress_value = next_r.current_minutes
                                rt.last_progress_changed_mono = now_m
                            elif (now_m - rt.last_progress_changed_mono) >= (self.config.stall_rotate_minutes * 60):
                                hint = ""
                                if prov.name == "kick" and self.config.kick_watch_mode == KickWatchMode.WS_HLS:
                                    hint = " (İlerleme hiç artmıyorsa Ayarlar > Kick İzleme Modu'ndan 'Tarayıcı Lite' seçin.)"
                                self.log(
                                    "WARNING",
                                    prov.name,
                                    f"{session.channel.display_name} kanalında {self.config.stall_rotate_minutes} dk boyunca "
                                    f"ilerleme artmadı, başka kanala geçiliyor.{hint}",
                                )
                                rt.skipped_channels[session.channel.login] = now_m + 600
                                await prov.stop_watch()
                                rt.status.watch_session = None
                                self._schedule_state_broadcast()
                                continue

                # Daha yüksek öncelikli bir kampanya canlıya geçtiyse geçiş yap (TDM / kickautodrops davranışı)
                session = rt.status.watch_session
                if (
                    self.config.preempt_higher_priority
                    and session is not None
                    and not session.manual_override
                    and not session.queue_item_id
                    and (now_m - rt.last_preempt_check_mono) >= max(180, self.config.progress_poll_seconds * 3)
                ):
                    rt.last_preempt_check_mono = now_m
                    ordered = select_candidate_campaigns(rt.campaigns, self.config)
                    cur_idx = next((i for i, c in enumerate(ordered) if c.id == session.campaign_id), len(ordered))
                    for higher in ordered[:cur_idx]:
                        try:
                            chs = await prov.find_live_channels(higher)
                            self._record_tracked_channels(rt, chs)
                        except Exception:
                            chs = []
                        if chs:
                            first = rt.candidate_first_seen.setdefault(higher.id, now_m)
                            if (now_m - first) >= self.config.online_delay_seconds:
                                self.log(
                                    "INFO",
                                    prov.name,
                                    f"Daha yüksek öncelikli kampanya canlı ({higher.game_name} — {higher.name}); geçiş yapılıyor.",
                                )
                                rt.candidate_first_seen.pop(higher.id, None)
                                await prov.stop_watch()
                                rt.status.watch_session = None
                                break
                        else:
                            rt.candidate_first_seen.pop(higher.id, None)

                self._schedule_state_broadcast()
                await self._sleep_interruptible(rt, interval)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            rt.status.state = PlatformState.ERROR
            rt.status.last_error = str(exc)
            rt.status.status_message = "Beklenmeyen hata"
            rt.status.running = False
            self.log("ERROR", prov.name, f"İşçi döngüsü durdu: {exc}")
            with contextlib.suppress(Exception):
                await prov.stop_watch()
            rt.status.watch_session = None
            self._schedule_state_broadcast()
