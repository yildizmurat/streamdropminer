"""Hata denetimi: programın her parçasına tek seferde bakar ve bulduğunu ne yapılacağıyla birlikte yazar.

Panel (Ayarlar > Sistem), Telegram (/denetim) ve komut satırı (`main.py --check`) aynı denetimi kullanır.
Denetim hiçbir ayarı değiştirmez ve izlemeyi durdurmaz.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx

from .models import CampaignStatus, game_key, iso_now, parse_iso, utc_now
from .providers.base import ChallengeRequiredError, ProviderError
from .remote_access import RemoteAccess

if TYPE_CHECKING:
    from .engine import MinerEngine, _PlatformRuntime

IP_CHECK_URL = "https://www.cloudflare.com/cdn-cgi/trace"  # yalnızca isteğin geldiği IP adresini ve ülkeyi yazar

_ORDER = {"error": 0, "warn": 1, "info": 2, "ok": 3}
_TIMEOUT = 30.0
_MB = 1024 * 1024
_DISK_ERROR, _DISK_WARN = 200 * _MB, 1024 * _MB
_MEMORY_WARN = 0.85
_CLOCK_WARN, _CLOCK_ERROR = 60, 300  # Telegram imzası ve oturumlar yanlış saatte geçersiz sayılır
_STUCK_SECONDS = 300.0
_SHOWN_MESSAGES = 3
_TUNNEL_MINUTES = 3

Text = tuple[str, str]  # (Türkçe, İngilizce)
_STARTING: Text = ("Program yeni açıldı, hesaplar bağlanıyor.", "The app has just started, accounts are connecting.")


class Finding(NamedTuple):
    state: str  # error | warn | info | ok
    title: Text
    detail: Text = ("", "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "title": dict(zip(("tr", "en"), self.title)),
            "detail": dict(zip(("tr", "en"), self.detail)),
        }


def _same(text: str) -> Text:
    return text, text


def _size(value: float) -> str:
    return f"{value / _MB / 1024:.1f} GB" if value >= 1024 * _MB else f"{value / _MB:.0f} MB"


def memory_usage(cgroup: Path | None = None) -> tuple[int, int, int] | None:
    """Servisin (kullanılan bellek, sınır, sınır yüzünden kapatılan süreç sayısı); sınır yoksa `None`."""
    try:
        if cgroup is None:
            path = next(row.split("::", 1)[1] for row in Path("/proc/self/cgroup").read_text().splitlines() if row.startswith("0::"))
            cgroup = Path("/sys/fs/cgroup") / path.strip().lstrip("/")
        limit = (cgroup / "memory.max").read_text().strip()
        if limit == "max":
            return None
        rows = {name: dict(line.split() for line in (cgroup / name).read_text().splitlines()) for name in ("memory.stat", "memory.events")}
        used = int((cgroup / "memory.current").read_text()) - int(rows["memory.stat"].get("inactive_file", 0))  # geri alınabilir önbellek sayılmaz
        return max(used, 0), int(limit), int(rows["memory.events"].get("oom_kill", 0))
    except (OSError, ValueError, StopIteration):
        return None


def summarize(findings: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts = dict.fromkeys(_ORDER, 0)
    for row in findings:
        counts[row["state"]] += 1
    return counts


class Checkup:
    def __init__(self, engine: MinerEngine) -> None:
        self.engine = engine
        self._task: asyncio.Task[dict[str, Any]] | None = None

    async def run(self) -> dict[str, Any]:
        """Denetimi yapar; o sırada süren bir denetim varsa onun sonucunu bekler."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="checkup")
        return await asyncio.shield(self._task)

    async def _run(self) -> dict[str, Any]:
        engine, started = self.engine, time.monotonic()
        accounts = [
            rt for rt in engine._runtimes.values()
            if rt.status.enabled and (rt.status.account.authenticated or rt.status.attention or rt.resume_pending)
        ]
        jobs: list[tuple[Text, Callable[[], Awaitable[list[Finding]]]]] = [
            (("Cihaz", "Device"), self._device),
            (("İnternet", "Internet"), self._internet),
            (("Panel", "Panel"), self._panel),
            (("Telegram", "Telegram"), self._telegram),
            (("Uzaktan erişim", "Remote access"), self._remote),
            (("Steam", "Steam"), self._steam),
            (("Ayarlar", "Settings"), self._settings),
            (("Günlük", "Log"), self._log),
            *((_same(self._name(rt)), lambda rt=rt: self._account(rt)) for rt in accounts),
        ]
        found = await asyncio.gather(*(self._guarded(title, job) for title, job in jobs))
        rows = [finding.to_dict() for part in found for finding in part]
        if self._starting() and not accounts:
            rows.append(Finding("info", ("Hesaplar", "Accounts"), _STARTING).to_dict())
        elif not accounts:
            rows.append(Finding("warn", ("Hesaplar", "Accounts"), ("Bağlı hesap yok. Ayarlar > Hesaplar bölümünden ekleyin.", "No account is connected. Add one under Settings > Accounts.")).to_dict())
        rows.sort(key=lambda row: _ORDER[row["state"]])
        counts = summarize(rows)
        engine.log("WARNING" if counts["error"] else "INFO", "system", f"Hata denetimi bitti: {counts['error']} hata, {counts['warn']} uyarı.")
        return {"checked_at": iso_now(), "seconds": round(time.monotonic() - started, 1), "counts": counts, "findings": rows}

    async def _guarded(self, title: Text, job: Callable[[], Awaitable[list[Finding]]]) -> list[Finding]:
        """Bir bölümün hatası ya da gecikmesi öbürlerini engellemez."""
        try:
            return await asyncio.wait_for(job(), _TIMEOUT)
        except asyncio.TimeoutError:
            return [Finding("warn", title, ("Zamanında yanıt gelmedi.", "No answer in time."))]
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"[:200]
            return [Finding("warn", title, (f"Denetlenemedi: {reason}", f"Could not be checked: {reason}"))]

    def _starting(self) -> bool:
        return time.monotonic() < self.engine.starting_until

    @staticmethod
    def _name(rt: _PlatformRuntime) -> str:
        user = rt.status.account.username
        return f"{rt.provider.display_name} · {user}" if user else rt.provider.display_name

    # --- Cihaz ve ağ ---

    async def _device(self) -> list[Finding]:
        return await asyncio.to_thread(self._device_state)

    def _device_state(self) -> list[Finding]:
        folder, found = self.engine.store.data_dir, []
        title = ("Veri klasörü", "Data folder")
        try:
            with tempfile.NamedTemporaryFile(dir=folder, prefix=".denetim-") as probe:
                probe.write(b"1")
            found.append(Finding("ok", title, ("Yazılabiliyor.", "Writable.")))
        except OSError as exc:
            found.append(Finding("error", title, (
                f"Yazılamıyor, ayarlar ve oturumlar kaydedilmez: {exc.strerror or exc}", f"Not writable, settings and sign-ins are not saved: {exc.strerror or exc}")))
        free = shutil.disk_usage(folder).free
        state = "error" if free < _DISK_ERROR else "warn" if free < _DISK_WARN else "ok"
        found.append(Finding(state, ("Disk", "Disk"), (f"{_size(free)} boş.", f"{_size(free)} free.")))
        if memory := memory_usage():
            used, limit, killed = memory
            shown = f"{_size(used)} / {_size(limit)}"
            if killed:
                detail = (f"{shown}. Sınır {killed} kez doldu ve bir süreç (çoğunlukla giriş penceresi) kapatıldı.",
                          f"{shown}. The limit was hit {killed} times and a process (usually the sign-in window) was closed.")
            elif used > limit * _MEMORY_WARN:
                detail = (f"{shown}. Sınıra yaklaştı; sınır kurulum dosyasındaki MEMORY_LIMIT ile belirlenir.",
                          f"{shown}. Close to the limit, which MEMORY_LIMIT in the installer sets.")
            else:
                detail = _same(f"{shown}.")
            found.append(Finding("warn" if killed or used > limit * _MEMORY_WARN else "ok", ("Bellek", "Memory"), detail))
        if sys.platform.startswith("linux") and self.engine.web_login.binary and not shutil.which("Xvfb") and not os.getenv("DISPLAY"):
            found.append(Finding("warn", ("Giriş penceresi", "Sign-in window"), (
                "Ekransız cihazda xvfb paketi de gerekir.", "On a device without a screen the xvfb package is needed too.")))
        elif not self.engine.web_login.binary:
            found.append(Finding("info", ("Giriş penceresi", "Sign-in window"), (
                "Chromium kurulu değil; Kick gibi hesaplar panelin içinden eklenemez.", "Chromium is not installed, so accounts like Kick cannot be added inside the panel.")))
        return found

    @staticmethod
    async def _trace(proxy: str = "") -> tuple[str, datetime | None]:
        async with httpx.AsyncClient(proxy=proxy or None, timeout=15.0) as client:
            reply = await client.get(IP_CHECK_URL)
            reply.raise_for_status()
        ip = re.search(r"^ip=(.+)$", reply.text, re.M)
        with contextlib.suppress(TypeError, ValueError):
            return (ip[1].strip() if ip else ""), parsedate_to_datetime(reply.headers["date"])
        return (ip[1].strip() if ip else ""), None

    async def _internet(self) -> list[Finding]:
        proxy, title = self.engine.config.proxy_url.strip(), ("İnternet", "Internet")
        try:
            _, date = await self._trace(proxy)
        except (httpx.HTTPError, ImportError, ValueError) as exc:
            reason = str(exc) or type(exc).__name__
            if proxy:
                return [Finding("error", ("Genel proxy", "General proxy"), (f"Proxy ile internete çıkılamıyor: {reason}", f"No internet through the proxy: {reason}"))]
            return [Finding("error", title, (f"Bağlantı yok: {reason}", f"No connection: {reason}"))]
        found = [Finding("ok", title, ("Proxy ile bağlı.", "Connected through the proxy.") if proxy else ("Bağlı.", "Connected."))]
        if date is not None:
            skew = abs((datetime.now(timezone.utc) - date).total_seconds())
            state = "error" if skew > _CLOCK_ERROR else "warn" if skew > _CLOCK_WARN else "ok"
            found.append(Finding(state, ("Saat", "Clock"), ("Doğru.", "Correct.") if state == "ok" else (
                f"Cihazın saati {round(skew / 60)} dakika yanlış; girişler ve Telegram paneli reddedilebilir.",
                f"The device's clock is {round(skew / 60)} minutes off; sign-ins and the Telegram panel may be refused.")))
        return found

    async def _panel(self) -> list[Finding]:
        auth = self.engine.remote.auth
        if self.engine.runtime_env.is_remote_exposed and auth is not None and not auth.enabled:
            return [Finding("error", ("Panel şifresi", "Panel password"), (
                "Panel ağdaki herkese şifresiz açık. Ayarlar > Sistem bölümünden şifre belirleyin.",
                "The panel is open to everyone on the network without a password. Set one under Settings > System."))]
        return []

    async def _telegram(self) -> list[Finding]:
        cfg, bot, title = self.engine.config, self.engine.telegram, ("Telegram botu", "Telegram bot")
        if not cfg.telegram_bot_token:
            return []
        if bot.error:
            return [Finding("error", title, _same(bot.error))]
        if not cfg.telegram_chat_id:
            return [Finding("warn", title, ("Sohbet bağlı değil; bildirim gönderilemez.", "No chat is linked, so alerts cannot be sent."))]
        if not cfg.telegram_commands:
            return [Finding("ok", title, ("Yalnızca bildirim gönderiyor.", "Only sends alerts."))]
        if bot.state != "connected":
            return [Finding("warn", title, ("Henüz bağlanmadı.", "Not connected yet."))]
        found = [Finding("ok", title, (f"@{bot.username} bağlı.", f"@{bot.username} is connected."))]
        if bot.joins_groups:
            found.append(Finding("warn", ("Telegram grupları", "Telegram groups"), (
                "Bot gruplara eklenebiliyor (gruplarda yanıt vermez). BotFather'da /setjoingroups ile kapatın.",
                "The bot can be added to groups (it does not answer there). Turn it off with /setjoingroups in BotFather.")))
        return found

    async def _remote(self) -> list[Finding]:
        remote, title = self.engine.remote, ("Uzaktan erişim", "Remote access")
        if not self.engine.config.remote_access:
            return []
        if remote.binary() is None:
            return [Finding("error", title, ("cloudflared kurulu değil.", "cloudflared is not installed."))]
        if remote.error:
            return [Finding("error", title, _same(remote.error))]
        if remote.state != "connected":
            minutes = int((time.monotonic() - remote.since) / 60)
            if minutes < _TUNNEL_MINUTES:
                return [Finding("info", title, ("Tünel bağlanıyor. Yeni adresin açılması birkaç dakika sürebilir.", "The tunnel is connecting. A new address can take a few minutes to open."))]
            return [Finding("warn", title, (f"Tünel {minutes} dakikadır bağlanamıyor. Yeniden başlatmayı deneyin.", f"The tunnel has not connected for {minutes} minutes. Try restarting it."))]
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                status = (await client.get(f"{remote.url}/api/health")).status_code
        except httpx.HTTPError as exc:
            reason = type(exc).__name__
            return [Finding("warn", title, (
                f"Tünel bağlı ama adresi bu cihazdan açılmadı ({reason}). Yeni açıldıysa birkaç dakika bekleyin, sürerse tüneli yeniden başlatın.",
                f"The tunnel is connected but its address did not open from this device ({reason}). Wait a few minutes if it is new, otherwise restart it."))]
        if status != 200:
            return [Finding("error", title, (f"Tünelin adresi hata verdi (HTTP {status}). Tüneli yeniden başlatın.", f"The tunnel's address returned an error (HTTP {status}). Restart the tunnel."))]
        return [Finding("ok", title, ("Panel internetten açılıyor.", "The panel opens from the internet."))]

    # --- Program ---

    async def _steam(self) -> list[Finding]:
        engine, title = self.engine, ("Steam oyunları", "Steam games")
        cfg, library = engine.config, engine.steam_library
        if not cfg.steam_profile:
            return []
        found = []
        if cfg.steam_api_key:
            try:
                await engine._runtimes["steam"].provider.check_api_key(cfg.steam_api_key)
                found.append(Finding("ok", ("Steam anahtarı", "Steam key"), ("Geçerli.", "Valid.")))
            except (ProviderError, httpx.HTTPError) as exc:
                found.append(Finding("error", ("Steam anahtarı", "Steam key"), _same(str(exc) or type(exc).__name__)))
        if library.get("profile") != cfg.steam_profile:
            return [*found, Finding("warn", title, ("Profil henüz okunmadı. Oyunlar > Steam'den ekle penceresinden okutun.", "The profile has not been read yet. Read it from Games > Add from Steam."))]
        read, total = len(library.get("games") or []), library.get("total") or 0
        if library.get("complete") or read >= total:
            return [*found, Finding("ok", title, (f"{read} oyun okundu.", f"{read} games read."))]
        note = ("Oyunları yeniden okutun.", "Read the games again.") if cfg.steam_api_key else ("Hepsi için ücretsiz Steam Web API anahtarı ekleyin.", "Add a free Steam Web API key to read them all.")
        return [*found, Finding("info", title, (f"{total} oyunun {read} tanesi okundu. {note[0]}", f"{read} of {total} games read. {note[1]}"))]

    async def _settings(self) -> list[Finding]:
        cfg, found = self.engine.config, []
        if not cfg.watching_enabled:
            found.append(Finding("info", ("Yayın izleme", "Stream watching"), ("Kapalı; yalnızca bot ve panel çalışıyor.", "Off; only the bot and the panel are running.")))
        if cfg.only_listed_games and not cfg.priority_games and not cfg.game_lists:
            found.append(Finding("warn", ("Oyun listesi", "Game list"), (
                "Liste boş ve yalnızca listedeki oyunlar izleniyor; hiçbir şey izlenmez.", "The list is empty and only listed games are watched, so nothing is watched.")))
        return found

    async def _log(self) -> list[Finding]:
        """Son bir günün uyarı ve hataları; aynı ileti bir kez yazılır."""
        since, address = utc_now() - timedelta(days=1), self.engine.remote.url
        rows = [e for e in list(self.engine._logs) if e.level in ("ERROR", "WARNING") and (parse_iso(e.timestamp) or since) > since and not e.message.startswith("Hata denetimi")]
        title = ("Günlük", "Log")
        if not rows:
            return [Finding("ok", title, ("Son 24 saatte hata ya da uyarı yok.", "No errors or warnings in the last 24 hours."))]
        errors = sum(e.level == "ERROR" for e in rows)
        latest = list(dict.fromkeys(RemoteAccess.hide_address(e.message, address) for e in reversed(rows)))[:_SHOWN_MESSAGES]
        text = " • ".join(message[:180] for message in latest)
        return [Finding("warn" if errors else "info", title, (
            f"Son 24 saatte {errors} hata, {len(rows) - errors} uyarı. Son iletiler: {text}", f"{errors} errors and {len(rows) - errors} warnings in the last 24 hours. Latest: {text}"))]

    # --- Hesaplar ---

    async def _account(self, rt: _PlatformRuntime) -> list[Finding]:
        title = _same(self._name(rt))
        found = [*await self._session(rt, title), *await self._connection(rt, title), *self._work(rt, title), *self._rewards(rt, title)]
        return found or [Finding("ok", title, ("Sorunsuz.", "No problems."))]

    async def _session(self, rt: _PlatformRuntime, title: Text) -> list[Finding]:
        if attention := rt.status.attention:
            return [Finding("error" if attention.kind in ("auth", "challenge") else "warn", title, _same(attention.message))]
        try:
            account = await rt.provider.validate_session()
        except ChallengeRequiredError as exc:
            return [Finding("error", title, _same(str(exc)))]
        except (ProviderError, httpx.HTTPError) as exc:
            reason = str(exc) or type(exc).__name__
            return [Finding("warn", title, (f"Oturum denetlenemedi: {reason}", f"The sign-in could not be checked: {reason}"))]
        if not account.authenticated:
            reason = account.error or ""
            return [Finding("error", title, (f"Oturum geçersiz, yeniden giriş yapın. {reason}".strip(), f"The sign-in is no longer valid, sign in again. {reason}".strip()))]
        return []

    async def _connection(self, rt: _PlatformRuntime, title: Text) -> list[Finding]:
        """Kendi proxy ya da VPN'i olan hesap gerçekten başka bir IP ile mi çıkıyor?"""
        engine, key = self.engine, rt.provider.name
        kind = engine.account_settings(key).connection
        if kind not in ("proxy", "vpn"):
            return []
        label = "VPN" if kind == "vpn" else "Proxy"
        if kind == "vpn" and engine.vpn.binary is None:
            return [Finding("error", title, ("VPN için wireproxy kurulu değil; hesap internete çıkamaz.", "wireproxy, which the VPN needs, is not installed; the account has no connection."))]
        try:
            ip = (await engine.check_account_ip(key))["ip"]
        except ProviderError as exc:
            return [Finding("error", title, (f"{label}: {exc}", f"{label}: {exc}"))]
        with contextlib.suppress(httpx.HTTPError):
            if (await self._trace())[0] == ip:
                return [Finding("warn", title, (f"{label} çalışıyor ama IP adresi bu cihazınkiyle aynı.", f"The {label} works, but its IP address is the same as this device's."))]
        return [Finding("ok", title, (f"{label} ile bağlı, IP: {ip}", f"Connected through the {label}, IP: {ip}"))]

    def _work(self, rt: _PlatformRuntime, title: Text) -> list[Finding]:
        engine, cfg, status, now = self.engine, self.engine.config, rt.status, time.monotonic()
        if status.attention or not cfg.watching_enabled:
            return []
        if status.paused_until:
            return [Finding("info", title, ("Uyku saatinde duraklatıldı.", "Paused for the sleep hours."))]
        if not status.running:
            return [Finding("info", title, _STARTING if self._starting() else ("Durdurulmuş.", "Stopped."))]
        if rt.task is None or rt.task.done():
            return [Finding("error", title, ("Çalışıyor görünüyor ama izleme işi durmuş. Hesabı durdurup yeniden başlatın.", "It looks running but its worker has stopped. Stop the account and start it again."))]
        session, found = status.watch_session, []
        if session is None:
            found.append(Finding("info", title, _same(status.status_message)))
            games = {game_key(name) for name in engine.account_config(rt.provider.name).priority_games}
            if cfg.only_listed_games and games and not any(game_key(c.game_name) in games and c.status == CampaignStatus.ACTIVE for c in rt.campaigns):
                found.append(Finding("info", title, ("Listenizdeki oyunların şu an kampanyası yok.", "The games on your list have no campaign right now.")))
        elif now - max(rt.last_tick_mono, rt.session_started_mono) > _STUCK_SECONDS:
            found.append(Finding("error", title, (f"{session.channel.display_name} kanalına 5 dakikadır izleme bildirilemiyor.", f"Watching {session.channel.display_name} has not been reported for 5 minutes.")))
        elif session.campaign_id and (idle := now - max(rt.last_progress_changed_mono, rt.session_started_mono)) > (cfg.stall_rotate_minutes + 5) * 60:
            found.append(Finding("warn", title, (f"Ödül {round(idle / 60)} dakikadır ilerlemiyor.", f"The drop has not progressed for {round(idle / 60)} minutes.")))
        if rt.refresh_failures:
            found.append(Finding("warn", title, (f"Kampanya listesi {rt.refresh_failures} kez yenilenemedi.", f"The campaign list failed to refresh {rt.refresh_failures} times.")))
        if cfg.realtime_updates and rt.provider.supports_realtime and not (rt.provider.realtime_status() or {}).get("connected"):
            found.append(Finding("warn", title, ("Canlı bildirim bağlantısı yok; ilerleme daha seyrek yoklanıyor.", "The live update connection is down, so progress is polled less often.")))
        if note := {
            "pinned": ("Elle seçtiğiniz kampanya izleniyor; o bitene ya da otomatiğe dönene kadar oyunlar sırayla izlenmez.",
                       "Your hand-picked campaign is being watched; games do not take turns until it ends or you go back to automatic."),
            "one_stream": ("Platform iki yayını birden saymadı; oyunlar sırayla izleniyor.", "The platform did not count two streams at once, so games take turns."),
        }.get(engine._multi_game_state(rt)):
            found.append(Finding("info", title, note))
        if session is not None and not any(f.state in ("error", "warn") for f in found):
            found.append(Finding("ok", title, (f"İzleniyor: {session.game_name or session.channel.display_name}", f"Watching {session.game_name or session.channel.display_name}")))
        return found

    @staticmethod
    def _rewards(rt: _PlatformRuntime, title: Text) -> list[Finding]:
        games = list(dict.fromkeys(c.game_name for c in rt.campaigns if c.ready_count > 0 and not c.is_account_linked))
        if not games:
            return []
        shown = ", ".join(games[:5])
        return [Finding("warn", title, (f"Ödül hazır ama oyun hesabı bağlı değil: {shown}", f"A drop is ready but the game account is not linked: {shown}"))]


def print_checkup(result: dict[str, Any], language: str = "tr") -> int:
    """Sonucu komut satırına yazar; hata varsa 1 döner."""
    marks = {"error": "HATA ", "warn": "UYARI", "info": "BİLGİ", "ok": "TAMAM"} if language == "tr" else {"error": "ERROR", "warn": "WARN ", "info": "INFO ", "ok": "OK   "}
    for row in result["findings"]:
        print(f"  [{marks[row['state']]}] {row['title'][language]}: {row['detail'][language]}")
    counts = result["counts"]
    print(f"\n  {counts['error']} hata, {counts['warn']} uyarı ({result['seconds']} sn)" if language == "tr" else f"\n  {counts['error']} errors, {counts['warn']} warnings ({result['seconds']} s)")
    return 1 if counts["error"] else 0
