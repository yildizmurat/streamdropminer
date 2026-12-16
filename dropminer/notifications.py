from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx


class Notifier:
    """Masaüstü (sistem tepsisi), Discord webhook ve isteğe bağlı Telegram Bot bildirimleri gönderir."""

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
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        url: str | None = None,
        desktop_enabled: bool = True,
        proxy_url: str = "",
    ) -> tuple[bool, str | None]:
        if desktop_enabled and self._desktop_callback is not None:
            try:
                self._desktop_callback(title, message.replace("**", ""))
            except Exception:
                pass

        errors: list[str] = []
        proxy = proxy_url.strip() or None
        client_kwargs: dict[str, Any] = {"timeout": 10.0}
        if proxy:
            client_kwargs["proxy"] = proxy

        wh = webhook_url.strip()
        if wh:
            if not (wh.startswith("https://discord.com/api/webhooks/") or wh.startswith("https://discordapp.com/api/webhooks/")):
                errors.append("Geçersiz Discord webhook adresi.")
            else:
                embed: dict[str, Any] = {
                    "title": title,
                    "description": message,
                    "color": color,
                }
                if url and url.startswith(("https://", "http://")):
                    embed["url"] = url
                payload: dict[str, Any] = {
                    "username": "streamdropminer",
                    "embeds": [embed],
                }
                try:
                    async with httpx.AsyncClient(**client_kwargs) as client:
                        resp = await client.post(wh, json=payload)
                        if resp.status_code not in (200, 204):
                            errors.append(f"Discord HTTP {resp.status_code}")
                except Exception as exc:
                    errors.append(f"Discord: {exc}")

        tg_tok = telegram_bot_token.strip()
        tg_chat = telegram_chat_id.strip()
        if tg_tok and tg_chat:
            text_lines = [title, "", message.replace("**", "")]
            if url and url.startswith(("https://", "http://")):
                text_lines.extend(["", url])
            tg_payload = {
                "chat_id": tg_chat,
                "text": "\n".join(text_lines),
                "disable_web_page_preview": True,
            }
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.post(f"https://api.telegram.org/bot{tg_tok}/sendMessage", json=tg_payload)
                    if resp.status_code != 200:
                        errors.append(f"Telegram HTTP {resp.status_code}")
            except Exception as exc:
                errors.append(f"Telegram: {exc}")

        if errors:
            return False, " | ".join(errors)
        return True, None
