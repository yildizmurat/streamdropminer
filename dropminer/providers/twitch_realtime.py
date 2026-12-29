"""Twitch PubSub gerçek zamanlı olay istemcisi.

Bağlantı havuzu, konu (topic) dağıtımı ve PING/PONG akışı TwitchDropsMiner
projesindeki yaklaşımı izler (https://github.com/DevilXD/TwitchDropsMiner):

    MIT License — Copyright (c) 2024 DevilXD

Lisans metninin tamamı: THIRD_PARTY_NOTICES.md
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import string
import time
from collections.abc import Callable, Iterable
from typing import Any

import websockets

from .base import backoff_seconds

PUBSUB_URL = "wss://pubsub-edge.twitch.tv/v1"
PING_INTERVAL = 180.0
PONG_TIMEOUT = 10.0
MAX_SOCKETS = 8
TOPICS_PER_SOCKET = 50
LISTEN_CHUNK = 20
RECONNECT_BASE = 2.0
RECONNECT_MAX = 180.0
_RECV_TIMEOUT = 1.0
_NONCE_CHARS = string.ascii_letters + string.digits

MessageFn = Callable[[str, str, dict[str, Any]], None]  # (konu adı, hedef kimliği, mesaj)


def make_nonce(length: int = 30) -> str:
    return "".join(secrets.choice(_NONCE_CHARS) for _ in range(length))


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class _Socket:
    """En fazla 50 konu dinleyen tek bir PubSub bağlantısı."""

    def __init__(self, owner: TwitchRealtime, index: int) -> None:
        self._owner = owner
        self.index = index
        self.topics: set[str] = set()
        self.connected = False
        self._submitted: set[str] = set()
        self._pending: dict[str, list[str]] = {}  # nonce -> LISTEN ile gönderilen konular
        self._solo: set[str] = set()  # toplu istekte reddedildiği için tek tek denenecek konular
        self._changed = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._next_ping = 0.0
        self._pong_deadline = 0.0

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"twitch-pubsub-{self.index}")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.connected = False

    def set_topics(self, topics: set[str]) -> None:
        if topics != self.topics:
            self.topics = topics
            self._changed.set()

    async def _run(self) -> None:
        failures = 0
        while True:
            opened_at = 0.0
            try:
                async with websockets.connect(
                    self._owner.url,
                    ping_interval=None,  # Twitch kendi JSON PING/PONG akışını bekler
                    open_timeout=15,
                    close_timeout=3,
                    proxy=self._owner.proxy or True,
                ) as ws:
                    opened_at = time.monotonic()
                    self.connected = True
                    self._submitted.clear()
                    self._pending.clear()
                    self._changed.set()
                    self._next_ping = 0.0
                    self._pong_deadline = float("inf")
                    self._owner.notify_status()
                    await self._serve(ws)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._owner.log("DEBUG", f"PubSub[{self.index}] bağlantısı koptu: {str(exc) or type(exc).__name__}")
            finally:
                was_connected, self.connected = self.connected, False
                if was_connected:
                    self._owner.notify_status()
            # Uzun süre ayakta kalan bağlantı kopunca bekleme baştan başlar
            stable = opened_at > 0 and (time.monotonic() - opened_at) > 60
            failures = 1 if stable else failures + 1
            await asyncio.sleep(backoff_seconds(failures, RECONNECT_BASE, RECONNECT_MAX))

    async def _serve(self, ws: Any) -> None:
        while True:
            now = time.monotonic()
            if now >= self._next_ping:
                self._next_ping = now + PING_INTERVAL
                self._pong_deadline = now + PONG_TIMEOUT
                self._changed.set()  # Geçici sunucu hatası alan konular da bu arada yeniden denenir
                await self._send(ws, {"type": "PING"})
            elif now >= self._pong_deadline:
                raise ConnectionError("PONG yanıtı gelmedi")
            await self._sync_topics(ws)
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=_RECV_TIMEOUT)
            except asyncio.TimeoutError:
                continue
            self._owner.count_received(raw)
            if not self._handle(raw):
                return

    async def _sync_topics(self, ws: Any) -> None:
        if not self._changed.is_set():
            return
        self._changed.clear()
        wanted = self.topics - self._owner.rejected_topics
        removed, added = self._submitted - wanted, wanted - self._submitted
        solo = added & self._solo
        batches = [("UNLISTEN", part) for part in _chunks(sorted(removed), LISTEN_CHUNK)]
        batches += [("LISTEN", part) for part in _chunks(sorted(added - solo), LISTEN_CHUNK)]
        batches += [("LISTEN", [topic]) for topic in sorted(solo)]
        self._submitted = wanted
        for kind, part in batches:
            nonce = make_nonce()
            if kind == "LISTEN":
                self._pending[nonce] = part
            await self._send(
                ws,
                {"type": kind, "nonce": nonce, "data": {"topics": part, "auth_token": self._owner.access_token()}},
            )

    async def _send(self, ws: Any, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, separators=(",", ":"))
        await ws.send(raw)
        self._owner.count_sent(raw)

    def _handle(self, raw: str | bytes) -> bool:
        """Gelen mesajı işler; yeniden bağlanmak gerekiyorsa False döner."""
        try:
            message = json.loads(raw)
        except ValueError:
            return True
        if not isinstance(message, dict):
            return True
        kind = message.get("type")
        if kind == "MESSAGE":
            self._owner.dispatch(message.get("data") or {})
        elif kind == "PONG":
            self._pong_deadline = float("inf")
        elif kind == "RESPONSE":
            topics = self._pending.pop(str(message.get("nonce") or ""), [])
            if message.get("error"):
                self._on_listen_error(str(message["error"]), topics)
        elif kind == "RECONNECT":
            return False
        return True

    def _on_listen_error(self, error: str, topics: list[str]) -> None:
        self._submitted -= set(topics)
        if error == "ERR_SERVER":
            return
        if len(topics) > 1:
            # Toplu istekte hangi konunun reddedildiği belli olmaz; tek tek yeniden dene
            self._solo.update(topics)
            self._changed.set()
            return
        self._owner.reject(topics, error)


class TwitchRealtime:
    """İstenen konuları bağlantılara dağıtır ve gelen olayları tek bir geri çağrıma iletir."""

    def __init__(
        self,
        *,
        token_getter: Callable[[], str],
        on_message: MessageFn,
        log: Callable[[str, str], None],
        on_status: Callable[[], None] | None = None,
        on_traffic: Callable[[int, int], None] | None = None,
        url: str = "",
        proxy: str = "",
    ) -> None:
        self.access_token = token_getter
        self.log = log
        self.url = url or PUBSUB_URL
        self.proxy = proxy
        self.rejected_topics: set[str] = set()
        self._on_message = on_message
        self._on_status = on_status
        self._on_traffic = on_traffic
        self._sockets: list[_Socket] = []
        self._topics: set[str] = set()
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    @property
    def connected(self) -> bool:
        """Kullanıcı konularını taşıyan ilk bağlantı ayakta mı?"""
        return bool(self._sockets) and self._sockets[0].connected

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "sockets": sum(1 for s in self._sockets if s.connected),
            "sockets_total": len(self._sockets),
            "topics": len(self._topics - self.rejected_topics),
        }

    def is_listening(self, topic: str) -> bool:
        return self.connected and topic in self._topics and topic not in self.rejected_topics

    def start(self) -> None:
        self._running = True
        for sock in self._sockets:
            sock.start()

    async def stop(self) -> None:
        self._running = False
        sockets, self._sockets = self._sockets, []
        self._topics = set()
        self.rejected_topics.clear()
        await asyncio.gather(*(s.stop() for s in sockets))
        self.notify_status()

    async def set_topics(self, topics: Iterable[str]) -> None:
        """Dinlenecek konuların tamamını verir; sıradaki ilk konular ilk bağlantıya yerleşir."""
        wanted = list(dict.fromkeys(topics))[: MAX_SOCKETS * TOPICS_PER_SOCKET]
        self._topics = set(wanted)

        # Yerinde kalan konular oynatılmaz; böylece her güncellemede yeniden abone olunmaz
        kept = [sock.topics & self._topics for sock in self._sockets]
        placed: set[str] = set().union(*kept) if kept else set()
        fresh = [t for t in wanted if t not in placed]
        needed = max(1, -(-len(wanted) // TOPICS_PER_SOCKET)) if wanted else 0

        # Artık gerekmeyen son bağlantıların konularını öndekilere taşı
        surplus: list[_Socket] = []
        while len(self._sockets) > needed:
            surplus.append(self._sockets.pop())
            fresh.extend(sorted(kept.pop()))
        while len(self._sockets) < needed:
            self._sockets.append(_Socket(self, len(self._sockets)))
            kept.append(set())
        for sock, topics_set in zip(self._sockets, kept):
            room = TOPICS_PER_SOCKET - len(topics_set)
            topics_set.update(fresh[:room])
            del fresh[:room]
            sock.set_topics(topics_set)
            if self._running:
                sock.start()
        if surplus:
            await asyncio.gather(*(s.stop() for s in surplus))
        self.notify_status()

    def notify_status(self) -> None:
        if self._on_status is not None:
            self._on_status()

    def count_sent(self, raw: str) -> None:
        if self._on_traffic is not None:
            self._on_traffic(len(raw.encode("utf-8")), 0)

    def count_received(self, raw: str | bytes) -> None:
        if self._on_traffic is not None:
            self._on_traffic(0, len(raw if isinstance(raw, bytes) else raw.encode("utf-8")))

    def dispatch(self, data: dict[str, Any]) -> None:
        topic = str(data.get("topic") or "")
        name, _, target = topic.partition(".")
        try:
            message = json.loads(data.get("message") or "")
        except (TypeError, ValueError):
            return
        if not isinstance(message, dict):
            return
        try:
            self._on_message(name, target, message)
        except Exception as exc:  # Tek bir bozuk mesaj bağlantıyı düşürmemeli
            self.log("DEBUG", f"PubSub mesajı işlenemedi ({name}): {exc}")

    def reject(self, topics: list[str], error: str) -> None:
        for topic in topics:
            if topic in self.rejected_topics:
                continue
            self.rejected_topics.add(topic)
            self.log("WARNING", f"Twitch canlı bildirimi reddetti ({topic.partition('.')[0]}: {error}); yoklama kullanılacak.")
        self.notify_status()
