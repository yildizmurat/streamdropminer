"""Telegram botu: durumu gösterir ve izinli kişilerin özel sohbetinden gelen komutlarla programı yönetir.

Bot, Telegram'a kendisi bağlanır (uzun yoklama); dışarıya port açmak veya webhook kurmak gerekmez.
Komutlar yalnızca botun sahibinden (`telegram_chat_id`; panelde üretilen tek kullanımlık kodla bağlanır) ve
`telegram_allowed_users` listesindeki kişilerden kabul edilir. Başka hiç kimseye yanıt verilmez; yazdıkları
yalnızca panelde izin bekleyenler arasında görünür. Bot gruplarda ve kanallarda çalışmaz, eklendiği anda ayrılır.

Panel, tünel açıkken Telegram'ın içinde mini uygulama olarak da açılır; buraya yalnızca botun sahibi girebilir.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Awaitable, Coroutine
from datetime import datetime, timedelta, timezone
from html import escape
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl

import httpx

from .models import game_key, iso_now, parse_iso, plain_name
from .providers.base import ProviderError

if TYPE_CHECKING:
    from .engine import MinerEngine

_API = "https://api.telegram.org"
_TOKEN_RE = re.compile(r"\d+:[\w-]+", re.ASCII)
_COMMAND_RE = re.compile(r"/?(\w+)(?:@\w+)?(?:\s+(.*))?", re.DOTALL)
_PLAIN_LETTERS = str.maketrans("çğıöşü", "cgiosu")  # `/başlat` da `/baslat` gibi çalışır
_POLL_SECONDS = 50
_PAIR_MINUTES = 10
_STALE_SECONDS = 300  # program kapalıyken gönderilmiş eski komutlar çalıştırılmaz
_MAX_TEXT = 3900
_MAX_CALLBACK_BYTES = 64
_MAX_REQUESTS = 10  # panelde gösterilen, izin bekleyen kişi sayısı
_WEB_APP_SECONDS = 900  # mini uygulamanın imzası bu süre içinde kullanılmalı

# (İngilizce ad, Türkçe ad, İngilizce açıklama, Türkçe açıklama)
_COMMANDS = (
    ("status", "durum", "What is being watched", "Şu an ne izleniyor"),
    ("next", "siradakiler", "Campaigns lined up", "Sıradaki kampanyalar"),
    ("drops", "oduller", "Recently claimed drops", "Son alınan ödüller"),
    ("points", "puanlar", "Channel points", "Kanal puanları"),
    ("games", "oyunlar", "Your game list", "Oyun listeniz"),
    ("add", "ekle", "Add a game: /add Rust", "Oyun ekle: /ekle Rust"),
    ("remove", "cikar", "Remove a game: /remove Rust", "Oyun çıkar: /cikar Rust"),
    ("run", "baslat", "Start all accounts", "Tüm hesapları başlat"),
    ("stop", "durdur", "Stop all accounts", "Tüm hesapları durdur"),
    ("watching", "izleme", "Turn stream watching on or off", "Yayın izlemeyi aç veya kapat"),
    ("scan", "tara", "Scan campaigns now", "Kampanyaları şimdi tara"),
    ("panel", "panel", "Open the panel, tunnel address", "Paneli aç, tünel adresi"),
    ("check", "denetim", "Check the program for problems", "Programda hata denetimi yap"),
    ("help", "yardim", "Show commands", "Komutları göster"),
)
_ALIASES = {alias: row[0] for row in _COMMANDS for alias in row[:2]} | {"start": "help", "menu": "help", "tunnel": "panel", "tunel": "panel"}

_SWITCH = {"ac": True, "on": True, "kapat": False, "off": False}

Keyboard = list[list[dict[str, Any]]]
View = tuple[str, Keyboard]


class TelegramError(ProviderError):
    def __init__(self, message: str, code: int = 0, retry_after: float = 0.0) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


async def call_telegram(client: httpx.AsyncClient, token: str, method: str, payload: dict[str, Any] | None = None) -> Any:
    """Bot API çağrısı. Belirteç adresin içinde gittiği için hata metinlerinden silinir."""
    if not _TOKEN_RE.fullmatch(token):
        raise TelegramError("Bot belirteci geçersiz. BotFather'ın verdiği 123456:ABC… biçimindeki değeri girin.", 401)
    try:
        resp = await client.post(f"{_API}/bot{token}/{method}", json=payload or {})
    except httpx.HTTPError as exc:
        raise TelegramError(f"Telegram'a ulaşılamadı: {str(exc).replace(token, '***') or type(exc).__name__}") from None
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise TelegramError(f"Telegram HTTP {resp.status_code}", resp.status_code)
    if data.get("ok"):
        return data.get("result")
    if resp.status_code in (401, 404):
        raise TelegramError("Bot belirteci geçersiz veya iptal edilmiş.", resp.status_code)
    if resp.status_code == 409:
        raise TelegramError("Bu bot başka bir programda da kullanılıyor. Bu program için ayrı bir bot oluşturun.", 409)
    retry_after = float((data.get("parameters") or {}).get("retry_after") or 0)
    raise TelegramError(f"Telegram: {data.get('description') or resp.status_code}", resp.status_code, retry_after)


def web_app_user(init_data: str, token: str) -> str:
    """Mini uygulamanın gönderdiği veriyi botun anahtarıyla doğrular ve açan kişinin kimliğini döndürür.

    Veriyi yalnızca Telegram imzalayabilir; imza tutmazsa ya da eskiyse boş döner.
    """
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    given = fields.pop("hash", "")
    if not token or not given:
        return ""
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    signed = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    if not hmac.compare_digest(hmac.new(secret, signed.encode(), hashlib.sha256).hexdigest().encode(), given.encode()):
        return ""
    try:
        age = time.time() - int(fields["auth_date"])
        user = json.loads(fields["user"])
        return str(int(user["id"])) if -60 <= age <= _WEB_APP_SECONDS and not user.get("is_bot") else ""
    except (KeyError, TypeError, ValueError, AttributeError):
        return ""


def _bar(current: int, required: int, width: int = 10) -> str:
    filled = min(width, width * current // required) if required > 0 else width
    return "▰" * filled + "▱" * (width - filled)


class TelegramBot:
    def __init__(self, engine: MinerEngine) -> None:
        self.engine = engine
        self.state = "off"  # off | connecting | connected | error
        self.username = ""
        self.error = ""
        self._task: asyncio.Task[None] | None = None
        self._listening: tuple[str, str] | None = None
        self._jobs: set[asyncio.Task[None]] = set()
        self._http: httpx.AsyncClient | None = None
        self._pairing: tuple[str, str, datetime] | None = None  # belirteç, kod, son geçerlilik anı
        self._ignored: set[str] = set()
        self._requests: dict[str, dict[str, str]] = {}  # bota yazan ama izni olmayan kişiler
        self._dismissed: set[str] = set()
        self._menus: set[tuple[str, str]] = set()  # komut menüsü gösterilen (belirteç, sohbet) çiftleri
        self._panel_button: tuple[str, str, str] | None = None  # yazı alanının yanındaki düğme: belirteç, sohbet, adres
        self._button_lock = asyncio.Lock()
        self.joins_groups = False  # BotFather'da gruplara eklenmeye izin verilmiş

    # --- Durum ---

    @property
    def _token(self) -> str:
        return self.engine.config.telegram_bot_token.strip()

    @property
    def _owner(self) -> str:
        """Botun sahibinin özel sohbeti; grup ve kanal kimlikleri yalnızca bildirim alır."""
        chat = self.engine.config.telegram_chat_id.strip()
        return chat if chat.isascii() and chat.isdigit() else ""

    def _members(self) -> list[str]:
        """Şu an komut verebilen kişiler. Özel sohbetin kimliği, yazan kişinin kimliğiyle aynıdır."""
        cfg = self.engine.config
        return [chat for chat in dict.fromkeys([self._owner, *cfg.telegram_allowed_users]) if chat] if cfg.telegram_commands else []

    def _by(self, chat_id: str) -> str:
        """Günlükte sahibinden başka birinin isteğini adıyla gösterir."""
        name = self.engine.config.telegram_allowed_users.get(chat_id, "") if chat_id != self._owner else ""
        return f" ({name})" if name else ""

    def _active_pairing(self) -> tuple[str, datetime] | None:
        if self._pairing is None:
            return None
        token, code, until = self._pairing
        return (code, until) if token == self._token and datetime.now(timezone.utc) < until else None

    def _should_listen(self) -> bool:
        return bool(self._token) and (bool(self._members()) or self._active_pairing() is not None)

    def _set_state(self, state: str, error: str = "") -> None:
        if (state, error) != (self.state, self.error):
            self.state, self.error = state, error
            self.engine._schedule_state_broadcast()

    def snapshot(self) -> dict[str, Any]:
        pairing = self._active_pairing()
        return {
            "state": self.state,
            "username": self.username,
            "error": self.error,
            "joins_groups": self.joins_groups,
            "pairing": {
                "code": pairing[0],
                "url": f"https://t.me/{self.username}?start={pairing[0]}",
                "expires_at": pairing[1].isoformat(),
            } if pairing and self.username else None,
            "requests": list(self._requests.values()),
        }

    def web_app_owner(self, init_data: str) -> bool:
        """Mini uygulamayı botun sahibi mi açtı? İzinli kullanıcılar bota yazabilir ama panele giremez."""
        user_id = web_app_user(init_data, self._token)
        return bool(user_id) and self.engine.config.telegram_commands and user_id == self._owner

    def dismiss(self, user_id: str) -> None:
        """İzin bekleyen kişiyi listeden kaldırır; program kapanana dek yeniden gösterilmez."""
        if self._requests.pop(user_id, None):
            self._dismissed.add(user_id)
            self.engine._schedule_state_broadcast()

    def _note_stranger(self, sender: dict[str, Any]) -> None:
        user_id = str(sender["id"])
        # Doluyken eskiler silinmez: satırlar kayarsa panelde yanlış kişiye izin verilebilir
        if user_id in self._requests or user_id in self._dismissed or len(self._requests) >= _MAX_REQUESTS:
            return
        self._requests[user_id] = {
            "id": user_id,
            "name": plain_name(f"{sender.get('first_name') or ''} {sender.get('last_name') or ''}"),
            "username": plain_name(str(sender.get("username") or "")),
            "at": iso_now(),
        }
        self.engine._schedule_state_broadcast()

    # --- Yaşam döngüsü ---

    def _client(self) -> httpx.AsyncClient:
        proxy = self.engine.config.proxy_url.strip() or None
        return httpx.AsyncClient(proxy=proxy, timeout=httpx.Timeout(20.0, read=_POLL_SECONDS + 15.0))

    def sync(self) -> None:
        """Dinlemeyi güncel ayarlara göre başlatır, yeniler veya bırakır."""
        for user_id in self._members():
            self._requests.pop(user_id, None)
        wanted = (self._token, self.engine.config.proxy_url.strip()) if self._should_listen() else None
        alive = self._task is not None and not self._task.done()
        if wanted == self._listening and alive == (wanted is not None):
            if self.state == "connected":
                self._spawn(self._publish_commands())  # izinliler değişmiş olabilir
            return
        if self._task is not None:
            self._task.cancel()
        if self._listening and self._listening[0] != self._token:
            self.username = ""
            self._panel_button = None
        self._listening = wanted
        self._task = asyncio.create_task(self._listen(wanted[0]), name="telegram-bot") if wanted else None
        self._set_state("connecting" if wanted else "off")

    async def close(self) -> None:
        tasks = [t for t in (self._task, *self._jobs) if t is not None]
        self._task = self._listening = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.state, self.error = "off", ""

    async def start_pairing(self) -> dict[str, Any]:
        """Sohbeti bağlamak için tek kullanımlık kod üretir; kodu gönderen özel sohbet botun sahibi olur."""
        token = self._token
        if not token:
            raise TelegramError("Önce BotFather'dan aldığınız bot belirtecini girin.")
        async with self._client() as client:
            me = await call_telegram(client, token, "getMe")
        self.username = str(me.get("username") or "")
        self._pairing = (token, secrets.token_urlsafe(12), datetime.now(timezone.utc) + timedelta(minutes=_PAIR_MINUTES))
        self.sync()
        self.engine._schedule_state_broadcast()
        return self.snapshot()

    def announce_panel(self) -> None:
        """Uzaktan erişim açılınca ya da adresi değişince yeni adresi yalnızca sahibin özel sohbetine gönderir."""
        if not (self._token and self._owner and self.engine.config.telegram_commands):
            return

        async def send(token: str, chat_id: str) -> None:
            text, keyboard = self._panel()
            async with self._client() as client:
                await call_telegram(client, token, "sendMessage", self._payload(chat_id, text, keyboard))

        self._spawn(send(self._token, self._owner))

    def refresh_panel_button(self) -> None:
        """Tünel açılıp kapanınca yazı alanının yanındaki "Panel" düğmesini günceller."""
        if self.state == "connected":
            self._spawn(self._update_panel_button())

    @property
    def _panel_url(self) -> str:
        """Mini uygulamanın adresi. Telegram yalnızca https adresi açar."""
        remote = self.engine.remote
        ready = remote.state == "connected" and remote.url.startswith("https://") and self.engine.config.telegram_commands
        return f"{remote.url}/" if ready else ""

    async def _update_panel_button(self) -> None:
        async with self._button_lock:
            token, owner, url = self._token, self._owner, self._panel_url
            wanted = (token, owner, url) if token and owner else None
            shown = self._panel_button
            if wanted == shown:
                return
            if shown and shown[0] == token and shown[1] != owner:  # sahibi değişti; öncekinde düğme kalmasın
                with contextlib.suppress(TelegramError):
                    await self._call("setChatMenuButton", {"chat_id": int(shown[1]), "menu_button": {"type": "commands"}})
            if wanted:
                button = {"type": "web_app", "text": "Panel", "web_app": {"url": url}} if url else {"type": "commands"}
                await self._call("setChatMenuButton", {"chat_id": int(owner), "menu_button": button})
            self._panel_button = wanted

    async def _listen(self, token: str) -> None:
        client: httpx.AsyncClient | None = None
        try:
            async with self._client() as client:
                self._http = client
                await self._poll(client, token)
        except Exception as exc:  # örneğin geçersiz proxy adresi
            message = str(exc).replace(token, "***")
            self.engine.log("ERROR", "system", f"Telegram botu durdu: {message}")
            self._set_state("error", message)
        finally:
            if self._http is client:
                self._http = None

    async def _poll(self, client: httpx.AsyncClient, token: str) -> None:
        failures = 0
        while self._should_listen():
            try:
                if self.state != "connected":
                    me = await call_telegram(client, token, "getMe")
                    self.username = str(me.get("username") or "")
                    self.joins_groups = bool(me.get("can_join_groups"))
                updates = await call_telegram(client, token, "getUpdates", {
                    "offset": self._load_offset(token),
                    # İlk yoklama beklemez; başka bir kopya varsa hata hemen görülür
                    "timeout": _POLL_SECONDS if self.state == "connected" else 0,
                    "allowed_updates": ["message", "callback_query", "channel_post", "my_chat_member"],
                })
            except TelegramError as exc:
                failures += 1
                if exc.code in (401, 404):
                    self.engine.log("ERROR", "system", f"Telegram botu durdu: {exc}")
                    self._set_state("error", str(exc))
                    return
                if failures == 2:  # tek seferlik kopmalar kullanıcıya yansıtılmaz
                    self.engine.log("WARNING", "system", f"Telegram botu bekliyor: {exc}")
                if failures >= 2:
                    self._set_state("error", str(exc))
                await self._pause(exc.retry_after or min(300, 5 * 2 ** (failures - 1)))
                continue
            failures = 0
            if self.state != "connected":
                self.engine.log("INFO", "system", f"Telegram botu bağlandı (@{self.username}).")
                self._set_state("connected")
                await self._publish_commands()
            for update in updates or []:
                # Önce kaydedilir: program komutun ortasında kapanırsa komut açılışta yinelenmesin
                self.engine.store.save_json(
                    "telegram.json", {"bot": token.partition(":")[0], "offset": int(update["update_id"]) + 1}
                )
                try:
                    await self._handle(update)
                except Exception as exc:
                    self.engine.log("WARNING", "system", f"Telegram komutu işlenemedi: {str(exc).replace(token, '***')}")
        self._set_state("off")

    @staticmethod
    async def _pause(seconds: float) -> None:
        await asyncio.sleep(seconds)

    def _load_offset(self, token: str) -> int:
        saved = self.engine.store.load_json("telegram.json", {})
        return int(saved.get("offset") or 0) if saved.get("bot") == token.partition(":")[0] else 0

    async def _call(self, method: str, payload: dict[str, Any]) -> Any:
        if self._http is None:
            raise TelegramError("Telegram bağlantısı kapalı.")
        return await call_telegram(self._http, self._token, method, payload)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        async def run() -> None:
            try:
                await work
            except Exception as exc:
                self.engine.log("WARNING", "system", f"Telegram komutu tamamlanamadı: {exc}")

        task = asyncio.create_task(run())
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    # --- Gelen iletiler ---

    async def _leave(self, chat: dict[str, Any], membership: dict[str, Any] | None) -> None:
        """Bot grupta ya da kanalda durmaz: eklendiği anda veya ilk iletide ayrılır."""
        status = ((membership or {}).get("new_chat_member") or {}).get("status")
        if status in ("left", "kicked"):
            return  # zaten çıkmış
        if str(chat["id"]) == self.engine.config.telegram_chat_id.strip():
            return  # bildirimleri bu gruba göndermeyi kullanıcı seçmiş; komutlar burada yine çalışmaz
        self.engine.log("WARNING", "system", "Telegram botu bir gruba veya kanala eklendi; oradan ayrılıyor.")
        await self._call("leaveChat", {"chat_id": chat["id"]})

    async def _handle(self, update: dict[str, Any]) -> None:
        query, membership = update.get("callback_query"), update.get("my_chat_member")
        message = (query or update).get("message") or {}
        chat = (membership or message or update.get("channel_post") or {}).get("chat") or {}
        sender = (query or message).get("from") or {}
        if chat.get("type") in ("group", "supergroup", "channel"):
            await self._leave(chat, membership)
            return
        if chat.get("type") != "private" or sender.get("id") != chat.get("id") or sender.get("is_bot"):
            return
        chat_id = str(chat["id"])
        if query is None:
            if time.time() - float(message.get("date") or 0) > _STALE_SECONDS:
                return
            if await self._try_pair(chat_id, str(message.get("text") or "")):
                return
        if chat_id not in self._members():
            if self.engine.config.telegram_commands:
                self._note_stranger(sender)
            if chat_id not in self._ignored and len(self._ignored) < 50:
                self._ignored.add(chat_id)
                self.engine.log("WARNING", "system", "Telegram botuna izni olmayan biri yazdı, yok sayıldı.")
            return
        if query is not None:
            try:
                await self._call("answerCallbackQuery", {"callback_query_id": query["id"]})
            except TelegramError as exc:
                if exc.code == 400:
                    return  # düğmeye program kapalıyken basılmış
                raise
            await self._on_button(chat_id, int(message["message_id"]), str(query.get("data") or ""))
            return
        match = _COMMAND_RE.fullmatch(str(message.get("text") or "").strip())
        name = _ALIASES.get(match[1].lower().translate(_PLAIN_LETTERS), "") if match else ""
        await self._run_command(chat_id, name or "help", ((match[2] if match else "") or "").strip())

    async def _try_pair(self, chat_id: str, text: str) -> bool:
        pairing = self._active_pairing()
        command, _, code = text.strip().partition(" ")
        if pairing is None or command != "/start" or not secrets.compare_digest(code.strip().encode(), pairing[0].encode()):
            return False
        self._pairing = None
        self.engine.update_config({"telegram_chat_id": chat_id, "telegram_commands": True})
        self.engine.log("INFO", "system", "Telegram sohbeti bağlandı.")
        text, keyboard = self._help()
        await self._send(chat_id, f"✅ {self._t('Sohbet bağlandı. Bildirimler de buraya gelecek.', 'Chat connected. Alerts will arrive here too.')}\n\n{text}", keyboard)
        return True

    async def _run_command(self, chat_id: str, name: str, args: str) -> None:
        if name in ("run", "stop"):
            await self._send(chat_id, *await self._power(name, chat_id))
        elif name == "scan":
            self._spawn(self._scan(chat_id))
        elif name == "check":
            await self._check(chat_id)
        elif name in ("add", "remove"):
            await self._send(chat_id, *self._edit_games(name, args))
        elif name == "watching" and (choice := args.strip().lower().translate(_PLAIN_LETTERS)) in _SWITCH:
            await self._send(chat_id, *self._set_watching(_SWITCH[choice], chat_id))
        else:
            await self._send(chat_id, *self._view(name, chat_id))

    async def _on_button(self, chat_id: str, message_id: int, data: str) -> None:
        action, _, rest = data.partition("|")
        if action == "view":
            view = self._view(rest, chat_id)
        elif action in ("run", "stop"):
            view = await self._power(action, chat_id)
        elif action == "watching":
            view = self._set_watching(rest == "on", chat_id)
        elif action == "tunnel":
            view = self._restart_tunnel(chat_id)
        elif action == "scan":
            self._spawn(self._scan(chat_id))
            return
        elif action == "check":
            await self._check(chat_id)
            return
        elif action == "watch":
            key, _, campaign_id = rest.partition("|")
            view = await self._watch(key, campaign_id, chat_id)
        elif action == "auto":
            view = await self._guard(self.engine.clear_manual_watch(rest), self._t("Otomatik seçime dönüldü.", "Back to automatic selection."))
        else:
            return
        await self._send(chat_id, *view, message_id=message_id)

    @staticmethod
    def _payload(chat_id: str, text: str, keyboard: Keyboard) -> dict[str, Any]:
        return {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": {"inline_keyboard": keyboard},
        }

    def _panel_row(self, chat_id: str, keyboard: Keyboard) -> Keyboard:
        """Sahibine her iletinin altında paneli açan düğmeyi gösterir."""
        if chat_id != self._owner or not keyboard or any(b.get("callback_data") == "view|panel" for row in keyboard for b in row):
            return keyboard
        row: list[dict[str, Any]] = [{"text": self._t("🌐 Tünel", "🌐 Tunnel"), "callback_data": "view|panel"}]
        if url := self._panel_url:
            row.insert(0, {"text": self._t("🖥 Paneli aç", "🖥 Open panel"), "web_app": {"url": url}})
        return [*keyboard, row]

    async def _send(self, chat_id: str, text: str, keyboard: Keyboard, message_id: int | None = None) -> None:
        payload = self._payload(chat_id, text, self._panel_row(chat_id, keyboard))
        if message_id is None:
            await self._call("sendMessage", payload)
            return
        try:
            await self._call("editMessageText", {**payload, "message_id": message_id})
        except TelegramError as exc:
            if "not modified" not in str(exc):
                raise

    async def _publish_commands(self) -> None:
        """Komut menüsünü yalnızca izinli sohbetlerde gösterir, izni kaldırılanlardan siler."""
        token, turkish = self._token, self._turkish
        wanted = [(token, chat) for chat in self._members()]
        commands = [{"command": tr if turkish else en, "description": tr_text if turkish else en_text} for en, tr, en_text, tr_text in _COMMANDS]
        for menu in [m for m in self._menus if m[0] == token and m not in wanted]:
            self._menus.discard(menu)
            with contextlib.suppress(TelegramError):
                await self._call("deleteMyCommands", {"scope": {"type": "chat", "chat_id": menu[1]}})
        for menu in wanted:
            if menu in self._menus:
                continue
            with contextlib.suppress(TelegramError):  # menü kolaylıktır; komutlar onsuz da çalışır
                await self._call("setMyCommands", {"commands": commands, "scope": {"type": "chat", "chat_id": menu[1]}})
                self._menus.add(menu)
        with contextlib.suppress(TelegramError):
            await self._update_panel_button()

    # --- Yanıtlar ---

    @property
    def _turkish(self) -> bool:
        return self.engine.config.language == "tr"

    def _t(self, turkish: str, english: str) -> str:
        return turkish if self._turkish else english

    def _duration(self, minutes: int) -> str:
        days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
        units = self._t("g sa dk", "d h m").split()
        parts = [f"{value}{unit}" for value, unit in zip((days, hours, mins), units) if value]
        return " ".join(parts[:2]) or f"0{units[2]}"

    @staticmethod
    def _fit(lines: list[str]) -> str:
        """Telegram sınırını aşan yanıtı satır sınırından keser; HTML etiketleri satır içinde kapanır."""
        text = ""
        for line in lines:
            if len(text) + len(line) > _MAX_TEXT:
                return text + "…"
            text += line + "\n"
        return text.rstrip()

    def _view(self, name: str, chat_id: str) -> View:
        if name == "panel" and chat_id != self._owner:
            return self._t("Panel adresini yalnızca botun sahibi görebilir.", "Only the bot's owner can see the panel address."), self._nav("panel")
        views = {
            "status": self._status, "next": self._next, "drops": self._drops, "points": self._points, "games": self._games,
            "panel": self._panel, "watching": self._watching,
        }
        return views.get(name, self._help)()

    def _nav(self, current: str) -> Keyboard:
        buttons = [
            ("status", self._t("Durum", "Status")), ("next", self._t("Sıradakiler", "Up next")), ("drops", self._t("Ödüller", "Drops")),
            ("points", self._t("Puanlar", "Points")), ("games", self._t("Oyunlar", "Games")),
        ]
        row = [{"text": label, "callback_data": f"view|{name}"} for name, label in buttons if name != current]
        return [row[:2], row[2:]]

    def _help(self) -> View:
        turkish = self._turkish
        lines = [f"<b>{self._t('Komutlar', 'Commands')}</b>"]
        lines += [f"/{tr if turkish else en} · {escape(tr_text if turkish else en_text)}" for en, tr, en_text, tr_text in _COMMANDS]
        return self._fit(lines), [*self._nav("help"), [{"text": self._t("🩺 Hata denetimi", "🩺 Check for problems"), "callback_data": "check"}]]

    def _accounts(self) -> list[tuple[str, Any]]:
        return [(key, rt) for key, rt in self.engine._runtimes.items() if rt.status.enabled and (rt.status.account.authenticated or rt.status.attention)]

    @staticmethod
    def _title(rt: Any) -> str:
        user = rt.status.account.username
        return f"<b>{escape(rt.provider.display_name)}</b>" + (f" · {escape(user)}" if user else "")

    def _status(self) -> View:
        engine, lines, keyboard = self.engine, [], []
        progress = engine.get_live_progress()
        for key, rt in self._accounts():
            status, session = rt.status, rt.status.watch_session
            lines.append(self._title(rt))
            if status.attention:
                lines.append(f"⚠️ {escape(status.attention.message)}")
            elif session is None:
                lines.append(escape(status.status_message))
            elif session.purpose == "points":
                lines.append(f"▶️ {escape(session.channel.display_name)} · {self._t('kanal puanı için', 'for channel points')}")
            else:
                lines.append(f"▶️ {escape(session.game_name or '')} · {escape(session.channel.display_name)}")
                rewards = progress.get(key, {}).get("together", [])
                active = next((r for r in rewards if r["id"] == session.active_reward_id), None)
                if active:
                    done, need = active["current_minutes"] + active["extra_minutes"], active["required_minutes"]
                    lines.append(f"{escape(active['name'])}\n{_bar(done, need)} {done}/{need} · {self._duration(max(0, need - done))} {self._t('kaldı', 'left')}")
                    if len(rewards) > 1:
                        lines.append(self._t(f"+{len(rewards) - 1} ödül birlikte ilerliyor", f"+{len(rewards) - 1} more progressing together"))
                side = progress.get(key, {}).get("side")
                if side and status.side_channel:
                    reward = side["reward"]
                    lines.append(
                        f"➕ {escape(side['game_name'])} · {escape(status.side_channel.display_name)}\n"
                        f"{_bar(reward['current_minutes'], reward['required_minutes'])} {reward['current_minutes']}/{reward['required_minutes']}"
                    )
            if status.manual_campaign_id or status.manual_channel_login:
                keyboard.append([{"text": self._t(f"Otomatiğe dön ({rt.provider.display_name})", f"Back to automatic ({rt.provider.display_name})"), "callback_data": f"auto|{key}"}])
            lines.append("")
        if not lines:
            lines = [self._t("Bağlı hesap yok. Panelden hesap ekleyin.", "No account connected. Add one in the panel."), ""]
        today = engine._today()
        lines.append(self._t(
            f"Bugün: {today.drops_claimed} ödül · {self._duration(today.watch_seconds // 60)} izleme · {today.points_earned} puan",
            f"Today: {today.drops_claimed} drops · {self._duration(today.watch_seconds // 60)} watched · {today.points_earned} points",
        ))
        if not engine.config.watching_enabled:
            lines.insert(0, self._t("⏸ Yayın izleme kapalı, yalnızca bot ve panel çalışıyor.\n", "⏸ Stream watching is off, only the bot and the panel are running.\n"))
            return self._fit(lines), [[{"text": self._t("🔄 Yenile", "🔄 Refresh"), "callback_data": "view|status"}, self._watching_button()], *self._nav("status")]
        running = any(rt.status.running for rt in engine._runtimes.values())
        power = {"text": self._t("⏹ Durdur", "⏹ Stop"), "callback_data": "stop"} if running else {"text": self._t("▶️ Başlat", "▶️ Start"), "callback_data": "run"}
        refresh = {"text": self._t("🔄 Yenile", "🔄 Refresh"), "callback_data": "view|status"}
        return self._fit(lines), [[refresh, power], *keyboard, *self._nav("status")]

    def _next(self) -> View:
        engine, lines, keyboard = self.engine, [f"<b>{self._t('Sıradakiler', 'Up next')}</b>"], []
        now, number = datetime.now(timezone.utc), 0
        for key, rows in engine.get_up_next(limit=6).items():
            rt = engine._runtimes[key]
            session = rt.status.watch_session
            waiting = {c.id: c for c in rt.campaigns if session is None or c.id != session.campaign_id}
            rows = [row for row in rows if row["campaign_id"] in waiting][:5]
            if rows:
                lines += ["", self._title(rt)]
            for row in rows:
                camp = waiting[row["campaign_id"]]
                number += 1
                reward = next((r for r in camp.rewards if r.id == row["reward_id"]), None)
                ends = parse_iso(camp.ends_at)
                details = [escape(reward.name), f"{reward.required_minutes} {self._t('dk', 'min')}"] if reward else [escape(camp.name)]
                if ends:
                    left = self._duration(max(0, int((ends - now).total_seconds() // 60)))
                    details.append(self._t(f"{left} sonra bitiyor", f"ends in {left}"))
                lines.append(f"{number}. {escape(camp.game_name)}\n{' · '.join(details)}")
                data = f"watch|{key}|{camp.id}"
                if len(data.encode()) <= _MAX_CALLBACK_BYTES:
                    keyboard.append([{"text": f"▶️ {number}. {camp.game_name}"[:60], "callback_data": data}])
        if not number:
            lines += ["", self._t("Şu an sırada kampanya yok.", "No campaign is lined up right now.")]
        return self._fit(lines), [*keyboard[:10], *self._nav("next")]

    def _drops(self) -> View:
        engine = self.engine
        zone = engine._local_now().tzinfo
        lines = [f"<b>{self._t('Son alınan ödüller', 'Recently claimed drops')}</b> · {self._t('toplam', 'total')} {len(engine.claimed_history)}", ""]
        for rec in reversed(engine.claimed_history[-10:]):
            claimed = parse_iso(rec.claimed_at)
            when = f"{claimed.astimezone(zone):%d.%m %H:%M} · " if claimed else ""
            lines.append(f"{when}{escape(rec.game_name)}: {escape(rec.reward_name)}")
        if not engine.claimed_history:
            lines.append(self._t("Henüz ödül alınmadı.", "No drops claimed yet."))
        ready = [c for _, rt in self._accounts() for c in rt.campaigns if c.ready_count > 0]
        if ready:
            lines += ["", self._t("Alınmayı bekleyenler:", "Waiting to be claimed:")]
            for camp in ready[:5]:
                note = "" if camp.is_account_linked else self._t(" (oyun hesabı bağlı değil)", " (game account not linked)")
                lines.append(f"{escape(camp.game_name)} · {camp.ready_count}{note}")
        return self._fit(lines), self._nav("drops")

    def _points(self) -> View:
        data = self.engine.get_points()
        lines = [f"<b>{self._t('Kanal puanları', 'Channel points')}</b> · {self._t('bugün', 'today')} +{data['today']}"]
        for account in data["accounts"]:
            if not account["channels"]:
                continue
            lines += ["", self._title(self.engine._runtimes[account["platform"]])]
            for row in account["channels"][:10]:
                balance = "–" if row["balance"] is None else f"{row['balance']:,}".replace(",", "." if self._turkish else ",")
                lines.append(f"{escape(row['display_name'] or row['login'])}: {balance}")
        if len(lines) == 1:
            lines += ["", self._t("Henüz puan yok.", "No points yet.")]
        return self._fit(lines), self._nav("points")

    def _games(self, note: str = "") -> View:
        cfg = self.engine.config
        lines = [note, ""] if note else []
        lines.append(f"<b>{self._t('Oyun listeniz', 'Your game list')}</b>")
        lines += [f"{i}. {escape(name)}" for i, name in enumerate(cfg.priority_games, 1)] or [self._t("Liste boş.", "The list is empty.")]
        lines += ["", self._t("Yalnızca listedeki oyunlar izleniyor.", "Only listed games are watched.") if cfg.only_listed_games
                  else self._t("Listedekiler önce izlenir, sonra diğerleri.", "Listed games go first, then the others.")]
        lines.append(self._t("Değiştirmek için: /ekle Rust veya /cikar Rust", "To change it: /add Rust or /remove Rust"))
        return self._fit(lines), self._nav("games")

    def _panel(self, note: str = "") -> View:
        remote, title = self.engine.remote, f"<b>{self._t('Panel ve tünel', 'Panel and tunnel')}</b>"
        head = [note, "", title] if note else [title]
        refresh = {"text": self._t("🔄 Yenile", "🔄 Refresh"), "callback_data": "view|panel"}
        restart = {"text": self._t("♻️ Tüneli yeniden başlat", "♻️ Restart tunnel"), "callback_data": "tunnel|restart"}
        if remote.state == "connected":
            body = [f"🟢 {self._t('Açık', 'On')}", escape(remote.url), "",
                    self._t("Buradaki düğmeyle açarsanız şifre sorulmaz. Adresi tarayıcıda açarsanız panel şifreniz sorulur.",
                            "No password is asked when you open it with the button here. In a browser you will be asked for your panel password.")]
        elif self.engine.config.remote_access:
            body = [f"⚠️ {escape(remote.error)}" if remote.error else self._t(
                "⏳ Bağlanıyor… Adres bir dakika kadar sonra hazır olur; Yenile'ye dokunun.",
                "⏳ Connecting… The address is ready in about a minute; tap Refresh.")]
        else:
            return self._fit([*head, self._t("Uzaktan erişim kapalı. Panelde Ayarlar › Sistem bölümünden açabilirsiniz.",
                                             "Remote access is off. Turn it on in the panel under Settings › System.")]), [[refresh], *self._nav("panel")]
        open_row = [[{"text": self._t("🖥 Paneli aç", "🖥 Open panel"), "web_app": {"url": self._panel_url}}]] if self._panel_url else []
        return self._fit([*head, *body]), [*open_row, [refresh, restart], *self._nav("panel")]

    def _watching_button(self) -> dict[str, Any]:
        if self.engine.config.watching_enabled:
            return {"text": self._t("⏸ İzlemeyi kapat", "⏸ Turn watching off"), "callback_data": "watching|off"}
        return {"text": self._t("▶️ İzlemeyi aç", "▶️ Turn watching on"), "callback_data": "watching|on"}

    def _watching(self, note: str = "") -> View:
        lines = [note, ""] if note else []
        lines.append(f"<b>{self._t('Yayın izleme', 'Stream watching')}</b>")
        if self.engine.config.watching_enabled:
            lines.append(self._t("🟢 Açık. Kapatırsanız hiçbir yayın izlenmez; yalnızca bot ve panel çalışır. Program yeniden başlasa da kapalı kalır.",
                                 "🟢 On. If you turn it off no stream is watched; only the bot and the panel run. It stays off after a restart."))
        else:
            lines.append(self._t("⏸ Kapalı. Yalnızca bot ve panel çalışıyor.", "⏸ Off. Only the bot and the panel are running."))
        return self._fit(lines), [[self._watching_button()], *self._nav("watching")]

    # --- İşlemler ---

    def _set_watching(self, on: bool, chat_id: str) -> View:
        if on != self.engine.config.watching_enabled:
            self.engine.log("INFO", "system", f"Telegram'dan istendi{self._by(chat_id)}: yayın izleme {'açılsın' if on else 'kapansın'}.")
            self.engine.update_config({"watching_enabled": on})
        return self._watching(self._t("Yayın izleme açıldı.", "Stream watching is on.") if on else self._t("Yayın izleme kapatıldı.", "Stream watching is off."))

    def _restart_tunnel(self, chat_id: str) -> View:
        """Yalnızca bu programın açtığı tüneli yeniden başlatır; aynı cihazdaki başka tünellere dokunmaz."""
        if chat_id != self._owner:
            return self._view("panel", chat_id)
        if not self.engine.config.remote_access:
            return self._panel()
        self.engine.log("INFO", "system", "Telegram'dan istendi: tünel yeniden başlatılsın.")
        self.engine.remote.sync(restart=True)
        return self._panel(self._t("Tünel yeniden başlatılıyor.", "Restarting the tunnel."))

    def _edit_games(self, action: str, name: str) -> View:
        engine = self.engine
        games = list(engine.config.priority_games)
        if not name or not game_key(name):
            return self._games(self._t("Oyun adını da yazın.", "Add the name of the game."))
        pool = games if action == "remove" else sorted({c.game_name for rt in engine._runtimes.values() for c in rt.campaigns if c.game_name})
        key = game_key(name)
        matches = [g for g in pool if game_key(g) == key] or [g for g in pool if key in game_key(g)]
        if len(matches) > 1:
            shown = ", ".join(escape(g) for g in matches[:8])
            return self._games(self._t(f"Birden çok oyun eşleşti, tam adını yazın: {shown}", f"Several games match, use the full name: {shown}"))
        if action == "remove":
            if not matches:
                return self._games(self._t(f"{escape(name[:80])} listede yok.", f"{escape(name[:80])} is not on the list."))
            engine.update_config({"priority_games": [g for g in games if g != matches[0]]})
            return self._games(self._t(f"➖ {escape(matches[0])} çıkarıldı.", f"➖ {escape(matches[0])} removed."))
        chosen = matches[0] if matches else name[:80]
        if any(game_key(g) == game_key(chosen) for g in games):
            return self._games(self._t(f"{escape(chosen)} zaten listede.", f"{escape(chosen)} is already on the list."))
        hidden = [g for g in engine.config.excluded_games if game_key(g) != game_key(chosen)]
        engine.update_config({"priority_games": [*games, chosen], "excluded_games": hidden})
        note = "" if matches else self._t(" Şu an kampanyası yok.", " It has no campaign right now.")
        return self._games(self._t(f"➕ {escape(chosen)} eklendi.", f"➕ {escape(chosen)} added.") + note)

    async def _guard(self, work: Awaitable[Any], done: str) -> View:
        """İşlemi yapar ve güncel durumu, başına sonucu yazarak döndürür."""
        try:
            await work
        except (ProviderError, ValueError) as exc:
            done = f"⚠️ {escape(str(exc))}"
        text, keyboard = self._status()
        return f"{done}\n\n{text}", keyboard

    async def _power(self, action: str, chat_id: str) -> View:
        self.engine.log("INFO", "system", f"Telegram'dan istendi{self._by(chat_id)}: {'başlat' if action == 'run' else 'durdur'}.")
        if action == "stop":
            return await self._guard(self.engine.stop_all(), self._t("Tüm hesaplar durduruldu.", "All accounts stopped."))
        if not self.engine.config.watching_enabled:
            return self._watching()
        results = await self.engine.start_all()
        failed = [f"⚠️ {escape(self.engine._runtimes[key].provider.display_name)}: {escape(res[6:])}" for key, res in results.items() if res.startswith("hata: ")]
        if "baslatildi" in results.values():
            failed.insert(0, self._t("Hesaplar başlatıldı.", "Accounts started."))
        text, keyboard = self._status()
        return "\n".join([*failed, "", text]).strip(), keyboard

    async def _watch(self, key: str, campaign_id: str, chat_id: str) -> View:
        rt = self.engine._runtimes.get(key)
        camp = next((c for c in rt.campaigns if c.id == campaign_id), None) if rt else None
        if camp is None:
            text, keyboard = self._next()
            return f"{self._t('Bu kampanya artık listede yok.', 'This campaign is no longer listed.')}\n\n{text}", keyboard
        self.engine.log("INFO", key, f"Telegram'dan istendi{self._by(chat_id)}: {camp.game_name} izlensin.")
        return await self._guard(
            self.engine.pin_watch(key, campaign_id=campaign_id),
            self._t(f"{escape(camp.game_name)} izlenecek.", f"Switching to {escape(camp.game_name)}."),
        )

    async def _check(self, chat_id: str) -> None:
        """Denetimi arka planda başlatır; sonuçta hesap adları ve IP adresleri olduğundan yalnızca sahibine gösterilir."""
        if chat_id != self._owner:
            await self._send(chat_id, self._t("Hata denetimini yalnızca botun sahibi yapabilir.", "Only the bot's owner can run the check."), self._nav("help"))
            return
        await self._send(chat_id, self._t("Denetleniyor…", "Checking…"), [])
        self._spawn(self._send_check(chat_id))

    async def _send_check(self, chat_id: str) -> None:
        result, language = await self.engine.checkup.run(), self._t("tr", "en")
        counts, marks = result["counts"], {"error": "🔴", "warn": "🟠", "info": "🔵"}
        lines = [f"<b>{self._t('Hata denetimi', 'Problem check')}</b>"]
        if counts["error"] or counts["warn"]:
            lines.append(self._t(f"{counts['error']} hata, {counts['warn']} uyarı", f"{counts['error']} errors, {counts['warn']} warnings"))
        else:
            lines.append(self._t("🟢 Sorun bulunmadı.", "🟢 No problems found."))
        for row in result["findings"]:
            if row["state"] != "ok":
                lines.append(f"\n{marks[row['state']]} <b>{escape(row['title'][language])}</b>\n{escape(row['detail'][language])}")
        lines.append(self._t(f"\nSorunsuz: {counts['ok']}", f"\nFine: {counts['ok']}"))
        again = {"text": self._t("🔄 Yeniden denetle", "🔄 Check again"), "callback_data": "check"}
        if chat_id == self._owner:  # denetim sürerken botun sahibi değişmiş olabilir
            await self._send(chat_id, self._fit(lines), [[again], *self._nav("help")])

    async def _scan(self, chat_id: str) -> None:
        accounts = [(key, rt) for key, rt in self._accounts() if rt.status.account.authenticated]
        if not accounts:
            await self._send(chat_id, *self._status())
            return
        await self._send(chat_id, self._t("Kampanyalar taranıyor…", "Scanning campaigns…"), [])
        lines = []
        for key, rt in accounts:
            try:
                await self.engine.refresh_campaigns(key)
                lines.append(f"{self._title(rt)}: {rt.status.active_campaigns_count} {self._t('aktif kampanya', 'active campaigns')}")
            except Exception as exc:
                lines.append(f"{self._title(rt)}: ⚠️ {escape(str(exc))}")
        if chat_id in self._members():  # tarama sürerken izni kaldırılmış olabilir
            await self._send(chat_id, self._fit(lines), self._nav("help"))
