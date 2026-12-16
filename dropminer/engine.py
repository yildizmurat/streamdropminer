from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .bandwidth import BandwidthTracker
from .desktop import build_helper_cmd, has_webengine, subprocess_kwargs
from .env_config import RuntimeEnv
from .models import (
    AppConfig,
    CampaignStatus,
    ClaimedRecord,
    DropCampaign,
    DropReward,
    KickWatchMode,
    LogEntry,
    PlatformAccount,
    PlatformState,
    PlatformStatus,
    PriorityMode,
    WatchSession,
    iso_now,
)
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


def _norm(text: str) -> str:
    return text.strip().lower()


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

        if config.priority_mode == PriorityMode.LOWEST_AVAILABILITY:
            if ends_dt is not None:
                avail_min = max(0.0, (ends_dt - ref_now).total_seconds() / 60.0)
                ratio = avail_min / rem_min
            else:
                ratio = float("inf")
            return (0 if in_prio else 1, prio_rank, ratio, ends_ts, camp.name.lower())

        # PRIORITY_ONLY veya ENDING_SOONEST
        return (0 if in_prio else 1, prio_rank, ends_ts, camp.name.lower())

    eligible.sort(key=_sort_key)
    return eligible


@dataclass
class _PlatformRuntime:
    provider: PlatformProvider
    status: PlatformStatus
    campaigns: list[DropCampaign] = field(default_factory=list)
    task: asyncio.Task[None] | None = None
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    wake_event: asyncio.Event = field(default_factory=asyncio.Event)
    claim_cooldowns: dict[str, float] = field(default_factory=dict)
    skipped_channels: dict[str, float] = field(default_factory=dict)  # login -> expire monotonic
    last_refresh_mono: float = 0.0
    last_progress_mono: float = 0.0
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
        self._log_seq += 1
        entry = LogEntry(
            id=self._log_seq,
            timestamp=iso_now(),
            level=lvl,  # type: ignore[arg-type]
            platform=platform,
            message=message,
        )
        self._logs.append(entry)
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
        return {
            "platforms": platforms,
            "bandwidth": self.bandwidth.snapshot(cfg.reference_bitrate_mbps),
            "config": cfg.model_dump(mode="json"),
            "discovered_games": sorted(all_games, key=str.lower),
            "claimed_history": [r.model_dump(mode="json") for r in reversed(history_slice)],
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
                0 if item["status"] == "active" and not item["is_finished"] else (1 if item["status"] == "active" else 2),
                item["ends_at"] or "9999",
            )
        )
        return result

    def get_logs(self, limit: int = 200) -> list[dict[str, Any]]:
        items = list(self._logs)[-max(1, min(limit, 400)) :]
        return [e.model_dump() for e in items]

    async def startup(self) -> None:
        if self._started:
            return
        self._started = True
        self._loop = asyncio.get_running_loop()
        self.log("INFO", "system", "StreamDropMiner başlatılıyor...")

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

    async def _persist_stats_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            with contextlib.suppress(Exception):
                self.store.save_stats(self.bandwidth.export_raw())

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
                and old_cfg.kick_browser_media_mode != new_cfg.kick_browser_media_mode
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
            await self.notifier.notify(
                title=f"Drop Kazanıldı — {rt.provider.display_name}",
                message=f"**{camp.game_name}**\n{reward.name}",
                color=color,
                webhook_url=self.config.discord_webhook_url,
                desktop_enabled=self.config.desktop_notifications,
            )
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
                        await self.notifier.notify(
                            title=f"Oturum Uyarısı — {prov.display_name}",
                            message=str(exc),
                            color=0xF59E0B,
                            webhook_url=self.config.discord_webhook_url,
                            desktop_enabled=self.config.desktop_notifications,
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
                        await self._sleep_interruptible(rt, 90)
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
                    else:
                        rt.consecutive_tick_failures += 1
                        session.heartbeats_failed += 1
                        if rt.consecutive_tick_failures >= 3:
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
