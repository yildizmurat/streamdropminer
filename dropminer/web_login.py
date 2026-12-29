"""Panelin içinde açılan giriş penceresi.

Ekransız cihazda (Raspberry Pi, sunucu) ya da telefondan bağlanıldığında masaüstü giriş penceresi açılamaz. Burada
program, kendi cihazında geçici bir Chromium çalıştırır; sayfanın görüntüsünü panele gönderir, tıklama ve yazıları
sayfaya iletir. Kullanıcı sitenin gerçek giriş sayfasında kendi girişini yapar; 2FA veya doğrulama çıkarsa onu da
kendisi tamamlar. Oturum çerezi oluşunca hesap bağlanır, tarayıcı kapanır ve geçici profili silinir.

Yazılan şifre saklanmaz ve günlüğe girmez. Aynı anda tek pencere açılır; Chromium belleğin çoğunu kullanır.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import signal
import sys
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

from .cookies_io import PLATFORM_DOMAINS, _domain_matches, cookies_to_login_payload
from .desktop import has_gui_display, subprocess_kwargs
from .models import platform_of
from .providers.base import ProviderError
from .proxy_relay import ProxyRelay
from .remote_access import _KillWithParent

if TYPE_CHECKING:
    from .engine import MinerEngine

_NAMES = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "microsoft-edge-stable", "microsoft-edge", "brave-browser")
_WINDOWS_PATHS = ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe", "BraveSoftware/Brave-Browser/Application/brave.exe")
_MAC_PATHS = ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser")
_FLAGS = (
    "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-component-extensions-with-background-pages", "--disable-sync",
    "--disable-background-networking", "--disable-component-update", "--disable-breakpad", "--disable-gpu", "--mute-audio",
    "--password-store=basic", "--host-resolver-rules=MAP *.live-video.net ~NOTFOUND",
    "--disable-features=Translate,MediaRouter", "--window-size=1000,720",
)
# Yayın görüntüsü giriş için gerekmez; internet kotasını harcamasın (Kick'in ön izlemesi yukarıda, alan adıyla kapatılır)
_BLOCKED = ["*.m3u8*", "*.m4s*", "*.mp4*", "*.webm*", "*.ts?*"]

# Bu çerezler oluşunca giriş tamamlanmış sayılır. Listede olmayan platformda kullanıcı "Giriş yaptım"a basar.
_ALL_OF = {"kick": {"session_token"}, "chzzk": {"NID_AUT", "NID_SES"}, "steam": {"steamLoginSecure"}, "bilibili": {"SESSDATA"}, "douyu": {"acf_auth"}, "facebook": {"c_user", "xs"}}
_ANY_OF = {"soop": {"AuthTicket", "PdboxTicket"}, "youtube": {"SAPISID", "__Secure-3PAPISID"}}

_KEYS = {
    "Enter": (13, "\r"), "Backspace": (8, ""), "Tab": (9, ""), "Delete": (46, ""), "Escape": (27, ""), "Home": (36, ""), "End": (35, ""),
    "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""), "ArrowDown": (40, ""),
}
# Seçili kutunun türü; panel, şifre kutusunda yazılanı noktalı gösterir
_FIELD_JS = """(() => {
  let e = document.activeElement;
  while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
  if (!e) return "";
  if (e.tagName === "IFRAME" || e.tagName === "TEXTAREA" || e.isContentEditable) return "text";
  if (e.tagName !== "INPUT" || /^(button|submit|reset|checkbox|radio|image|file)$/.test(e.type)) return "";
  return e.type === "password" ? "password" : "text";
})()"""

_START_SECONDS = 60.0  # Raspberry Pi'de ilk açılış uzun sürer
_POLL_SECONDS = 1.5
_SETTLE_SECONDS = 1.5  # oturum çerezinden sonra gelen yan çerezler beklenir
_IDLE_SECONDS = 240.0  # kullanıcı doğrulama kodu için başka uygulamaya geçebilir
_MAX_SECONDS = 900.0
_MAX_TEXT = 2000


def find_browser() -> str | None:
    if custom := os.getenv("SDM_BROWSER", "").strip():
        return custom if Path(custom).is_file() else None
    if sys.platform == "win32":
        roots = [os.getenv(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        paths = [Path(root) / path for path in _WINDOWS_PATHS for root in roots if root]
    elif sys.platform == "darwin":
        paths = [Path(f"/Applications/{name}.app/Contents/MacOS/{name}") for name in _MAC_PATHS]
    else:
        return next((found for name in _NAMES if (found := shutil.which(name))), None)
    return next((str(path) for path in paths if path.is_file()), None)


class Devtools:
    """Tarayıcının hata ayıklama bağlantısı (Chrome DevTools Protocol)."""

    def __init__(self, socket: Any, on_event: Any) -> None:
        self._socket, self._on_event = socket, on_event
        self._waiting: dict[int, tuple[str, asyncio.Future[dict[str, Any]]]] = {}
        self._last_id = 0
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self._socket:
                message = json.loads(raw)
                if "method" in message:
                    if message["method"] == "Target.detachedFromTarget":
                        self._drop(message["params"]["sessionId"])
                    self._on_event(message["method"], message.get("params") or {}, message.get("sessionId", ""))
                    continue
                _, future = self._waiting.pop(message.get("id", 0), ("", None))
                if future and not future.done():
                    future.set_result(message)
        finally:
            self._drop()
            self._on_event("closed", {}, "")

    def _drop(self, session: str = "") -> None:
        """Kapanan sekmeden yanıt gelmez; bekleyenler zaman aşımını beklemeden bırakılır."""
        for key, (owner, future) in list(self._waiting.items()):
            if not session or owner == session:
                del self._waiting[key]
                if not future.done():
                    future.set_result({"error": {"message": "sekme kapandı"}})

    async def send(self, method: str, params: dict[str, Any] | None = None, session: str = "") -> int:
        """Yanıtını beklemeden gönderir; sayfa bir düğmeyle kapanırsa ya da donarsa sıradaki hareketler takılmaz."""
        self._last_id += 1
        body = {"id": self._last_id, "method": method, "params": params or {}}
        await self._socket.send(json.dumps({**body, "sessionId": session} if session else body))
        return self._last_id

    async def call(self, method: str, params: dict[str, Any] | None = None, session: str = "") -> dict[str, Any]:
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[self._last_id + 1] = (session, future)  # yanıt, gönderme bitmeden gelebilir
        key = await self.send(method, params, session)
        try:
            reply = await asyncio.wait_for(future, 20)
        finally:
            self._waiting.pop(key, None)
        if "error" in reply:
            raise ProviderError(f"Tarayıcı: {reply['error'].get('message', '')}"[:200])
        return reply.get("result") or {}

    async def close(self) -> None:
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
        await self._socket.close()


class LoginBrowser:
    """Geçici profilli tek bir Chromium ve onun görünen sekmesi."""

    def __init__(self, binary: str, profile: Path, proxy: str = "") -> None:
        self.binary, self.profile, self.proxy = binary, profile, proxy.strip()
        self.size = (1000, 640, 1.0)
        self.frame = b""
        self.changed = asyncio.Event()
        self.closed = asyncio.Event()
        self.host = ""
        self._unconfirmed: list[tuple[str, int]] = []  # onaylanmayan her görüntü sayılır; ikiden fazlası birikirse yenisi gelmez
        self._known: set[str] = set()
        self._pages: list[tuple[str, str]] = []  # (hedef, oturum); en sondaki görünür. Siteler girişi yeni pencerede açabilir
        self._processes: list[asyncio.subprocess.Process] = []
        self._jobs: set[asyncio.Task[Any]] = set()
        self._tools: Devtools | None = None
        self._relay: ProxyRelay | None = None
        self._windows_job = _KillWithParent()  # alt süreçleri de kapsar; program zorla kapatılırsa hepsi kapanır

    # --- Açılış ve kapanış ---

    def _arguments(self, proxy: str) -> list[str]:
        args = [self.binary, *_FLAGS, f"--user-data-dir={self.profile}"]
        if sys.platform.startswith("linux"):
            args.append("--disable-dev-shm-usage")
        if proxy:
            parts = urlsplit(proxy)
            scheme = "socks5" if parts.scheme.lower().startswith("socks") else "http"
            args.append(f"--proxy-server={scheme}://{parts.hostname}:{parts.port or (1080 if scheme == 'socks5' else 80)}")
            args.append("--webrtc-ip-handling-policy=disable_non_proxied_udp")  # site, asıl IP adresini proxy'nin dışından görmesin
        return args

    async def _spawn(self, args: list[str], env: dict[str, str], **options: Any) -> asyncio.subprocess.Process:
        if sys.platform != "win32":
            options["start_new_session"] = True  # alt süreçler de birlikte kapatılabilsin
        process = await asyncio.create_subprocess_exec(
            *args, env=env, stdin=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **options, **subprocess_kwargs()
        )
        self._processes.append(process)
        return process

    async def _virtual_screen(self, env: dict[str, str]) -> bool:
        """Ekransız Linux'ta tarayıcı, sanal ekranda (Xvfb) olağan bir pencere olarak açılır."""
        xvfb = shutil.which("Xvfb") if sys.platform.startswith("linux") else None
        if xvfb is None:
            return False
        process = await self._spawn([xvfb, "-displayfd", "1", "-screen", "0", "1280x1024x24", "-nolisten", "tcp"], env, stdout=asyncio.subprocess.PIPE)
        assert process.stdout is not None
        with contextlib.suppress(asyncio.TimeoutError):
            if number := (await asyncio.wait_for(process.stdout.readline(), 10)).strip():
                env["DISPLAY"] = f":{number.decode()}"
                return True
        return False

    async def start(self, url: str) -> None:
        if sys.platform.startswith("linux") and os.geteuid() == 0:
            raise ProviderError("Program root olarak çalışırken giriş penceresi açılmaz. Programı olağan bir kullanıcıyla çalıştırın.")
        proxy = self.proxy
        if proxy and (urlsplit(proxy).username or urlsplit(proxy).scheme.lower() == "https"):  # Chromium bunları kendisi kullanamaz
            self._relay = ProxyRelay(proxy)
            proxy = await self._relay.start()
        args = self._arguments(proxy)
        self.wipe()
        self.profile.mkdir(parents=True, mode=0o700)
        # Programın anahtarları (SDM_…) tarayıcıya geçmez; ayar ve çökme dosyaları da geçici profilde kalır
        env = {key: value for key, value in os.environ.items() if not key.startswith("SDM_")}
        if sys.platform.startswith("linux"):
            env.update(HOME=str(self.profile), XDG_CONFIG_HOME=str(self.profile), XDG_CACHE_HOME=str(self.profile))
        if has_gui_display() or not await self._virtual_screen(env):  # ekran varsa kullanıcının önüne pencere açılmasın
            args.append("--headless=new")
        process = await self._spawn([*args, "about:blank"], env, stdout=asyncio.subprocess.DEVNULL)
        if sys.platform == "win32":
            with contextlib.suppress(Exception):
                self._windows_job.add(process.pid)
        socket = await connect(await self._address(process), max_size=32 << 20, proxy=None, compression=None, close_timeout=1)
        self._tools = Devtools(socket, self._on_event)
        with contextlib.suppress(ProviderError):
            await self._tools.call("Browser.setDownloadBehavior", {"behavior": "deny"})
        await self._tools.call("Target.setDiscoverTargets", {"discover": True})
        targets = (await self._tools.call("Target.getTargets"))["targetInfos"]
        target = next(t["targetId"] for t in targets if t["type"] == "page")
        self._known.add(target)
        await self._show(target, (await self._tools.call("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"])
        # Yeni pencereler, hazırlık bitene kadar bekletilir; yoksa hemen açtıkları uyarı kutusu yakalanamaz
        await self._tools.call("Target.setAutoAttach", {
            "autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True, "filter": [{"type": "page"}, {"exclude": True}],
        })
        await self._page("Page.navigate", {"url": url})

    async def _address(self, process: asyncio.subprocess.Process) -> str:
        """Tarayıcı, seçtiği yerel bağlantı noktasını profil klasörüne yazar."""
        path, deadline = self.profile / "DevToolsActivePort", time.monotonic() + _START_SECONDS
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError):
                lines = path.read_text(encoding="utf-8").split()
                if len(lines) == 2:
                    return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
            if process.returncode is not None:
                break
            await asyncio.sleep(0.1)
        raise ProviderError("Giriş penceresi için tarayıcı açılamadı. Bellek yetersiz olabilir; biraz sonra yeniden deneyin.")

    def wipe(self) -> None:
        shutil.rmtree(self.profile, ignore_errors=True)

    async def close(self) -> None:
        for job in self._jobs:
            job.cancel()
        # Profil zaten silineceği için tarayıcının kendi kendine kapanması beklenmez
        if sys.platform == "win32":
            for process in self._processes:  # iş nesnesine alınmadan önce açılan alt süreçler de kapansın
                with contextlib.suppress(OSError, asyncio.TimeoutError):
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/T", "/F", "/PID", str(process.pid), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **subprocess_kwargs()
                    )
                    await asyncio.wait_for(killer.wait(), 5)
        self._windows_job.close()
        for process in reversed(self._processes):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                if sys.platform != "win32":
                    os.killpg(process.pid, signal.SIGKILL)
                elif process.returncode is None:
                    process.kill()
            await process.wait()
        if self._tools is not None:
            with contextlib.suppress(Exception):
                await self._tools.close()
        if self._relay is not None:
            await self._relay.close()
        self.closed.set()
        self.changed.set()
        for _ in range(120):  # Windows, kapanan süreçlerin dosyalarını bir süre kilitli tutar
            await asyncio.to_thread(self.wipe)
            if not self.profile.exists():
                return
            await asyncio.sleep(0.25)

    # --- Sekmeler ve görüntü ---

    def _later(self, work: Any) -> None:
        async def run() -> None:
            with contextlib.suppress(Exception):  # sekme bu arada kapanmış olabilir
                await work

        task = asyncio.create_task(run())
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    async def _page(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._tools is None or not self._pages:
            raise ProviderError("Giriş penceresi kapalı.")
        return await self._tools.call(method, params, self._pages[-1][1])

    async def _do(self, method: str, params: dict[str, Any]) -> None:
        """Kullanıcının hareketini görünen sekmeye iletir."""
        if self._tools is not None and self._pages:
            await self._tools.send(method, params, self._pages[-1][1])

    async def _show(self, target: str, session: str) -> None:
        assert self._tools is not None
        if self._pages:
            await self._tools.send("Page.stopScreencast", {}, self._pages[-1][1])
        self._pages.append((target, session))
        await self._tools.call("Page.enable", {}, session)
        await self._tools.send("Network.enable", {}, session)
        await self._tools.send("Network.setBlockedURLs", {"urls": _BLOCKED}, session)
        await self._tools.send("Runtime.runIfWaitingForDebugger", {}, session)
        if self._pages[-1][1] == session:  # bu arada kapanmış ya da üstüne yenisi açılmış olabilir
            await self._view()

    async def _view(self) -> None:
        width, height, scale = self.size
        await self._page("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False})
        await self._page("Page.bringToFront")
        self._unconfirmed.clear()
        await self._page("Page.startScreencast", {"format": "jpeg", "quality": 65, "maxWidth": round(width * scale), "maxHeight": round(height * scale)})

    async def _back_to_opener(self) -> None:
        if self._pages:
            await self._view()
        else:
            self.closed.set()
            self.changed.set()

    def _on_event(self, method: str, params: dict[str, Any], session: str) -> None:
        current = self._pages[-1] if self._pages else ("", "")
        if method == "Page.screencastFrame" and session == current[1]:
            self.frame = base64.b64decode(params["data"])
            self._unconfirmed.append((session, params["sessionId"]))
            self.changed.set()
        elif method == "Page.frameNavigated" and session == current[1] and not params["frame"].get("parentId"):
            self.host = urlsplit(params["frame"].get("url", "")).hostname or ""
            self.changed.set()
        elif method == "Page.javascriptDialogOpening" and self._tools is not None:
            self._later(self._tools.call("Page.handleJavaScriptDialog", {"accept": True}, session))
        elif method == "Target.attachedToTarget":
            target = params["targetInfo"]["targetId"]
            if target not in self._known:
                self._known.add(target)
                self._later(self._show(target, params["sessionId"]))
        elif method == "Target.targetDestroyed":
            if any(target == params["targetId"] for target, _ in self._pages):
                self._pages = [page for page in self._pages if page[0] != params["targetId"]]
                if params["targetId"] == current[0]:
                    self._later(self._back_to_opener())
        elif method in ("closed", "Inspector.targetCrashed"):  # ikincisi çoğunlukla belleğin yetmemesidir
            self.closed.set()
            self.changed.set()

    async def acknowledge(self) -> None:
        """Yeni görüntü ancak öncekisi gönderilince istenir; kimse bakmıyorken tarayıcı görüntü üretmez."""
        pending, self._unconfirmed = self._unconfirmed, []
        for session, number in pending:
            if self._tools is not None:
                await self._tools.send("Page.screencastFrameAck", {"sessionId": number}, session)

    # --- Kullanıcının hareketleri ---

    async def resize(self, width: Any, height: Any, scale: Any) -> None:
        size = (min(1280, max(320, int(width))), min(1000, max(360, int(height))), min(2.0, max(1.0, float(scale))))
        if size != self.size:
            self.size = size
            if self._pages:
                await self._view()

    async def mouse(self, kind: str, x: Any, y: Any, *, count: int = 1, dx: float = 0, dy: float = 0) -> None:
        """Konum, görüntünün 0–1 arasındaki oranıdır."""
        point = {"x": min(1.0, max(0.0, float(x))) * self.size[0], "y": min(1.0, max(0.0, float(y))) * self.size[1]}
        if kind == "wheel":
            await self._do("Input.dispatchMouseEvent", {"type": "mouseWheel", **point, "deltaX": max(-2000.0, min(2000.0, float(dx))), "deltaY": max(-2000.0, min(2000.0, float(dy)))})
            return
        event = {"down": "mousePressed", "up": "mouseReleased", "move": "mouseMoved"}[kind]
        button = {} if kind == "move" else {"button": "left", "clickCount": min(3, max(1, int(count)))}
        await self._do("Input.dispatchMouseEvent", {"type": event, **point, **button})

    async def type(self, text: str) -> None:
        text = text[:_MAX_TEXT]
        if len(text) == 1 and text.isprintable():
            await self._do("Input.dispatchKeyEvent", {"type": "keyDown", "key": text, "text": text})
            await self._do("Input.dispatchKeyEvent", {"type": "keyUp", "key": text})
        elif text:
            await self._do("Input.insertText", {"text": text})

    async def press(self, key: str) -> None:
        code, text = _KEYS[key]
        event = {"key": key, "code": key, "windowsVirtualKeyCode": code}
        await self._do("Input.dispatchKeyEvent", {"type": "keyDown" if text else "rawKeyDown", **event, **({"text": text} if text else {})})
        await self._do("Input.dispatchKeyEvent", {"type": "keyUp", **event})

    async def clear(self) -> None:
        """Seçili kutudaki yazıyı siler."""
        await self._do("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "a", "code": "KeyA", "commands": ["selectAll"]})
        await self._do("Input.dispatchKeyEvent", {"type": "keyUp", "key": "a", "code": "KeyA"})
        await self.press("Backspace")

    async def back(self) -> None:
        history = await self._page("Page.getNavigationHistory")
        if (index := history["currentIndex"]) > 1:  # ilk kayıt boş sayfadır
            await self._page("Page.navigateToHistoryEntry", {"entryId": history["entries"][index - 1]["id"]})

    async def field(self) -> str:
        reply = await self._page("Runtime.evaluate", {"expression": _FIELD_JS, "returnByValue": True})
        return str((reply.get("result") or {}).get("value") or "")

    async def cookies(self, platform: str) -> list[dict[str, Any]]:
        assert self._tools is not None
        found = (await self._tools.call("Storage.getCookies")).get("cookies") or []
        return [
            {"name": c["name"], "value": c["value"], "domain": c["domain"], "path": c.get("path") or "/"}
            for c in found
            if _domain_matches(c["domain"], PLATFORM_DOMAINS[platform]) and ("steampowered.com" not in c["domain"] or c["name"] == "steamRefresh_steam")
        ]


class WebLogin:
    """Bir hesabın açık giriş penceresi: görüntüyü izleyen panele durumu bildirir, oturum oluşunca hesabı bağlar."""

    def __init__(self, engine: MinerEngine, platform: str, browser: LoginBrowser) -> None:
        self.engine, self.platform, self.browser = engine, platform, browser
        self.base = platform_of(platform)
        self.state, self.message = "opening", ""  # opening | ready | checking | done | error
        self.finished = asyncio.Event()
        self.viewers = 0
        self._left_at = time.monotonic()
        self._tried: set[tuple[str, ...]] = set()
        self._wanted = asyncio.Event()  # kullanıcı "Giriş yaptım" dedi
        self._outbox: deque[dict[str, Any]] = deque(maxlen=20)
        self.task = asyncio.create_task(self._run(), name=f"web-login-{platform}")

    def _set(self, state: str, message: str = "") -> None:
        self.state, self.message = state, message
        self.browser.changed.set()

    async def _run(self) -> None:
        rt = self.engine._require_runtime(self.platform)
        rt.login_task_active = True
        self.engine._schedule_state_broadcast()
        try:
            await self.browser.start(rt.provider.get_login_spec()["login_url"])
            self._set("ready")
            await self._wait_for_session()
        except asyncio.CancelledError:
            self._set("error", "Giriş penceresi kapatıldı.")
            raise
        except Exception as exc:
            self.engine.log("WARNING", self.platform, f"Giriş penceresi kapandı: {exc}")
            self._set("error", str(exc) or "Giriş penceresi kapandı.")
        finally:
            rt.login_task_active = False
            self.engine._schedule_state_broadcast()
            await self.browser.close()
            if self.browser.profile.exists():
                self.engine.log("WARNING", self.platform, "Giriş penceresinin geçici profili silinemedi; program yeniden açılınca silinecek.")
            self.finished.set()

    async def _wait_for_session(self) -> None:
        deadline = time.monotonic() + _MAX_SECONDS
        while time.monotonic() < deadline:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wanted.wait(), _POLL_SECONDS)
            if self.browser.closed.is_set():
                raise ProviderError("Tarayıcı kapandı. Bellek yetersiz olabilir; biraz sonra yeniden deneyin.")
            if not self.viewers and time.monotonic() - self._left_at > _IDLE_SECONDS:
                raise ProviderError("Giriş penceresi uzun süre kullanılmadığı için kapatıldı.")
            manual = self._wanted.is_set()
            self._wanted.clear()
            if await self._try_session(manual):
                return
        raise ProviderError("Giriş penceresi zaman aşımına uğradı (15 dk).")

    def _session_key(self, cookies: list[dict[str, Any]]) -> tuple[str, ...]:
        values = {c["name"]: c["value"] for c in cookies if c["value"]}
        if wanted := _ALL_OF.get(self.base):
            return tuple(values[name] for name in sorted(wanted)) if wanted <= values.keys() else ()
        return tuple(values[name] for name in sorted(_ANY_OF.get(self.base, set()) & values.keys()))

    async def _try_session(self, manual: bool) -> bool:
        key = self._session_key(await self.browser.cookies(self.base))
        if not manual and (not key or key in self._tried):
            return False
        self._set("checking")
        await asyncio.sleep(_SETTLE_SECONDS)
        cookies = await self.browser.cookies(self.base)
        self._tried.add(self._session_key(cookies))
        try:
            account = await self.engine.login_with_token(self.platform, cookies_to_login_payload(self.base, cookies))
        except Exception as exc:
            # Site, giriş yapmamış ziyaretçiye de çerez verebilir; pencere açık kalır ve kullanıcı sürdürür
            self._set("ready", str(exc) if manual else "")
            return False
        self._set("done", account.username or "")
        return True

    # --- Panelle konuşma ---

    async def serve(self, send_json: Any, send_bytes: Any, receive: Any) -> None:
        """Bağlı panele görüntüyü akıtır ve hareketlerini uygular; panel kopunca pencere bir süre daha açık kalır."""
        self.viewers += 1
        reading = asyncio.create_task(self._read(receive))
        shown: tuple[str, str, str] | None = None
        frame = b""
        try:
            while not reading.done():
                self.browser.changed.clear()
                status = (self.state, self.message, self.browser.host)
                if status != shown:
                    shown = status
                    await send_json({"type": "status", "state": status[0], "message": status[1], "host": status[2]})
                while self._outbox:
                    await send_json(self._outbox.popleft())
                if self.state in ("done", "error"):
                    return
                if self.browser.frame is not frame:
                    frame = self.browser.frame
                    await send_bytes(frame)
                    self.browser._later(self.browser.acknowledge())
                    await asyncio.sleep(0.06)  # saniyede en çok ~15 görüntü
                waiting = asyncio.create_task(self.browser.changed.wait())
                await asyncio.wait({reading, waiting}, return_when=asyncio.FIRST_COMPLETED)
                waiting.cancel()
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)
            self.viewers -= 1
            self._left_at = time.monotonic()

    async def _read(self, receive: Any) -> None:
        while True:
            event = await receive()
            if event.get("t") == "close":
                self.task.cancel()
                return
            if event.get("t") == "size":
                with contextlib.suppress(Exception):
                    await self.browser.resize(event["w"], event["h"], event.get("s") or 1)
            elif self.state in ("ready", "checking"):
                with contextlib.suppress(ProviderError, KeyError, TypeError, ValueError, asyncio.TimeoutError):  # bozuk ya da geç kalmış hareket
                    await self._apply(event)

    async def _apply(self, event: dict[str, Any]) -> None:
        kind, browser = event.get("t"), self.browser
        if kind == "mouse":
            await browser.mouse(event["k"], event["x"], event["y"], count=event.get("n") or 1, dx=event.get("dx") or 0, dy=event.get("dy") or 0)
            if event["k"] != "up":
                return
        elif kind == "text":
            await browser.type(str(event["v"]))
            return
        elif kind == "key":
            await browser.press(event["k"])
            if event["k"] not in ("Tab", "Enter"):
                return
        elif kind in ("back", "clear"):
            await (browser.back() if kind == "back" else browser.clear())
            return
        elif kind == "done":
            self._wanted.set()
            return
        else:
            return
        await asyncio.sleep(0.15)  # tıklanan kutu odağı alsın
        self._outbox.append({"type": "field", "kind": await browser.field()})
        browser.changed.set()


class WebLogins:
    """Tek seferde tek giriş penceresini yönetir."""

    CACHE_SECONDS = 15.0

    def __init__(self, engine: MinerEngine) -> None:
        self.engine = engine
        self.current: WebLogin | None = None
        self._binary: tuple[float, str | None] = (0.0, None)
        self._lock = asyncio.Lock()

    @property
    def binary(self) -> str | None:
        now = time.monotonic()
        if not self._binary[0] or now - self._binary[0] > self.CACHE_SECONDS:
            self._binary = (now, find_browser())
        return self._binary[1]

    async def open(self, platform: str) -> WebLogin:
        """Hesabın penceresini açar; aynı hesabın penceresi zaten açıksa ona döner."""
        if "device_login" in self.engine._require_runtime(platform).provider.capabilities:
            raise ProviderError("Bu platformda kodla giriş yapın; web oturumunu platform bu program için kabul etmiyor.")
        async with self._lock:
            current = self.current
            if current and current.platform == platform and not current.task.done() and current.state not in ("done", "error"):
                return current
            await self.close()
            binary = self.binary
            if binary is None:
                raise ProviderError("Bu cihazda Chromium, Chrome ya da Edge bulunamadı.")
            if self.engine._require_runtime(platform).login_task_active:
                raise ProviderError("Bu hesap için başka bir giriş penceresi zaten açık.")
            await self.engine.vpn.wait_ready(platform)
            proxy = self.engine.account_config(platform).proxy_url
            browser = LoginBrowser(binary, self.engine.store.data_dir / "login_profile", proxy)
            self.current = WebLogin(self.engine, platform, browser)
            self.engine.log("INFO", platform, "Panelin içinde giriş penceresi açılıyor.")
            return self.current

    def wipe(self) -> None:
        """Program giriş sırasında kapandıysa geçici profil diskte kalmasın."""
        shutil.rmtree(self.engine.store.data_dir / "login_profile", ignore_errors=True)

    async def close(self) -> None:
        current, self.current = self.current, None
        if current is not None:
            current.task.cancel()
            await asyncio.wait({current.task}, timeout=15)
