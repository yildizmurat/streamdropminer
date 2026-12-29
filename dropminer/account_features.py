"""Hesap başına tercihler, sıra düzeni, uyku saati, kanal puanları, ödül kodları ve günlük işler.

`MinerEngine` bu sınıfı miras alır; drop madenciliğinin çekirdeği `engine.py` içindedir.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import httpx

from .checkup import IP_CHECK_URL
from .models import (
    AccountSettings,
    AppConfig,
    CampaignStatus,
    ClaimedRecord,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    PlatformState,
    PointsBalance,
    RewardCode,
    WatchSession,
    game_key,
    iso_now,
    parse_iso,
    utc_now,
)
from .providers.base import BLOCKING_ERRORS, AuthRequiredError, ChallengeRequiredError, ProviderError, ProviderEvent, proxy_problem
from .providers.steam import USER_AGENT as STEAM_USER_AGENT
from .steam_library import CategoryMatcher, SteamGame, read_installed_games, steam_root
from .steam_profile import ProfileReader

if TYPE_CHECKING:
    from .engine import _PlatformRuntime

_POINTS_POOL_SECONDS = 300.0
_STREAK_SECONDS = 600.0  # izleme serisi için bir kanalda kalınan süre
_SIDE_RETRY_SECONDS = 120.0
_SWEEP_RETRY_SECONDS = 1800.0
_DAILY_REWARD_POLL_SECONDS = 600.0
_DAILY_REWARD_RETRY_SECONDS = 3600.0
_DAILY_REWARD_BLOCKED_SECONDS = 21_600.0
_STEAM_CHECK_RETRY_SECONDS = 300.0
_STEAM_FIRST_READ_DELAYS = (5.0, 600.0, 3600.0)  # açılışta ağ hazır olmayabilir ya da Steam istekleri sınırlamış olabilir


class AccountFeatures:
    def _init_features(self) -> None:
        self.points: dict[str, dict[str, PointsBalance]] = {}
        for key, rows in self.store.load_json("points.json", {}).items():
            with contextlib.suppress(Exception):
                self.points[key] = {login: PointsBalance.model_validate(row) for login, row in rows.items()}
        self.codes: list[RewardCode] = []
        for row in self.store.load_json("reward_codes.json", []):
            with contextlib.suppress(Exception):
                self.codes.append(RewardCode.model_validate(row))
        self.schedule: dict[str, str] = self.store.load_json("schedule.json", {})  # iş -> son yapıldığı gün
        self.claimed_ids: dict[str, list[str]] = self.store.load_json("claimed_ids.json", {})
        self.steam_library: dict[str, Any] = self.store.load_json("steam_library.json", {})
        self._steam_check_after = 0.0
        self.pins: dict[str, dict[str, str | None]] = self.store.load_json("pins.json", {})  # elle seçilen hedefler
        self.campaign_memory: dict[str, dict[str, Any]] = self.store.load_json("campaign_memory.json", {})  # bkz. `_remember_campaigns`
        self.owners: dict[str, str] = self.store.load_json("owners.json", {})  # hesap anahtarı -> platformdaki kullanıcı
        self.watched: dict[str, Any] = self.store.load_json("watched.json", {})  # bkz. `_watch_log`
        self._sleeping = False
        self._points_dirty = self._watched_dirty = False
        self._today().drops_claimed = len(self._claimed_today())  # sayaç, tekrarları ayıklanmış geçmişle uyuşsun

    # --- Hesap tercihleri ve sıra ---

    def account_settings(self, key: str) -> AccountSettings:
        return self.config.account_settings.get(key) or AccountSettings()

    def account_config(self, key: str) -> AppConfig:
        """Genel ayarların üzerine hesabın oyun listesini ve atladığı oyunları uygular."""
        settings, cfg = self.account_settings(key), self.config
        games = cfg.game_lists.get(settings.game_list) if settings.game_list else None
        if games is None and not settings.skipped_games and not settings.connection:
            return cfg
        return cfg.model_copy(
            update={
                "priority_games": cfg.priority_games if games is None else games,
                "excluded_games": [*cfg.excluded_games, *settings.skipped_games],
                "proxy_url": self._account_proxy(key, settings),
            }
        )

    # --- Hesabın internet bağlantısı ---

    def _account_proxy(self, key: str, settings: AccountSettings) -> str:
        """Hesabın çıkış adresi. VPN kapalıyken de yerel VPN adresi döner; hesap asıl IP ile bağlanmasın."""
        if settings.connection == "vpn":
            return self.vpn.proxy_for(key)
        return {"": self.config.proxy_url, "proxy": settings.proxy_url}.get(settings.connection, "")

    async def set_account_connection(self, key: str, connection: str, proxy_url: str = "", wireguard: str = "") -> AccountSettings:
        """Hesabın proxy ya da VPN seçimini kaydeder ve açık bağlantılarını yenisine taşır."""
        rt = self._require_runtime(key)
        key = rt.provider.name
        settings = AccountSettings.model_validate(
            {**self.account_settings(key).model_dump(), "connection": connection, **({"proxy_url": proxy_url} if connection == "proxy" else {})}
        )
        if connection == "proxy" and not settings.proxy_url:
            raise ProviderError("Bu hesap için proxy adresini yazın.")
        if connection == "vpn":
            if self.vpn.binary is None:
                raise ProviderError("VPN için bu cihazda wireproxy programı gerekir. Kurulum dosyasında INSTALL_VPN=\"evet\" yapıp yeniden çalıştırın.")
            if wireguard.strip():
                self.vpn.save_config(key, wireguard)
            elif not self.vpn.has_config(key):
                raise ProviderError("VPN hizmetinizin verdiği WireGuard ayarını (.conf) yapıştırın.")
        if problem := proxy_problem("socks5://" if connection == "vpn" else settings.proxy_url if connection == "proxy" else ""):
            raise ProviderError(problem)
        before = self.account_config(key).proxy_url
        self._store_account_settings(key, settings)
        await self.vpn.sync(restart=key if wireguard.strip() else "")
        if self.account_config(key).proxy_url != before:
            await self._move_connections(rt)
        self.log("INFO", key, {
            "": "Hesap genel bağlantı ayarını kullanıyor.", "direct": "Hesap proxy kullanmadan bağlanıyor.",
            "proxy": "Hesap kendi proxy adresini kullanıyor.", "vpn": "Hesap için VPN seçildi.",
        }[connection])
        return settings

    async def _move_connections(self, rt: _PlatformRuntime) -> None:
        """Eski adresle açılmış canlı bağlantıları kapatır; işçi döngüsü yenilerini yeni adresle açar."""
        if rt.provider.realtime_status() is not None:
            await rt.provider.stop_realtime()
        await self._stop_side_watch(rt)
        if rt.status.watch_session is not None:
            rt.request_rewatch()

    async def check_account_ip(self, key: str) -> dict[str, str]:
        """Hesabın sitelere hangi IP adresiyle göründüğünü ölçer."""
        rt = self._require_runtime(key)
        await self.vpn.wait_ready(rt.provider.name)
        try:
            reply = await rt.provider.get_client().get(IP_CHECK_URL, timeout=15.0)
            reply.raise_for_status()
        except httpx.HTTPError as exc:
            if isinstance(exc, httpx.ProxyError) and re.search(r"\b40[17]\b|username", str(exc)):
                raise ProviderError("Proxy kullanıcı adını ya da parolayı kabul etmedi.") from exc
            reason = self.vpn.snapshot().get(rt.provider.name, {}).get("error") or str(exc) or type(exc).__name__
            if isinstance(exc, httpx.TimeoutException):
                reason = "zamanında yanıt gelmedi."
            raise ProviderError(f"Bu bağlantıyla internete çıkılamadı: {reason}") from exc
        found = dict(re.findall(r"^(ip|loc)=(.+)$", reply.text, re.M))
        if "ip" not in found:
            raise ProviderError("IP adresi okunamadı. Biraz sonra yeniden deneyin.")
        return {"ip": found["ip"].strip(), "country": found.get("loc", "").strip()}

    def _store_account_settings(self, key: str, settings: AccountSettings) -> None:
        self.config = self.config.model_copy(
            update={"account_settings": {**self.config.account_settings, key: settings}}
        )
        self.store.save_config(self.config)
        rt = self._runtimes[key]
        rt.points_pool_due = 0.0
        rt.pool_dirty = True
        self._apply_new_selection(rt)
        rt.wake_event.set()
        self._schedule_state_broadcast()

    def update_account_settings(self, key: str, patch: dict[str, Any]) -> AccountSettings:
        key = self._require_runtime(key).provider.name
        patch = {name: value for name, value in patch.items() if name not in ("connection", "proxy_url")}  # bkz. `set_account_connection`
        settings = AccountSettings.model_validate({**self.account_settings(key).model_dump(), **patch})
        if settings.game_list and settings.game_list not in self.config.game_lists:
            raise ProviderError(f"'{settings.game_list}' adlı oyun listesi yok.")
        self._store_account_settings(key, settings)
        return settings

    def move_up_next(self, key: str, campaign_id: str, direction: int) -> None:
        rt = self._require_runtime(key)
        ids = [c.id for c in self._watch_order(rt)]
        if campaign_id not in ids:
            raise ProviderError("Kampanya bu hesabın sırasında yok.")
        at = ids.index(campaign_id)
        to = max(0, min(len(ids) - 1, at + direction))
        ids.insert(to, ids.pop(at))
        self._save_order(rt, ids, max(at, to) + 1)

    def mine_next(self, key: str, campaign_id: str) -> None:
        """Kampanyayı, şu an izlenenin hemen arkasına alır; izlenen yoksa ilk sıraya koyar."""
        rt = self._require_runtime(key)
        session = rt.status.watch_session
        camp = next((c for c in rt.campaigns if c.id == campaign_id), None)
        if camp is None:
            raise ProviderError("Kampanya bulunamadı.")
        ids = [c.id for c in self._watch_order(rt) if c.id != campaign_id]
        at = 1 if session is not None and ids and ids[0] == session.campaign_id else 0
        if session is not None and at == 0 and session.campaign_id in ids:
            ids.remove(session.campaign_id)
            ids.insert(0, session.campaign_id)
            at = 1
        ids.insert(at, campaign_id)
        self._save_order(rt, ids, at + 1)
        if not any(c.id == campaign_id for c in self._candidates(rt)):
            raise ProviderError(self._why_not_minable(rt, camp))

    def reset_up_next(self, key: str) -> None:
        self._save_order(self._require_runtime(key), [], 0)

    def _save_order(self, rt: _PlatformRuntime, ids: list[str], count: int) -> None:
        """Yalnızca elle dizilen baş kısım saklanır; gerisi seçilen kurala göre kendiliğinden sıralanır."""
        key = rt.provider.name
        settings = self.account_settings(key)
        fixed = [i for i, cid in enumerate(ids) if cid in settings.campaign_order]
        count = max([count, *(i + 1 for i in fixed)]) if ids else 0
        self._store_account_settings(key, settings.model_copy(update={"campaign_order": ids[:count]}))

    def _why_not_minable(self, rt: _PlatformRuntime, camp: DropCampaign) -> str:
        if self.account_settings(rt.provider.name).mode == "points":
            return "Bu hesap yalnızca puan topluyor. Önce hesabın çalışma biçimini değiştirin."
        if camp.is_finished:
            return "Bu kampanyanın ödülleri zaten alınmış."
        if not camp.is_account_linked and self.config.skip_unlinked_campaigns:
            return "Kampanya için önce oyun hesabınızı bağlamanız gerekiyor."
        if self.config.only_listed_games and not camp.from_watchlist and not self._is_listed(rt, camp.game_name):
            return f"{camp.game_name} oyun listenizde yok ve yalnızca listedeki oyunlar izleniyor. Önce oyunu listeye ekleyin."
        if camp.next_watchable_reward(utc_now()) is not None and self._next_reward(camp) is None:
            return "Kampanya bitmeden bu ödül yetişmiyor."
        return "Kampanya sıraya alındı ama şu an izlenemiyor (başlamamış ya da oyunu gizli olabilir)."

    def _next_reward(self, camp: DropCampaign, slack: int = 0) -> DropReward | None:
        return camp.next_watchable_reward(utc_now(), finish_slack=slack if self.config.skip_unfinishable else None)

    # --- İlerlemeyi bildirmeyen platformlar: süreyi program sayar ---

    def _watch_log(self, rt: _PlatformRuntime) -> dict[str, int]:
        """Hesabın bugün kampanya başına izlediği saniye."""
        day = self._local_now().strftime("%Y-%m-%d")
        if self.watched.get("day") != day:
            self.watched = {"day": day, "accounts": {}}
        return self.watched["accounts"].setdefault(rt.provider.name, {})

    def _rounds(self, rt: _PlatformRuntime, camp: DropCampaign) -> int:
        """Kampanya bugün kaç kez, ödülünün istediği süre kadar izlendi?"""
        if camp.reports_progress:
            return 0  # ne zaman biteceğini platform söylüyor; dönüşümlü izlenmez
        needed = max((r.required_minutes for r in camp.rewards), default=0) or 60
        return self._watch_log(rt).get(camp.id, 0) // 60 // needed

    def _remember_campaigns(self, rt: _PlatformRuntime) -> None:
        """Yalnızca yayıncısı canlıyken görülebilen kampanyaları saklar; değişiklik yoksa diske yazmaz."""
        key, rows = rt.provider.name, rt.provider.remembered
        if rows == self.campaign_memory.get(key, {}):
            return
        self.campaign_memory = {**{k: v for k, v in self.campaign_memory.items() if k != key}, **({key: rows} if rows else {})}
        self.store.save_json("campaign_memory.json", self.campaign_memory)

    def _show_watched(self, rt: _PlatformRuntime) -> None:
        if rt.provider.tier != "full":
            log = self._watch_log(rt)
            for camp in rt.campaigns:
                camp.watched_minutes = log.get(camp.id, 0) // 60

    def _count_watched(self, rt: _PlatformRuntime, session: WatchSession, seconds: int) -> None:
        if rt.provider.tier == "full" or not session.campaign_id:
            return
        log = self._watch_log(rt)
        log[session.campaign_id] = log.get(session.campaign_id, 0) + seconds
        self._watched_dirty = True
        self._show_watched(rt)

    async def _take_turns(self, rt: _PlatformRuntime, session: WatchSession, camp: DropCampaign) -> float | None:
        """Platform ödülün verildiğini söylemez; süresi dolan yayından sonra bugün daha az izlenene geçilir."""
        rounds = self._rounds(rt, camp)
        if session.manual_override or rounds <= rt.session_rounds:
            return None
        if not any(self._rounds(rt, other) < rounds for other in self._candidates(rt)):
            return None
        self.log("INFO", rt.provider.name, f"{camp.name}: gereken süre izlendi, sıradaki yayına geçiliyor.")
        await self._end_session(rt)
        return 0.0

    # --- Zaman: uyku saati ve günlük işler ---

    def _local_now(self) -> datetime:
        name = self.config.timezone
        return datetime.now(ZoneInfo(name)) if name else datetime.now().astimezone()

    def _claimed_today(self) -> list[ClaimedRecord]:
        now = self._local_now()
        # Yerel saatle: gece yarısından sonra alınan ödül, UTC'de hâlâ dünün tarihini taşır
        return [
            rec
            for rec in self.claimed_history
            if (at := parse_iso(rec.claimed_at)) is not None and at.astimezone(now.tzinfo).date() == now.date()
        ]

    def sleep_until(self, now: datetime | None = None) -> datetime | None:
        """Uyku saatindeysek bitiş anını döndürür."""
        cfg = self.config
        if not cfg.sleep_enabled or cfg.sleep_start == cfg.sleep_end:
            return None
        now = now or self._local_now()

        def at(clock: str, days: int) -> datetime:
            hour, minute = map(int, clock.split(":"))
            return (now + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)

        overnight = int(cfg.sleep_end < cfg.sleep_start)
        for day in (0, -1):
            start, end = at(cfg.sleep_start, day), at(cfg.sleep_end, day + overnight)
            if start <= now < end:
                return end
        return None

    async def _apply_sleep_window(self) -> None:
        until = self.sleep_until()
        if until is not None:
            until_iso = until.astimezone(timezone.utc).isoformat()
            for key, rt in self._runtimes.items():
                pausing = not self._sleeping and (rt.status.running or rt.resume_pending)
                if pausing:
                    await self.stop_platform(key)
                if pausing or (rt.status.paused_until and rt.status.paused_until != until_iso):
                    rt.status.paused_until = until_iso
                    rt.status.status_message = f"Uyku saati, {until:%H:%M} olunca devam edecek"
            if not self._sleeping:
                self._sleeping = True
                self.log("INFO", "system", f"Uyku saati başladı. Hesaplar {until:%H:%M} olunca devam edecek.")
                self._schedule_state_broadcast()
        elif self._sleeping:
            self._sleeping = False
            self.log("INFO", "system", "Uyku saati bitti, duraklatılan hesaplar başlatılıyor.")
            for key, rt in self._runtimes.items():
                if not rt.status.paused_until:
                    continue
                rt.status.paused_until = None
                try:
                    await self.start_platform(key)
                except Exception as exc:
                    self.log("WARNING", key, f"Uyku sonrası başlatılamadı: {exc}")

    def _mark_done(self, job: str, day: str) -> None:
        self.schedule[job] = day
        self.store.save_json("schedule.json", self.schedule)

    async def _run_scheduled_jobs(self) -> None:
        await self._apply_sleep_window()
        cfg, now = self.config, self._local_now()
        today = now.strftime("%Y-%m-%d")
        for key, rt in self._runtimes.items() if cfg.watching_enabled else ():
            if not rt.status.enabled or not rt.status.account.authenticated or rt.status.paused_until or rt.status.attention:
                continue
            if cfg.daily_claim_sweep and cfg.auto_claim and self.schedule.get(f"{key}:sweep") != today:
                await self._sweep_claims(rt, today)
            if rt.codes_due and not rt.status.running:
                await self._collect_codes(rt)
            if cfg.kick_daily_reward and "daily_reward" in rt.provider.capabilities:
                await self._check_daily_reward(rt)
        if cfg.daily_summary and now.strftime("%H:%M") >= cfg.daily_summary_time and self.schedule.get("summary") != today:
            self._mark_done("summary", today)
            await self._send_daily_summary()
        await self.check_steam_games()

    async def _sweep_claims(self, rt: _PlatformRuntime, today: str) -> None:
        """Alınmadan kalmış ödülleri günde bir kez toplar; madencilik kapalı hesaplara da bakar."""
        key, now_m = rt.provider.name, time.monotonic()
        if now_m < rt.sweep_due:
            return
        rt.sweep_due = now_m + _SWEEP_RETRY_SECONDS
        rt.claim_cooldowns.clear()
        try:
            await self.refresh_campaigns(key, quiet=True)  # hazır ödülleri de alır
        except Exception as exc:
            self.log("WARNING", key, f"Günlük ödül taraması yapılamadı, 30 dk sonra denenecek: {exc}")
            return
        self._mark_done(f"{key}:sweep", today)
        self.log("INFO", key, "Günlük ödül taraması tamamlandı.")

    async def _send_daily_summary(self) -> None:
        stats = self._today()
        hours, minutes = divmod(stats.watch_seconds // 60, 60)
        lines = [f"**{stats.drops_claimed}** ödül · {hours} sa {minutes} dk izleme · {stats.points_earned} kanal puanı"]
        lines += [f"• {rec.game_name}: {rec.reward_name}" for rec in self._claimed_today()]
        await self._send_notification(event="summary", title="Günlük özet", message="\n".join(lines[:16]), color=0x38BDF8)

    async def _check_daily_reward(self, rt: _PlatformRuntime) -> None:
        now_m = time.monotonic()
        if now_m < rt.daily_reward_due:
            return
        rt.daily_reward_due = now_m + _DAILY_REWARD_POLL_SECONDS
        key = rt.provider.name
        try:
            reward = await rt.provider.fetch_daily_reward()
            if reward is None:
                rt.daily_reward_due = now_m + _DAILY_REWARD_RETRY_SECONDS
                return
            if reward["status"] == "claimable":
                prize = await rt.provider.claim_daily_reward(reward["id"])
                reward["status"] = "claimed"
                self.log("INFO", key, f"Günlük ödül alındı{f': {prize}' if prize else ''}.")
                await self._send_notification(
                    event="drop", title=f"Günlük ödül — {rt.provider.display_name}", message=prize or "Günlük ödül alındı."
                )
            rt.status.daily_reward = reward
            self._schedule_state_broadcast()
        except (AuthRequiredError, ChallengeRequiredError) as exc:
            # Kick isteği reddetti: zorlamadan uzun süre beklenir, drop madenciliği etkilenmez
            rt.daily_reward_due = now_m + _DAILY_REWARD_BLOCKED_SECONDS
            self.log("WARNING", key, f"Günlük ödüle bakılamadı, 6 saat denenmeyecek: {exc}")
        except Exception as exc:
            rt.daily_reward_due = now_m + _DAILY_REWARD_RETRY_SECONDS
            self.log("WARNING", key, f"Günlük ödüle bakılamadı, 1 saat sonra denenecek: {exc}")

    # --- Kanal puanları ---

    def _earns_points(self, rt: _PlatformRuntime) -> bool:
        return "channel_points" in rt.provider.capabilities and self.account_settings(rt.provider.name).mode != "drops"

    def _is_listed(self, rt: _PlatformRuntime, game_name: str) -> bool:
        return game_key(game_name) in {game_key(g) for g in self.account_config(rt.provider.name).priority_games}

    def _allowed_for_points(self, rt: _PlatformRuntime, channel: LiveChannel) -> bool:
        """"Yalnızca oyunlarım" açıkken puan için de listede olmayan oyun izlenmez; yalnızca puan toplayan hesap hariç."""
        settings = self.account_settings(rt.provider.name)
        return (
            not self.config.only_listed_games
            or settings.mode == "points"
            or channel.login.lower() in {c.lower() for c in settings.points_channels}
            or self._is_listed(rt, channel.game_name)
        )

    def _needs_streak(self, rt: _PlatformRuntime, channel: LiveChannel) -> bool:
        return bool(
            self.config.twitch_watch_streaks
            and "watch_streak" in rt.provider.capabilities
            and channel.stream_id
            and channel.stream_id not in rt.streaks_done
        )

    async def _points_candidates(self, rt: _PlatformRuntime) -> list[LiveChannel]:
        """Puan için izlenebilecek canlı kanallar: önce hesabın kendi listesi, sonra takip edilenler."""
        prov, now_m = rt.provider, time.monotonic()
        if now_m >= rt.points_pool_due:
            rt.points_pool_due = now_m + _POINTS_POOL_SECONDS
            pool: dict[str, LiveChannel] = {}
            try:
                for login in self.account_settings(prov.name).points_channels:
                    channel = await prov.resolve_channel(login)
                    if channel is not None and channel.is_live:
                        pool.setdefault(channel.login.lower(), channel)
                for channel in await prov.followed_live():
                    pool.setdefault(channel.login.lower(), channel)
            except BLOCKING_ERRORS:
                raise
            except Exception as exc:
                self.log("DEBUG", prov.name, f"Puan kanalları alınamadı: {exc}")
            rt.points_pool = [c for c in pool.values() if self._allowed_for_points(rt, c)]
        usable = [c for c in rt.points_pool if rt.skipped_channels.get(c.login, 0.0) <= now_m]
        return sorted(usable, key=lambda c: not self._needs_streak(rt, c))

    async def _start_points_watch(self, rt: _PlatformRuntime) -> bool:
        """İzlenecek drop yoksa (ya da hesap yalnızca puan topluyorsa) puan için bir kanal açar."""
        if not self._earns_points(rt) or rt.status.manual_channel_login:
            return False
        prov = rt.provider
        channels = await self._points_candidates(rt)
        target, rt.points_target = rt.points_target, None
        if target and all(c.login.lower() != target for c in channels):
            raided = await prov.resolve_channel(target)
            if raided is not None and raided.is_live and self._allowed_for_points(rt, raided):
                channels = [raided, *channels]
        channels = sorted(channels, key=lambda c: c.login.lower() != target)
        for channel in channels[:6]:
            try:
                ok = await prov.start_watch(channel, None)
            except BLOCKING_ERRORS:
                raise
            except Exception as exc:
                ok = False
                self.log("DEBUG", prov.name, f"{channel.display_name} puan için açılamadı: {exc}")
            if not ok:
                rt.skipped_channels[channel.login] = time.monotonic() + 300
                continue
            self._begin_session(
                rt, channel, None, manual=False, status_message=f"Puan toplanıyor: {channel.display_name}", purpose="points"
            )
            self.log("INFO", prov.name, f"Kanal puanı için izleniyor: {channel.display_name}")
            self._schedule_state_broadcast()
            return True
        if self.account_settings(prov.name).mode == "points":
            rt.status.state = PlatformState.WAITING
            rt.status.status_message = "Puan toplanacak canlı kanal yok — bekleniyor"
            self._schedule_state_broadcast()
        return False

    async def _review_points_session(self, rt: _PlatformRuntime, session: WatchSession) -> float | None:
        """Serisi tamamlanan kanaldan sıradakine geçer."""
        now_m = time.monotonic()
        channel = session.channel
        if self._needs_streak(rt, channel):
            if now_m - rt.session_started_mono < _STREAK_SECONDS:
                return None
            rt.streaks_done.add(str(channel.stream_id))
        side = rt.status.side_channel
        ranked = [c for c in await self._points_candidates(rt) if side is None or c.login != side.login]
        if not ranked or ranked[0].login.lower() == channel.login.lower():
            return None
        rt.points_target = ranked[0].login.lower()
        await self._end_session(rt)
        return 0.0

    async def _stop_side_watch(self, rt: _PlatformRuntime) -> None:
        if rt.status.side_channel is not None:
            rt.status.side_channel = rt.status.side_campaign_id = None
            await rt.provider.stop_side_watch()

    async def _sync_side_watch(self, rt: _PlatformRuntime) -> None:
        """İkinci kanal: istenmişse başka oyunun ödülü için, yoksa Twitch'in iki kanala birden verdiği puan ve seri için."""
        if await self._sync_second_game(rt):
            return
        prov, session, side = rt.provider, rt.status.watch_session, rt.status.side_channel
        if "second_channel" not in prov.capabilities:
            return
        wanted = self.config.twitch_second_channel and session is not None and self._earns_points(rt)
        now_m = time.monotonic()
        if side is not None:
            if not wanted or side.login.lower() == session.channel.login.lower():
                await self._stop_side_watch(rt)
            elif not (await prov.tick_side_watch())[0]:
                rt.skipped_channels[side.login] = now_m + 300
                await self._stop_side_watch(rt)
            elif self._needs_streak(rt, side) and now_m - rt.side_started_mono >= _STREAK_SECONDS:
                rt.streaks_done.add(str(side.stream_id))
        if not wanted or (rt.status.side_channel is not None and self._needs_streak(rt, side)) or now_m < rt.side_due:
            return
        rt.side_due = now_m + _SIDE_RETRY_SECONDS
        campaigns = [c for c in self._candidates(rt) if not c.any_game]
        for channel in await self._points_candidates(rt):
            if channel.login.lower() == session.channel.login.lower() or any(c.can_watch_on(channel) for c in campaigns):
                continue  # drop veren kanal ikinci sırada açılırsa Twitch hangi drop'u sayacağını şaşırır
            if rt.status.side_channel is not None and not self._needs_streak(rt, channel):
                return  # açık olan ikinci kanal yeterince iyi
            if await prov.start_side_watch(channel):
                rt.status.side_channel = channel
                rt.side_started_mono = now_m
                self.log("INFO", prov.name, f"İkinci kanal puan için açıldı: {channel.display_name}")
                self._schedule_state_broadcast()
                return
            rt.skipped_channels[channel.login] = now_m + 300

    def _find_channel(self, rt: _PlatformRuntime, channel_id: str) -> LiveChannel | None:
        session = rt.status.watch_session
        known = [session.channel if session else None, rt.status.side_channel, *rt.points_pool, *rt.tracked_channels.values()]
        return next((c for c in known if c is not None and c.id == channel_id), None)

    def _points_row(self, rt: _PlatformRuntime, channel: LiveChannel) -> PointsBalance:
        rows = self.points.setdefault(rt.provider.name, {})
        row = rows.setdefault(channel.login.lower(), PointsBalance(login=channel.login))
        row.display_name = channel.display_name or channel.login
        row.url = channel.url or row.url
        row.avatar_url = channel.avatar_url or row.avatar_url
        return row

    def _set_balance(self, row: PointsBalance, balance: int | None) -> None:
        if balance is not None:
            row.balance = balance
            row.updated_at = iso_now()
            self._points_dirty = True

    def _add_points(self, rt: _PlatformRuntime, points: int) -> None:
        rt.status.channel_points_earned += points
        self._today().points_earned += points

    def _on_points_event(self, rt: _PlatformRuntime, event: ProviderEvent) -> None:
        data = event.data
        channel = self._find_channel(rt, data["channel_id"])
        if event.kind == "points_earned":
            self._add_points(rt, data["points"])
            if channel is not None:
                row = self._points_row(rt, channel)
                row.earned += data["points"]
                self._set_balance(row, data.get("balance"))
                if data.get("reason") == "WATCH_STREAK":
                    rt.streaks_done.add(str(channel.stream_id))
                    self.log("INFO", rt.provider.name, f"İzleme serisi puanı alındı: {channel.display_name} (+{data['points']})")
        elif event.kind == "points_balance" and channel is not None:
            row = self._points_row(rt, channel)
            if not rt.provider.supports_realtime and row.balance is not None and row.balance < data["balance"]:
                gained = data["balance"] - row.balance  # canlı puan bildirimi yok; artış iki okumanın farkıdır
                row.earned += gained
                self._add_points(rt, gained)
            self._set_balance(row, data["balance"])
        self._schedule_state_broadcast()

    async def _follow_raids(self, rt: _PlatformRuntime) -> None:
        while rt.raids:
            raid_id, target = rt.raids.popitem()
            if raid_id in rt.raids_joined or not self.config.twitch_follow_raids or not self._earns_points(rt):
                continue
            rt.raids_joined.add(raid_id)
            if await rt.provider.join_raid(raid_id):
                self.log("INFO", rt.provider.name, f"Baskına katılındı: {target}")
                session = rt.status.watch_session
                if session is not None and session.purpose == "points":
                    rt.points_target = target.lower()

    def get_points(self) -> dict[str, Any]:
        accounts = []
        for key, rt in self._runtimes.items():
            if "channel_points" not in rt.provider.capabilities or not rt.status.account.authenticated:
                continue
            rows = sorted(self.points.get(key, {}).values(), key=lambda r: (-(r.balance or 0), r.login))
            accounts.append({"platform": key, "channels": [r.model_dump(mode="json") for r in rows]})
        return {"accounts": accounts, "today": self._today().points_earned}

    async def refresh_points(self) -> None:
        """Bilinen, izlenecek ve takip edilen canlı kanalların bakiyelerini platformdan okur."""
        for key, rt in self._runtimes.items():
            if "channel_points" not in rt.provider.capabilities or not rt.status.account.authenticated:
                continue
            pool = await self._points_candidates(rt)
            channels = {c.login.lower(): c for c in pool}
            for login in [*self.points.get(key, {}), *self.account_settings(key).points_channels]:
                known = self.points.get(key, {}).get(login.lower())
                channels.setdefault(
                    login.lower(),
                    LiveChannel(platform=key, id="", login=login, display_name=known.display_name if known else login, is_live=False),
                )
            for login, balance in (await rt.provider.fetch_points_balances(list(channels)[:60])).items():
                self._set_balance(self._points_row(rt, channels[login]), balance)
        self._save_features()

    # --- Ödül kodları ---

    async def _collect_codes(self, rt: _PlatformRuntime) -> None:
        rt.codes_due = False
        if not self.config.twitch_collect_codes or "reward_codes" not in rt.provider.capabilities:
            return
        key = rt.provider.name
        try:
            found = await rt.provider.fetch_reward_codes()
        except Exception as exc:  # yan özellik; sorun olsa da drop madenciliği sürer
            self.log("DEBUG", key, f"Ödül kodları okunamadı: {exc}")
            return
        first_read = f"{key}:codes" not in self.schedule
        self._mark_done(f"{key}:codes", self._local_now().strftime("%Y-%m-%d"))
        fresh = self._save_codes(found)
        if not fresh:
            return
        self.log("INFO", key, f"{len(fresh)} yeni ödül kodu kaydedildi (Envanter > Kodlar).")
        if not first_read:  # ilk okumada eski kodlar için bildirim yağdırılmaz
            for code in fresh[:5]:
                await self._send_notification(
                    event="code", title=f"Ödül kodu — {rt.provider.display_name}", message=code.title, url=code.url
                )
        self._schedule_state_broadcast()

    def _save_codes(self, found: list[RewardCode]) -> list[RewardCode]:
        """Daha önce görülmemiş kodları saklar ve döndürür."""
        known = {c.id for c in self.codes}
        fresh = [c for c in found if c.id not in known]
        if fresh:
            self.codes = (self.codes + fresh)[-300:]
            self.store.save_json("reward_codes.json", [c.model_dump(mode="json") for c in self.codes])
        return fresh

    def get_codes(self) -> list[dict[str, Any]]:
        return [c.model_dump(mode="json") for c in sorted(self.codes, key=lambda c: c.created_at, reverse=True)]

    # --- Kayıt ---

    def _note_owner(self, rt: _PlatformRuntime, account: PlatformAccount) -> None:
        """Aynı yuvaya başka biri girdiyse öncekinin puanları ve alınan ödülleri yeni hesaba karışmasın."""
        key, user_id = rt.provider.name, account.user_id
        if not user_id or self.owners.get(key) == user_id:
            return
        if key in self.owners:
            self._forget_data(key)
            rt.claim_cooldowns.clear()
            rt.link_notified.clear()
            rt.streaks_done.clear()
            rt.points_pool = []
            rt.points_pool_due = 0.0
            rt.codes_due = True
            rt.status.daily_reward = None
            rt.status.channel_points_claimed = rt.status.channel_points_earned = rt.status.claimed_session_count = 0
        self.owners[key] = user_id
        self.store.save_json("owners.json", self.owners)

    def _forget_data(self, key: str) -> None:
        self.points.pop(key, None)
        self.claimed_ids.pop(key, None)
        self.watched.get("accounts", {}).pop(key, None)
        self.codes = [c for c in self.codes if c.platform != key]
        self.schedule = {job: day for job, day in self.schedule.items() if not job.startswith(f"{key}:")}
        self._points_dirty = self._watched_dirty = True
        self._save_features()
        self.store.save_json("claimed_ids.json", self.claimed_ids)
        self.store.save_json("schedule.json", self.schedule)
        self.store.save_json("reward_codes.json", [c.model_dump(mode="json") for c in self.codes])

    def _forget_account(self, rt: _PlatformRuntime) -> None:
        """Kaldırılan ek hesabın bütün kayıtlarını siler."""
        key = rt.provider.name
        self._forget_data(key)
        self._set_pin(rt, None)
        rt.provider.remembered = {}
        self._remember_campaigns(rt)
        if self.owners.pop(key, None):
            self.store.save_json("owners.json", self.owners)
        self.config = self.config.model_copy(
            update={"account_settings": {k: v for k, v in self.config.account_settings.items() if k != key}}
        )

    def _save_features(self) -> None:
        if self._points_dirty:
            self._points_dirty = False
            self.store.save_json(
                "points.json", {k: {n: r.model_dump(mode="json") for n, r in rows.items()} for k, rows in self.points.items()}
            )
        if self._watched_dirty:
            self._watched_dirty = False
            self.store.save_json("watched.json", self.watched)

    # --- Steam kitaplığı ---

    def _steam_accounts(self) -> list[_PlatformRuntime]:
        return [rt for rt in self._family("steam") if rt.status.account.authenticated]

    async def _steam_page(self, url: str, params: dict[str, Any]) -> httpx.Response:
        """Herkese açık sayfayı okur. İstek sınırı burada izlenir; Steam yayını izleyen hesabı bekletmesin."""
        prov = self._runtimes["steam"].provider
        reply = await prov.get_client().get(url, params=params, headers={"User-Agent": STEAM_USER_AGENT, "Accept-Language": "en"})
        self.bandwidth.record_http("steam", method="GET", bytes_sent=len(url) + 400, bytes_received=reply.num_bytes_downloaded)
        return reply

    async def _read_steam_profile(self) -> tuple[list[SteamGame], dict[str, Any]]:
        """Ayarlardaki profilin oyunları. Tam liste için Web API anahtarı ya da bağlı bir Steam hesabı kullanılır."""
        path, api_key = self.config.steam_profile, self.config.steam_api_key
        if not path:
            raise ProviderError("Önce Steam profil adresinizi yazın.")
        reader = ProfileReader(self._steam_page)
        apps: dict[str, int] = dict(self.steam_library.get("apps") or {})
        try:
            profile, top = await reader.identity(path)
            games: list[SteamGame] = []
            if api_key:
                games = await self._runtimes["steam"].provider.fetch_owned_games(profile.steam_id, api_key)
            elif accounts := self._steam_accounts():
                with contextlib.suppress(ProviderError):
                    games = await accounts[0].provider.fetch_owned_games(profile.steam_id)
            complete = bool(games)
            if not complete:
                found = {game.appid: game for game in await reader.public_games(path)}
                games = list({**found, **{game.appid: game for game in top}}.values())
        except httpx.HTTPError as exc:
            raise ProviderError(f"Steam'e ulaşılamadı: {type(exc).__name__}. Biraz sonra yeniden deneyin.") from exc
        return games, {"profile": path, "profile_name": profile.name, "total": max(profile.total, len(games)), "complete": complete, "apps": apps}

    def _unchecked_steam_games(self) -> list[str]:
        """Ödül veren, profilde henüz bulunmayan ve başarım sayfasına bakılmamış oyunlar."""
        library = self.steam_library
        if library.get("source") != "profile" or library.get("complete") or library.get("profile") != self.config.steam_profile:
            return []
        live = dict.fromkeys(
            c.game_name for rt in self._runtimes.values() for c in rt.campaigns if c.status == CampaignStatus.ACTIVE and not c.is_finished
        )
        matcher = CategoryMatcher(live)
        known = {matcher.category_for(str(game["name"])) for game in library["games"]} | set(library.get("checked") or [])
        return [name for name in live if name and name not in known]

    async def check_steam_games(self, count: int = 2) -> None:
        """Sıradaki birkaç oyunun profilde oynanıp oynanmadığına bakar; zamanlanmış işlerle yarım dakikada bir çağrılır."""
        names = self._unchecked_steam_games()[:count]
        if not names or time.monotonic() < self._steam_check_after:
            return
        library = self.steam_library
        reader = ProfileReader(self._steam_page)
        try:
            for name in names:
                game = await reader.played(library["profile"], name, library.setdefault("apps", {}))
                if game is not None:
                    library["games"].append(game.model_dump())
                library.setdefault("checked", []).append(name)
        except (ProviderError, httpx.HTTPError, ValueError, KeyError):
            self._steam_check_after = time.monotonic() + _STEAM_CHECK_RETRY_SECONDS
        if library is self.steam_library:  # bu arada kitaplık yeniden okunduysa eskisi kaydedilmez
            self.store.save_json("steam_library.json", library)

    async def read_steam_profile_once(self) -> None:
        """Kurulumda yazılan profili ilk açılışta kendiliğinden okur."""
        for delay in _STEAM_FIRST_READ_DELAYS:
            await asyncio.sleep(delay)
            if not self.config.steam_profile or self.steam_library.get("profile") == self.config.steam_profile:
                return
            try:
                await self.refresh_steam_library("profile")
            except Exception as exc:
                self.log("WARNING", "steam", f"Steam profili okunamadı: {exc}")

    async def refresh_steam_library(self, source: str) -> dict[str, Any]:
        """Oyunları profilden (`profile`), bağlı Steam hesaplarından (`account`) ya da bu bilgisayardan (`local`) okur."""
        details: dict[str, Any] = {}
        if source == "profile":
            games, details = await self._read_steam_profile()
        elif source == "local":
            games = await asyncio.to_thread(read_installed_games)
            if not games:
                raise ProviderError("Programın çalıştığı bilgisayarda kurulu Steam oyunu bulunamadı.")
        else:
            accounts = self._steam_accounts()
            if not accounts:
                raise ProviderError("Önce Ayarlar > Hesaplar bölümünden Steam hesabınıza giriş yapın.")
            owned: dict[int, SteamGame] = {}
            for rt in accounts:
                for game in await rt.provider.fetch_owned_games():
                    known = owned.setdefault(game.appid, game)
                    known.playtime_minutes = max(known.playtime_minutes, game.playtime_minutes)
            games = list(owned.values())
        self.steam_library = {"source": source, "updated_at": iso_now(), **details, "games": [g.model_dump() for g in games]}
        self.store.save_json("steam_library.json", self.steam_library)
        self.log("INFO", "steam", f"Steam kitaplığı okundu: {len(games)} oyun.")
        return self.get_steam_library()

    def get_steam_library(self) -> dict[str, Any]:
        """Kitaplık, her oyunun listeye eklenecek adı ve şu anki kampanyalarıyla; ödülü olanlar önde."""
        campaigns = {c.id: c for rt in self._runtimes.values() for c in list(rt.campaigns)}.values()
        live: dict[str, list[DropCampaign]] = {}
        for camp in campaigns:
            if camp.status == CampaignStatus.ACTIVE and not camp.is_finished:
                live.setdefault(game_key(camp.game_name), []).append(camp)
        matcher = CategoryMatcher(c.game_name for c in campaigns)
        rows = []
        for raw in self.steam_library.get("games") or []:
            name = matcher.category_for(str(raw["name"]))
            found = live.get(game_key(name), [])
            unlinked = [c for c in found if not c.is_account_linked]
            rows.append(
                {
                    **raw,
                    "add_as": name,
                    "campaigns": len(found),
                    "needs_link": bool(found) and len(unlinked) == len(found),
                    "link_url": next((c.account_link_url for c in unlinked if c.account_link_url), None),
                }
            )
        rows.sort(key=lambda r: (not r["campaigns"], r["needs_link"], -r["playtime_minutes"], r["name"].lower()))
        return {
            "source": self.steam_library.get("source"),
            "updated_at": self.steam_library.get("updated_at"),
            "profile_name": self.steam_library.get("profile_name", ""),
            "total": self.steam_library.get("total", 0),
            "complete": self.steam_library.get("complete", True),
            "unchecked": len(self._unchecked_steam_games()),
            "games": rows,
            "accounts": [rt.status.account.username or rt.provider.display_name for rt in self._steam_accounts()],
            "local_available": steam_root() is not None,
        }
