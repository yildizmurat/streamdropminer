"""Cloudflare Tunnel (cloudflared) ile panele uzaktan erişim.

Modemde port açılmaz: cloudflared dışarıya bağlanır ve gelen istekleri yalnızca bu bilgisayardan erişilen
ayrı bir kapıya (varsayılan 127.0.0.1:8766) iletir. O kapıdan gelen her istek "uzak" diye işaretlenir ve
panel şifresi ister; ana porttaki şifresiz yerel kullanım değişmez. Şifre veya OIDC yoksa tünel açılmaz.

- Hızlı tünel: hesap gerekmez, `https://….trycloudflare.com` adresi her açılışta değişir.
- Kendi alan adı: Cloudflare panelindeki tünel belirteciyle sabit adres.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import socket
import struct
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import uvicorn

from .desktop import subprocess_kwargs
from .web.auth import REMOTE_SCOPE_KEY

if TYPE_CHECKING:
    from .engine import MinerEngine
    from .web.auth import PanelAuth

_GATE_HOST = "127.0.0.1"
_QUICK_URL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
_CONFIG_RE = re.compile(r'config="((?:[^"\\]|\\.)*)"')
_ERROR_RE = re.compile(r"\b(?:ERR|FTL)\b\s+(.*)")
_CONNECTION_RE = re.compile(r"\bconnIndex=(\d+)")
_DNS_QUERY = "https://cloudflare-dns.com/dns-query"
_DNS_SERVER = ("1.1.1.1", 53)  # bazı ağlar HTTPS üzerinden DNS'i kapatır; o zaman düz DNS ile sorulur
_DNS_FIRST_DELAY = 6.0
_DNS_INTERVAL = 5.0
_DNS_WAIT = 75.0  # "yok" yanıtı DNS'te 60 saniye saklanır
_BINARY_CACHE_SECONDS = 15.0
_STABLE_SECONDS = 60.0
_MAX_BACKOFF = 300.0


def find_cloudflared() -> str | None:
    if custom := os.getenv("SDM_CLOUDFLARED", "").strip():
        return custom if Path(custom).is_file() else None
    if found := shutil.which("cloudflared"):
        return found
    # winget, PATH'i açık olan programlara duyurmaz; kurulduğu klasöre de bakılır
    folders = [Path(sys.executable).parent, Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    if sys.platform == "win32":
        roots = [os.getenv(name) for name in ("ProgramFiles", "ProgramFiles(x86)")]
        folders = [folders[0], *(Path(root) / "cloudflared" for root in roots if root)]
        if local := os.getenv("LOCALAPPDATA"):
            folders.append(Path(local) / "Microsoft/WinGet/Links")
    name = "cloudflared.exe" if sys.platform == "win32" else "cloudflared"
    return next((str(folder / name) for folder in folders if (folder / name).is_file()), None)


class _KillWithParent:
    """Program zorla kapatılsa da başlattığı sürecin açık kalmaması için Windows iş nesnesi (öbür sistemlerde etkisizdir)."""

    def __init__(self) -> None:
        self._job: int | None = None

    def close(self) -> None:
        """Nesnedeki süreçleri, alt süreçleriyle birlikte hemen kapatır."""
        if self._job is not None:
            import ctypes
            from ctypes import wintypes

            job, self._job = self._job, None
            ctypes.WinDLL("kernel32").CloseHandle(wintypes.HANDLE(job))

    def add(self, pid: int) -> None:
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("Basic", BasicLimits), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        if self._job is None:
            limits = ExtendedLimits()
            limits.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            job = kernel32.CreateJobObjectW(None, None)
            if not job or not kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                return
            self._job = job
        process = kernel32.OpenProcess(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if process:
            kernel32.AssignProcessToJobObject(self._job, process)
            kernel32.CloseHandle(process)


class _GateServer(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # Ctrl+C ana sunucunundur
        yield


def _plain_dns_has(host: str) -> bool:
    """Adın A kaydı var mı?

    Bu cihazın çözümleyicisi kullanılmaz ve TCP ile sorulur: bazı ağlar UDP sorularını kendileri yanıtlar,
    kayıt oluşmadan gelen sorunun "yok" yanıtını da uzun süre saklayıp adresi evdeki bütün cihazlara kapatır.
    """
    number = os.urandom(2)
    name = b"".join(bytes([len(part)]) + part.encode("ascii") for part in host.split("."))
    question = number + struct.pack(">5H", 0x0100, 1, 0, 0, 0) + name + b"\0" + struct.pack(">2H", 1, 1)
    with contextlib.suppress(OSError, struct.error), socket.create_connection(_DNS_SERVER, 3.0) as sock:
        sock.sendall(struct.pack(">H", len(question)) + question)
        with sock.makefile("rb") as stream:
            reply = stream.read(struct.unpack(">H", stream.read(2))[0])
        flags, _questions, answers = struct.unpack(">3H", reply[2:8])
        return reply[:2] == number and flags & 15 == 0 and answers > 0
    return False


class RemoteAccess:
    def __init__(self, engine: MinerEngine) -> None:
        self.engine = engine
        self.app: Any = None
        self.auth: PanelAuth | None = None
        self.state = "off"  # off | starting | connected | error
        self.since = 0.0  # şimdiki durumun başladığı an
        self.url = ""
        self.error = ""
        self.port = 0
        self._task: asyncio.Task[None] | None = None
        self._running: tuple[str, int] | None = None
        self._jobs = _KillWithParent()
        self._binary: tuple[float, str | None] = (0.0, None)
        self._announced = ""

    def bind(self, app: Any, auth: PanelAuth) -> None:
        self.app, self.auth = app, auth

    # --- Durum ---

    @staticmethod
    def hide_address(text: str, address: str) -> str:
        """Hata raporu paylaşılabilir; panelin adresi içinde kalmasın."""
        text = _QUICK_URL_RE.sub("***", text)
        return text.replace(address, "***") if address else text

    def binary(self, *, fresh: bool = False) -> str | None:
        now = time.monotonic()
        if fresh or not self._binary[0] or now - self._binary[0] > _BINARY_CACHE_SECONDS:
            self._binary = (now, find_cloudflared())
        return self._binary[1]

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "url": self.url if self.state == "connected" else "",
            "error": self.error,
            "installed": self.binary() is not None,
            "named": bool(self.engine.config.tunnel_token),
            "password": self.auth.password_source if self.auth else "",
            "ready": bool(self.auth and self.auth.can_go_remote),
        }

    def _set(self, state: str, error: str = "") -> None:
        if (state, error) != (self.state, self.error):
            changed = state != self.state
            if changed:
                self.since = time.monotonic()
            self.state, self.error = state, error
            self.engine._schedule_state_broadcast()
            if changed and state in ("connected", "off"):  # kısa kopmalarda düğme yerinde kalır
                self.engine.telegram.refresh_panel_button()

    def _fail(self, message: str) -> None:
        if message != self.error:
            self.engine.log("WARNING", "system", f"Uzaktan erişim açılamadı: {message}")
        self._set("error", message)

    # --- Yaşam döngüsü ---

    def sync(self, *, restart: bool = False) -> None:
        """Tüneli güncel ayarlara göre açar, yeniler veya kapatır."""
        cfg = self.engine.config
        wanted = (cfg.tunnel_token, cfg.tunnel_port) if cfg.remote_access else None
        alive = self._task is not None and not self._task.done()
        if not restart and wanted == self._running and alive == (wanted is not None):
            return
        previous, self._running = self._task, wanted
        if wanted is None:
            self._task = asyncio.create_task(self._stop(previous)) if alive else None
            self.url = self._announced = ""
            self._set("off")
            return
        self.url = ""
        self._set("starting")
        self.engine.telegram.refresh_panel_button()  # eski adres birazdan geçersiz
        self._task = asyncio.create_task(self._run(previous, *wanted), name="remote-access")

    @staticmethod
    async def _stop(task: asyncio.Task[None] | None) -> None:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        task, self._task, self._running = self._task, None, None
        await self._stop(task)
        self.state, self.url, self.error = "off", "", ""

    async def _run(self, previous: asyncio.Task[None] | None, token: str, port: int) -> None:
        await self._stop(previous)  # eski tünel kapanmadan kapı yeniden açılamaz
        if self.app is None or self.auth is None or not self.auth.can_go_remote:
            self._fail("Önce panel şifresi belirleyin. Şifresiz panel internete açılmaz.")
            return
        binary = self.binary(fresh=True)
        if binary is None:
            self._fail("cloudflared bulunamadı. Kurduktan sonra yeniden deneyin.")
            return
        try:
            async with self._gate(port, fixed=bool(token)) as self.port:
                await self._keep_tunnel(binary, token)
        except OSError as exc:
            self._fail(f"{port} numaralı port kullanılamıyor: {exc.strerror or exc}" if token else str(exc))

    @contextlib.asynccontextmanager
    async def _gate(self, port: int, *, fixed: bool):
        """Tünelin bağlandığı yerel kapı: aynı panel, ama her istek uzaktan gelmiş sayılır."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform != "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((_GATE_HOST, port))
            except OSError:
                if fixed:  # adres Cloudflare panelinde bu porta yazılıdır
                    raise
                sock.bind((_GATE_HOST, 0))
            app = self.app

            async def gate(scope: dict[str, Any], receive: Any, send: Any) -> None:
                await app({**scope, REMOTE_SCOPE_KEY: True}, receive, send)

            server = _GateServer(uvicorn.Config(
                gate, lifespan="off", access_log=False, log_config=None, log_level="warning", timeout_graceful_shutdown=2
            ))
            serving = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                while not server.started:
                    if serving.done():
                        raise OSError("Tünelin bağlanacağı yerel kapı açılamadı.")
                    await asyncio.sleep(0.02)
                yield sock.getsockname()[1]
            finally:
                server.should_exit = True
                await asyncio.gather(serving, return_exceptions=True)
        finally:
            sock.close()

    async def _keep_tunnel(self, binary: str, token: str) -> None:
        delay = 5.0
        while True:
            started = time.monotonic()
            reason = await self._tunnel_once(binary, token)
            self.url = ""
            delay = 5.0 if time.monotonic() - started > _STABLE_SECONDS else min(_MAX_BACKOFF, delay * 2)
            self._fail(reason)
            await asyncio.sleep(delay)

    def _command(self, binary: str, token: str) -> tuple[list[str], dict[str, str]]:
        base = [binary, "tunnel", "--no-autoupdate"]
        if token:  # belirteç, işlem listesinde görünmesin diye komut satırına yazılmaz
            return [*base, "run"], {**os.environ, "TUNNEL_TOKEN": token}
        # Kullanıcının kendi ~/.cloudflared/config.yml dosyası hızlı tüneli bozmasın
        config = self.engine.store.data_dir / "cloudflared.yml"
        config.write_text("no-autoupdate: true\n", encoding="utf-8")
        return [*base, "--config", str(config), "--url", f"http://{_GATE_HOST}:{self.port}"], dict(os.environ)

    async def _tunnel_once(self, binary: str, token: str) -> str:
        """cloudflared'ı kapanana dek çalıştırır ve kapanma nedenini döndürür."""
        command, env = self._command(binary, token)
        process = await asyncio.create_subprocess_exec(
            *command, env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            limit=1 << 20, **subprocess_kwargs(),
        )
        with contextlib.suppress(Exception):
            self._jobs.add(process.pid)
        last_error = last_line = ""
        links: set[str] = set()  # cloudflared, Cloudflare'e en çok dört ayrı bağlantı açar
        going_live: asyncio.Task[None] | None = None
        try:
            assert process.stderr is not None
            async for raw in process.stderr:
                line = raw.decode("utf-8", errors="replace").rstrip()
                last_line = line or last_line
                if match := _ERROR_RE.search(line):
                    last_error = self._explain(match[1], token)
                    if not links:
                        self._fail(last_error)
                if not token and (found := _QUICK_URL_RE.search(line)):
                    self.url = found[0]
                elif token and (match := _CONFIG_RE.search(line)):
                    self._read_named_config(match[1])
                if link := _CONNECTION_RE.search(line):
                    if "Registered tunnel connection" in line:
                        links.add(link[1])
                    elif link[1] in links and ("Retrying connection" in line or "Unregistered tunnel connection" in line):
                        links.discard(link[1])
                        if not links:
                            self._set("starting")
                if links and self.url and self.state != "connected" and (going_live is None or going_live.done()):
                    going_live = asyncio.create_task(self._go_live(links, named=bool(token)))
            await process.wait()
        finally:
            await self._stop(going_live)
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
        return last_error or self._explain(last_line, token) or f"cloudflared kapandı (kod {process.returncode})."

    @staticmethod
    async def _wait_for_dns(host: str) -> None:
        """Hızlı tünelin adresi DNS'e saniyeler sonra düşer ve erken soran cihaz "yok" yanıtını bir süre saklar.

        Bu yüzden adres hazır olana dek gösterilmez; bu bilgisayarın DNS'i de aynı nedenle kullanılmaz.
        """
        deadline = time.monotonic() + _DNS_WAIT
        await asyncio.sleep(_DNS_FIRST_DELAY)
        async with httpx.AsyncClient(timeout=4.0) as client:
            while time.monotonic() < deadline:
                try:
                    reply = await client.get(_DNS_QUERY, params={"name": host, "type": "A"}, headers={"Accept": "application/dns-json"})
                    found = bool(reply.json().get("Answer"))
                except (httpx.HTTPError, ValueError):
                    found = await asyncio.to_thread(_plain_dns_has, host)
                if found:
                    await asyncio.sleep(2)  # kayıt bütün sunuculara yayılsın
                    return
                await asyncio.sleep(_DNS_INTERVAL)

    @staticmethod
    def _explain(message: str, token: str) -> str:
        if token:
            message = message.replace(token, "***")
        lowered = message.lower()
        if "failed to get tunnel" in lowered or "token is not valid" in lowered or "unauthorized" in lowered:
            return "Tünel belirteci geçersiz veya tünel silinmiş."
        return message[:200]

    def _read_named_config(self, raw: str) -> None:
        """Cloudflare panelindeki adreslerden bu kapıya yönleneni bulur; yanlış porta yönleneni söyler."""
        try:
            rules = json.loads(json.loads(f'"{raw}"')).get("ingress") or []
        except (ValueError, AttributeError):
            return
        host = next((r.get("hostname") for r in rules if r.get("hostname") and str(r.get("service", "")).rstrip("/").endswith(f":{self.port}")), "")
        self.url = f"https://{host}" if host else ""
        if not host:
            self._fail(f"Cloudflare panelinde bu tünele, hizmet adresi http://localhost:{self.port} olan bir alan adı ekleyin.")

    async def _go_live(self, links: set[str], *, named: bool) -> None:
        if not named and self.url != self._announced:
            await self._wait_for_dns(self.url.removeprefix("https://"))
        if not links or not self.url:
            return  # beklerken koptu; yeniden bağlanınca bir daha denenir
        self._set("connected")
        if self.url == self._announced:
            return
        self._announced = self.url
        self.engine.log("INFO", "system", f"Uzaktan erişim açık: {self.url}")
        self.engine.telegram.announce_panel()
