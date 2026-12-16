"""PyQt6 masaüstü yardımcıları ve PyInstaller uyumlu alt süreç komutu oluşturucu."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path


def has_gui_display() -> bool:
    if sys.platform in ("win32", "darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def has_webengine() -> bool:
    return (
        has_gui_display()
        and importlib.util.find_spec("PyQt6") is not None
        and importlib.util.find_spec("PyQt6.QtWebEngineWidgets") is not None
    )


def build_helper_cmd(kind: str, extra_args: list[str]) -> list[str]:
    """
    Normal Python ve PyInstaller frozen (.exe) modlarında masaüstü yardımcı
    süreçlerini (login_window / kick_browser_worker) başlatmak için komut üretir.
    """
    if getattr(sys, "frozen", False):
        flag = "--_internal-login" if kind == "login" else "--_internal-kick-worker"
        return [sys.executable, flag, *extra_args]
    script_name = "login_window.py" if kind == "login" else "kick_browser_worker.py"
    script_path = Path(__file__).resolve().parent / script_name
    return [sys.executable, str(script_path), *extra_args]


def subprocess_kwargs() -> dict[str, int]:
    """Windows'ta arka plan alt süreçlerinin siyah konsol penceresi açmasını engeller."""
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
