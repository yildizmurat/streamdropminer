"""
Windows (.exe) ve Linux için PyInstaller paketi oluşturur.
Kullanım:
  python build/build_desktop.py             # Masaüstü sürümü (PyQt6-WebEngine dahil)
  python build/build_desktop.py --headless  # Ekransız hafif sürüm (Raspberry Pi / sunucu)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="streamdropminer PyInstaller derleyicisi")
    parser.add_argument("--headless", action="store_true", help="PyQt6 olmadan hafif headless sürüm derle")
    parser.add_argument("--dist-dir", default=None, help="Özel dist çıktı klasörü")
    args = parser.parse_args()

    sep = ";" if sys.platform == "win32" else ":"
    dist_base = Path(args.dist_dir) if args.dist_dir else (ROOT / "dist")
    work_base = ROOT / "pyinstaller_build" / ("headless" if args.headless else "desktop")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--distpath",
        str(dist_base),
        "--workpath",
        str(work_base),
        "--name",
        "streamdropminer",
        "--collect-data",
        "certifi",
        "--collect-data",
        "tzdata",
        "--add-data",
        f"{ROOT / 'dropminer' / 'web' / 'static'}{sep}dropminer/web/static",
        "--add-data",
        f"{ROOT / 'THIRD_PARTY_NOTICES.md'}{sep}.",
        "--add-data",
        f"{ROOT / 'assets'}{sep}assets",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.websockets_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "websockets",
    ]

    if args.headless:
        cmd += [
            "--console",
            "--exclude-module",
            "PyQt6",
            "--exclude-module",
            "PyQt6.QtCore",
            "--exclude-module",
            "PyQt6.QtGui",
            "--exclude-module",
            "PyQt6.QtWidgets",
            "--exclude-module",
            "PyQt6.QtWebEngineCore",
            "--exclude-module",
            "PyQt6.QtWebEngineWidgets",
            "--exclude-module",
            "PIL",
            "--exclude-module",
            "matplotlib",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "pandas",
        ]
    else:
        if sys.platform == "win32":
            cmd.append("--windowed")
        cmd += [
            "--hidden-import",
            "dropminer.desktop.desktop_app",
            "--hidden-import",
            "dropminer.desktop.tray",
            "--hidden-import",
            "dropminer.desktop.login_window",
            "--hidden-import",
            "dropminer.desktop.kick_browser_worker",
            "--hidden-import",
            "PyQt6.QtWebEngineWidgets",
            "--hidden-import",
            "PyQt6.QtWebEngineCore",
            "--exclude-module",
            "matplotlib",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "pandas",
            "--exclude-module",
            "tkinter",
        ]

    ico = ROOT / "assets" / "icon.ico"
    if sys.platform == "win32" and ico.exists():
        cmd += ["--icon", str(ico)]

    cmd.append(str(ROOT / "main.py"))
    print("Calistiriliyor:", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=str(ROOT), env=os.environ.copy())
    if rc != 0:
        return rc

    out_dir = dist_base / "streamdropminer"
    for extra in (".env.example", "README.md"):
        src = ROOT / extra
        if src.exists() and out_dir.exists():
            shutil.copy2(src, out_dir / extra)
    if args.headless and (ROOT / "deploy" / "streamdropminer.service").exists():
        shutil.copy2(ROOT / "deploy" / "streamdropminer.service", out_dir / "streamdropminer.service")
    elif not args.headless and sys.platform.startswith("linux"):
        if (ROOT / "deploy" / "streamdropminer.desktop").exists():
            shutil.copy2(ROOT / "deploy" / "streamdropminer.desktop", out_dir / "streamdropminer.desktop")
        if (ROOT / "assets" / "icon.png").exists():
            shutil.copy2(ROOT / "assets" / "icon.png", out_dir / "icon.png")

    print(f"Derleme tamamlandi: {out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
