from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx


class Notifier:
    """Discord webhook ve masaüstü bildirimleri gönderir."""

    def __init__(self, desktop_callback: Callable[[str, str], None] | None = None) -> None:
        self._desktop_callback = desktop_callback

    def set_desktop_callback(self, callback: Callable[[str, str], None] | None) -> None:
        self._desktop_callback = callback

    async def notify(
        self,
        *,
        title: str,
        message: str,
        color: int = 0x53FC18,
        webhook_url: str = "",
        desktop_enabled: bool = True,
    ) -> tuple[bool, str | None]:
        if desktop_enabled and self._desktop_callback is not None:
            try:
                self._desktop_callback(title, message)
            except Exception:
                pass

        url = webhook_url.strip()
        if not url:
            return True, None
        if not (url.startswith("https://discord.com/api/webhooks/") or url.startswith("https://discordapp.com/api/webhooks/")):
            return False, "Geçersiz Discord webhook adresi."

        payload: dict[str, Any] = {
            "username": "streamdropminer",
            "embeds": [
                {
                    "title": title,
                    "description": message,
                    "color": color,
                }
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code in (200, 204):
                    return True, None
                return False, f"Discord HTTP {resp.status_code}"
        except Exception as exc:
            return False, str(exc)
