from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from dropminer import APP_NAME, __version__
from dropminer.autostart import InstanceLock
from dropminer.engine import MinerEngine
from dropminer.env_config import load_runtime_env
from dropminer.storage import DATA_DIR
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


def _build_tooltip(engine: MinerEngine) -> str:
    snap = engine.get_state_snapshot()
    parts: list[str] = []
    for p in snap["platforms"].values():
        ws = p.get("watch_session")
        if ws:
            parts.append(f"{p['display_name']}: {ws['channel']['display_name']}")
        elif p.get("running"):
            parts.append(f"{p['display_name']}: Bekleniyor")
    if not parts:
        return f"{APP_NAME} — Hazır"
    used_kb = snap["bandwidth"]["total"]["total_bytes"] / 1024.0
    used_str = f"{used_kb:.0f} KB" if used_kb < 1024 else f"{used_kb / 1024:.1f} MB"
    return f"{APP_NAME} ({used_str})\n" + " | ".join(parts)


def _compute_tray_state(engine: MinerEngine) -> str:
    snap = engine.get_state_snapshot()
    states = [p.get("state") for p in snap["platforms"].values()]
    if any(s in ("error", "auth_required") for s in states):
        return "error"
    if any(s == "watching" for s in states):
        return "active"
    if any(s in ("fetching", "authenticating", "claiming") for s in states):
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
    parser.add_argument("--no-browser", action="store_true", help="Açılışta web tarayıcısını otomatik açma")
    parser.add_argument("--no-tray", action="store_true", help="Sistem tepsisi ikonunu devre dışı bırak")
    args = parser.parse_args()

    env = load_runtime_env(args.env_file)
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
        if not env.web_password:
            print("UYARI: SDM_WEB_PASSWORD ayarlı değil! Uzaktan erişimde .env dosyasına şifre ekleyin.", flush=True)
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

    try:
        if use_desktop:
            from dropminer.desktop.desktop_app import run_desktop

            run_desktop(
                url=local_url,
                loop=loop_holder["loop"],
                on_start_all=engine.start_all,
                on_stop_all=engine.stop_all,
                on_quit=_request_shutdown,
                get_tooltip=lambda: _build_tooltip(engine),
                register_notifier=engine.notifier.set_desktop_callback,
                get_state=lambda: _compute_tray_state(engine),
                start_minimized=bool(env.start_tray or engine.config.autostart_tray),
            )
        else:
            if open_browser and server.started and not env.start_tray:
                webbrowser.open(local_url)
            from dropminer.desktop.tray import run_tray

            run_tray(
                url=local_url,
                loop=loop_holder["loop"],
                on_start_all=engine.start_all,
                on_stop_all=engine.stop_all,
                on_quit=_request_shutdown,
                get_tooltip=lambda: _build_tooltip(engine),
                register_notifier=engine.notifier.set_desktop_callback,
                get_state=lambda: _compute_tray_state(engine),
            )
    finally:
        server.should_exit = True
        server_thread.join(timeout=8.0)
        if lock is not None:
            lock.release()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
