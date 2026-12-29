from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from functools import partial
from html import escape
from typing import Any

import httpx

from .telegram_bot import TelegramError, call_telegram


class NotifyError(Exception):
    """Bir bildirim kanalına gönderilemedi; metni panelde gösterilir."""


class Notifier:
    """Masaüstü (sistem tepsisi), Discord, Telegram, ntfy ve genel JSON webhook bildirimleri gönderir."""

    def __init__(self, desktop_callback: Callable[[str, str], None] | None = None) -> None:
        self._desktop_callback = desktop_callback

    def set_desktop_callback(self, callback: Callable[[str, str], None] | None) -> None:
        self._desktop_callback = callback

    async def notify(
        self,
        *,
        title: str,
        message: str,
        event: str = "info",
        color: int = 0x53FC18,
        webhook_url: str = "",
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        ntfy_url: str = "",
        ntfy_token: str = "",
        json_webhook_url: str = "",
        url: str | None = None,
        desktop_enabled: bool = True,
        proxy_url: str = "",
    ) -> tuple[bool, str | None]:
        if desktop_enabled and self._desktop_callback is not None:
            try:
                self._desktop_callback(title, message.replace("**", ""))
            except Exception:
                pass

        link = url if url and url.startswith(("https://", "http://")) else None
        plain = message.replace("**", "")
        jobs: list[Callable[[httpx.AsyncClient], Awaitable[None]]] = []
        if hook := webhook_url.strip():
            jobs.append(partial(self._discord, hook=hook, title=title, message=message, color=color, link=link))
        if (token := telegram_bot_token.strip()) and (chat := telegram_chat_id.strip()):
            jobs.append(partial(self._telegram, token=token, chat=chat, title=title, message=message, link=link))
        if topic_url := ntfy_url.strip().rstrip("/"):
            jobs.append(
                partial(self._ntfy, topic_url=topic_url, token=ntfy_token.strip(), title=title, plain=plain, link=link)
            )
        if hook := json_webhook_url.strip():
            body = {
                "app": "streamdropminer",
                "event": event,
                "title": title,
                "message": plain,
                "url": link,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            jobs.append(partial(self._post, label="Webhook", target=hook, payload=body))
        if not jobs:
            return True, None

        try:
            client = httpx.AsyncClient(timeout=10.0, proxy=proxy_url.strip() or None)
        except (ImportError, ValueError) as exc:
            return False, f"Proxy kullanılamıyor: {exc}"
        async with client:
            # Kanallar birbirini beklemez; biri yanıt vermiyorsa diğerleri gecikmez
            results = await asyncio.gather(*(job(client) for job in jobs), return_exceptions=True)
        errors = [str(r) for r in results if isinstance(r, Exception)]
        return (False, " | ".join(errors)) if errors else (True, None)

    @staticmethod
    async def _post(
        client: httpx.AsyncClient, label: str, target: str, payload: dict[str, Any], headers: dict[str, str] | None = None
    ) -> None:
        if not target.startswith(("https://", "http://")):
            raise NotifyError(f"{label}: adres https:// ile başlamalı.")
        try:
            resp = await client.post(target, json=payload, headers=headers)
        except Exception as exc:
            raise NotifyError(f"{label}: {exc or type(exc).__name__}") from None
        if resp.status_code >= 300:
            raise NotifyError(f"{label} HTTP {resp.status_code}")

    async def _discord(
        self, client: httpx.AsyncClient, hook: str, title: str, message: str, color: int, link: str | None
    ) -> None:
        if not hook.startswith(("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")):
            raise NotifyError("Geçersiz Discord webhook adresi.")
        embed: dict[str, Any] = {"title": title, "description": message, "color": color}
        if link:
            embed["url"] = link
        await self._post(client, "Discord", hook, {"username": "streamdropminer", "embeds": [embed]})

    @staticmethod
    async def _telegram(
        client: httpx.AsyncClient, token: str, chat: str, title: str, message: str, link: str | None
    ) -> None:
        body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(message)).replace("**", "")
        lines = [f"<b>{escape(title)}</b>", "", body]
        if link:
            lines += ["", escape(link)]
        payload = {
            "chat_id": chat,
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        try:
            await call_telegram(client, token, "sendMessage", payload)
        except TelegramError:
            raise
        except Exception as exc:  # hata metni, içinde bot belirteci olan adresi taşıyabilir
            raise NotifyError(f"Telegram: {type(exc).__name__}") from None

    async def _ntfy(
        self, client: httpx.AsyncClient, topic_url: str, token: str, title: str, plain: str, link: str | None
    ) -> None:
        # Başlık Türkçe karakter içerebildiği için HTTP başlığı yerine ntfy'nin JSON biçimi kullanılır
        server, _, topic = topic_url.rpartition("/")
        if server.count("/") < 2 or not topic:
            raise NotifyError("ntfy: adres https://ntfy.sh/konu-adi biçiminde olmalı.")
        body = {"topic": topic, "title": title, "message": plain, **({"click": link} if link else {})}
        headers = {"Authorization": f"Bearer {token}"} if token else None
        await self._post(client, "ntfy", server, body, headers)
