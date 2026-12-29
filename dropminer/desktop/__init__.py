"""PyQt6 masaüstü yardımcıları ve PyInstaller uyumlu alt süreç komutu oluşturucu."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

HELPER_PROXY_ENV = "SDM_HELPER_PROXY"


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
    module = "login_window" if kind == "login" else "kick_browser_worker"
    return [sys.executable, "-m", f"dropminer.desktop.{module}", *extra_args]


async def open_helper(kind: str, extra_args: list[str], *, proxy_url: str = "", **pipes: Any) -> asyncio.subprocess.Process:
    """Yardımcı pencereyi başlatır. Proxy adresi parola içerebildiği için komut satırında değil ortamda taşınır."""
    return await asyncio.create_subprocess_exec(
        *build_helper_cmd(kind, extra_args),
        cwd=None if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2],
        env={**os.environ, HELPER_PROXY_ENV: proxy_url.strip()},
        **pipes,
        **subprocess_kwargs(),
    )


def use_helper_proxy() -> None:
    """Yardımcı pencerede: gömülü tarayıcı da programın proxy'sini kullansın."""
    parts = urlsplit(os.environ.get(HELPER_PROXY_ENV, ""))
    if not parts.hostname:
        return
    from PyQt6.QtNetwork import QNetworkProxy

    socks = parts.scheme.lower().startswith("socks")
    QNetworkProxy.setApplicationProxy(
        QNetworkProxy(
            QNetworkProxy.ProxyType.Socks5Proxy if socks else QNetworkProxy.ProxyType.HttpProxy,
            parts.hostname,
            parts.port or (1080 if socks else 80),
            unquote(parts.username or ""),
            unquote(parts.password or ""),
        )
    )


def subprocess_kwargs() -> dict[str, int]:
    """Windows'ta arka plan alt süreçlerinin siyah konsol penceresi açmasını engeller."""
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
