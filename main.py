from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from typing import Any

import uvicorn

from dropminer import APP_NAME, __version__
from dropminer.autostart import InstanceLock
from dropminer.checkup import print_checkup
from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv, load_runtime_env
from dropminer.models import PlatformState
from dropminer.storage import DATA_DIR
from dropminer.web.auth import PanelAuth
from dropminer.web.server import create_app


def _find_free_port(host: str, preferred: int, span: int = 20) -> int:
    for port in range(preferred, preferred + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    return preferred


def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def _has_display() -> bool:
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _run_check(env: RuntimeEnv) -> int:
    """Çalışan programa hata denetimi yaptırır ve sonucu yazar. Hata varsa 1, programa ulaşılamazsa 2 döner."""
    data_dir = env.data_dir or DATA_DIR
    host = env.host if env.host not in ("0.0.0.0", "::", "") else "127.0.0.1"
    base = f"http://{f'[{host}]' if ':' in host else host}:{env.port}"
    open_url = urllib.request.build_opener(urllib.request.ProxyHandler({})).open  # yerel adres proxy'ye sorulmaz
    try:
        with open_url(f"{base}/api/health", timeout=10) as reply:
            health = json.load(reply)
        headers = {}
        if health["auth_required"]:
            if not env.session_secret and not (data_dir / ".panel_secret").exists():
                print(f"Oturum anahtarı bulunamadı: {data_dir}. --env-file ile programın .env dosyasını verin.", flush=True)
                return 2
            headers["Authorization"] = "Bearer " + PanelAuth(env.web_password, env.session_secret, data_dir).issue_token(120)
        with open_url(urllib.request.Request(f"{base}/api/check", b"", headers), timeout=90) as reply:
            result = json.load(reply)
    except urllib.error.HTTPError as exc:
        hint = " Komutu programı çalıştıran kullanıcıyla ya da sudo ile çalıştırın." if exc.code == 401 else ""
        print(f"Denetim yapılamadı (HTTP {exc.code}).{hint}", flush=True)
        return 2
    except PermissionError:
        print("Programın ayar dosyaları okunamadı. Komutu sudo ile çalıştırın.", flush=True)
        return 2
    except (OSError, ValueError, KeyError):
        print(f"Program yanıt vermiyor: {base}. Çalıştığından emin olun; Raspberry Pi'de günlük: sudo journalctl -u streamdropminer -n 50", flush=True)
        return 2
    print(f"{APP_NAME} v{health['version']} — hata denetimi\n", flush=True)
    return print_checkup(result)


def _build_tooltip(engine: MinerEngine) -> str:
    parts: list[str] = []
    for status in engine.statuses():
        if (session := status.watch_session) is not None:
            parts.append(f"{status.display_name}: {session.channel.display_name}")
        elif status.running:
            parts.append(f"{status.display_name}: Bekleniyor")
    if not parts:
        return f"{APP_NAME} — Hazır"
    used_kb = engine.bandwidth.snapshot()["total"]["total_bytes"] / 1024.0
    used_str = f"{used_kb:.0f} KB" if used_kb < 1024 else f"{used_kb / 1024:.1f} MB"
    return f"{APP_NAME} ({used_str})\n" + " | ".join(parts)


def _compute_tray_state(engine: MinerEngine) -> str:
    states = {status.state for status in engine.statuses()}
    if states & {PlatformState.ERROR, PlatformState.AUTH_REQUIRED}:
        return "error"
    if PlatformState.WATCHING in states:
        return "active"
    if states & {PlatformState.FETCHING, PlatformState.AUTHENTICATING, PlatformState.CLAIMING}:
        return "fetching"
    return "idle"


def main() -> int:
    # PyInstaller frozen (.exe) modunda yardımcı alt süreçleri doğrudan çalıştır
    if len(sys.argv) >= 2 and sys.argv[1] == "--_internal-login":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from dropminer.desktop.login_window import main as login_main
        return login_main()
    if len(sys.argv) >= 2 and sys.argv[1] == "--_internal-kick-worker":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        from dropminer.desktop.kick_browser_worker import main as worker_main
        return worker_main()

    # PyInstaller --windowed veya pythonw modunda stdout/stderr None olabilir;
    # uvicorn'un isatty() çökmesini engellemek için devnull'a yönlendir.
    no_console = sys.stderr is None
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{__version__} — Düşük kotalı drop madencisi")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} v{__version__}")
    parser.add_argument("--env-file", default=None, help="Özel .env dosya yolu")
    parser.add_argument("--host", default=None, help="Dinlenecek IP (varsayılan: .env veya 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Port numarası (varsayılan: .env veya 8765)")
    parser.add_argument("--headless", action="store_true", help="Tarayıcı ve sistem tepsisi olmadan yalnızca sunucu")
    parser.add_argument("--desktop", action="store_true", help="Yerel masaüstü uygulama penceresini aç (PyQt6-WebEngine)")
    parser.add_argument("--tray", action="store_true", help="Doğrudan sistem tepsisine küçültülmüş başlat")
    parser.add_argument("--log", action="store_true", help="Günlükleri data/streamdropminer.log dosyasına da yaz")
    parser.add_argument("--allow-multiple", action="store_true", help="Tek-örnek (lock.file) kilidini atla")
    parser.add_argument("--check", action="store_true", help="Çalışan programda hata denetimi yap, sonucu yaz ve çık")
    parser.add_argument("--no-browser", action="store_true", help="Açılışta web tarayıcısını otomatik açma")
    parser.add_argument("--no-tray", action="store_true", help="Sistem tepsisi ikonunu devre dışı bırak")
    args = parser.parse_args()

    try:
        env = load_runtime_env(args.env_file)
    except PermissionError as exc:
        print(f"Ayar dosyası okunamadı: {exc.filename}. Komutu sudo ile çalıştırın.", flush=True)
        return 2
    if args.log:
        env.log_to_file = True
    if args.tray:
        env.start_tray = True
    if args.allow_multiple:
        env.allow_multiple = True
    host = args.host or env.host
    preferred_port = args.port if args.port is not None else env.port
    env.host = host
    env.port = preferred_port
    env.headless = args.headless or env.headless
    if args.check:
        return _run_check(env)

    lock: InstanceLock | None = None
    if not env.allow_multiple:
        lock = InstanceLock((env.data_dir or DATA_DIR) / "lock.file")
        if not lock.acquire():
            print(f"[{APP_NAME}] Aynı veri klasörüyle başka bir örnek zaten çalışıyor (--allow-multiple ile aşılabilir).", flush=True)
            return 2

    headless = args.headless or env.headless
    frozen_default_desktop = getattr(sys, "frozen", False) and (os.getenv("SDM_DESKTOP") is None)
    desktop = (args.desktop or env.desktop or frozen_default_desktop) and not headless
    no_browser = args.no_browser or env.no_browser
    no_tray = args.no_tray or env.no_tray

    port = _find_free_port(host, preferred_port)
    env.port = port
    local_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    local_url = f"http://{local_host}:{port}"

    engine = MinerEngine(runtime_env=env)
    app = create_app(engine, runtime_env=env)

    has_pyqt = importlib.util.find_spec("PyQt6") is not None
    has_webengine = has_pyqt and importlib.util.find_spec("PyQt6.QtWebEngineWidgets") is not None
    can_gui = _has_display() and not headless

    use_desktop = desktop and can_gui and has_webengine
    use_tray = (not use_desktop) and can_gui and (not no_tray) and has_pyqt
    open_browser = (not use_desktop) and can_gui and (not no_browser)

    print(f"[{APP_NAME} v{__version__}] Yerel panel: {local_url}", flush=True)
    if env.is_remote_exposed:
        lan_ip = _detect_lan_ip()
        if lan_ip:
            print(f"[{APP_NAME}] Ağdan erişim: http://{lan_ip}:{port}", flush=True)
        if not app.state.panel_auth.enabled:
            print("UYARI: Panelin şifresi yok! Panelde Ayarlar › Sistem bölümünden şifre belirleyin.", flush=True)
    if desktop and not use_desktop:
        print("Bilgi: Masaüstü penceresi için PyQt6-WebEngine ve grafik ekran gerekir; web moduna geçiliyor.", flush=True)

    uv_kwargs = {"host": host, "port": port, "log_level": "warning", "access_log": False}
    if no_console:
        uv_kwargs["log_config"] = None
    uv_config = uvicorn.Config(app, **uv_kwargs)
    server = uvicorn.Server(uv_config)

    if not use_desktop and not use_tray:
        if open_browser:
            threading.Timer(1.3, lambda: webbrowser.open(local_url)).start()
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            if lock is not None:
                lock.release()
        return 0

    # Qt (masaüstü penceresi veya tepsi) ana iş parçacığında, uvicorn ayrı iş parçacığında çalışır
    loop_holder: dict[str, asyncio.AbstractEventLoop] = {}
    ready_evt = threading.Event()

    def _run_server() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop_holder["loop"] = loop
        ready_evt.set()
        try:
            loop.run_until_complete(server.serve())
        finally:
            loop.close()

    server_thread = threading.Thread(target=_run_server, name="uvicorn-thread", daemon=True)
    server_thread.start()
    ready_evt.wait(timeout=5.0)

    for _ in range(40):
        if server.started or not server_thread.is_alive():
            break
        time.sleep(0.15)

    def _request_shutdown() -> None:
        server.should_exit = True

    tray_options: dict[str, Any] = {
        "url": local_url,
        "loop": loop_holder["loop"],
        "on_start_all": engine.start_all,
        "on_stop_all": engine.stop_all,
        "on_quit": _request_shutdown,
        "get_tooltip": lambda: _build_tooltip(engine),
        "get_state": lambda: _compute_tray_state(engine),
        "register_notifier": engine.notifier.set_desktop_callback,
    }
    try:
        if use_desktop:
            from dropminer.desktop.desktop_app import run_desktop

            # Sistem başlangıcındaki kayıt `--tray` ile çalışır
            run_desktop(start_minimized=env.start_tray, **tray_options)
        else:
            if open_browser and server.started and not env.start_tray:
                webbrowser.open(local_url)
            from dropminer.desktop.tray import run_tray

            run_tray(**tray_options)
    finally:
        server.should_exit = True
        server_thread.join(timeout=8.0)
        if lock is not None:
            lock.release()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
