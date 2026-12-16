"""
Windows (.exe) ve Linux için PyInstaller masaüstü paketi oluşturur.
Kullanım:
  python build/build_desktop.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    sep = ";" if sys.platform == "win32" else ":"
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--workpath",
        str(ROOT / "pyinstaller_build"),
        "--name",
        "StreamDropMiner",
        "--add-data",
        f"{ROOT / 'dropminer' / 'web' / 'static'}{sep}dropminer/web/static",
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
        "uvicorn.lifespan.on",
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
    ]
    ico = ROOT / "assets" / "icon.ico"
    if sys.platform == "win32" and ico.exists():
        cmd += ["--icon", str(ico)]

    cmd.append(str(ROOT / "main.py"))
    print("Calistiriliyor:", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(ROOT), env=os.environ.copy())


if __name__ == "__main__":
    raise SystemExit(main())
