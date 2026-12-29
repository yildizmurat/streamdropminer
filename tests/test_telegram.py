from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from unittest.mock import patch
from urllib.parse import urlencode

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv, load_runtime_env
from dropminer.models import AppConfig, ClaimedRecord, keep_valid
from dropminer.notifications import Notifier
from dropminer.providers.base import ProviderError
from dropminer.telegram_bot import TelegramError, web_app_user
from dropminer.web.server import create_app
from tests.test_features import _REAL_CLIENT, FeatureCase
from tests.test_realtime import _campaign, _channel, _reward, _wait_until

TOKEN = "123456:gizli-belirtec"
OWNER = 42


class FakeTelegram:
    """Bot API'nin testte gereken kısmı; gönderilenleri `sent` içinde tutar."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.offsets: list[int] = []
        self.fail: dict[str, httpx.Response | Exception] = {}

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        method, payload = request.url.path.rsplit("/", 1)[1], json.loads(request.content)
        failure = self.fail.get(method)
        if isinstance(failure, Exception):
            raise failure
        if failure is not None:
            return failure
        result: object = True
        if method == "getMe":
            result = {"id": 123456, "username": "deneme_bot"}
        elif method == "getUpdates":
            self.offsets.append(payload["offset"])
            result = [u for u in self.updates if u["update_id"] >= payload["offset"]]
            await asyncio.sleep(0 if result else 0.01)
        else:
            self.sent.append((method, payload))
        return httpx.Response(200, json={"ok": True, "result": result})

    def client(self) -> httpx.AsyncClient:
        return _REAL_CLIENT(transport=httpx.MockTransport(self))

    def texts(self) -> list[str]:
        return [p["text"] for m, p in self.sent if m in ("sendMessage", "editMessageText")]

    def buttons(self) -> list[str]:
        return [b["callback_data"] for row in self.sent[-1][1]["reply_markup"]["inline_keyboard"] for b in row]


def _init_data(user_id: int = OWNER, token: str = TOKEN, *, age: float = 0, **changed: str) -> str:
    """Telegram'ın mini uygulamaya verdiği imzalı veri; `changed` imzadan sonra değiştirilen alanlardır."""
    fields = {"auth_date": str(int(time.time() - age)), "query_id": "AA", "signature": "x_y", "user": json.dumps({"id": user_id, "first_name": "Ayşe"}, ensure_ascii=False)}
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, "\n".join(f"{k}={v}" for k, v in sorted(fields.items())).encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, **changed})


def _error(code: int, description: str, **extra: object) -> httpx.Response:
    return httpx.Response(code, json={"ok": False, "error_code": code, "description": description, **extra})


def _message(text: str, chat: int = OWNER, *, kind: str = "private", sender: int | None = None, age: float = 0, uid: int = 1, **user: str) -> dict:
    return {"update_id": uid, "message": {
        "message_id": 7, "date": time.time() - age, "text": text, "chat": {"id": chat, "type": kind},
        "from": {"id": chat if sender is None else sender, **user},
    }}


def _press(data: str, chat: int = OWNER) -> dict:
    return {"update_id": 1, "callback_query": {
        "id": "q", "data": data, "from": {"id": chat}, "message": {"message_id": 7, "date": 0, "chat": {"id": chat, "type": "private"}},
    }}


class TelegramCase(FeatureCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.api = FakeTelegram()
        self.bot = self.engine.telegram
        self.bot._client = self.api.client  # type: ignore[method-assign]
        self.bot._http = self.api.client()
        self.addAsyncCleanup(self.bot.close)

    def _connect(self, **extra: object) -> None:
        self.engine.update_config({"telegram_bot_token": TOKEN, "telegram_chat_id": str(OWNER), "telegram_commands": True, **extra})

    async def _say(self, text: str, **kwargs: object) -> str:
        self.api.sent.clear()
        await self.bot._handle(_message(text, **kwargs))  # type: ignore[arg-type]
        return "\n".join(self.api.texts())

    def _logs(self) -> str:
        return json.dumps(self.engine.get_logs(100), ensure_ascii=False)


class PairingTests(TelegramCase):
    async def test_chat_is_connected_only_with_the_one_time_code(self) -> None:
        with self.assertRaisesRegex(TelegramError, "belirtecini girin"):
            await self.bot.start_pairing()
        self.engine.update_config({"telegram_bot_token": TOKEN})
        shown = (await self.bot.start_pairing())["pairing"]
        code = shown["code"]
        self.assertEqual(shown["url"], f"https://t.me/deneme_bot?start={code}")
        await self._say("/start yanlis", chat=9)
        await self._say("/start", chat=9)
        await self._say(f"/start {code}", chat=-100, kind="group", sender=9)
        self.assertEqual((self.engine.config.telegram_chat_id, self.api.sent), ("", [("leaveChat", {"chat_id": -100})]))
        self.assertIn("Sohbet bağlandı", await self._say(f"/start {code}"))
        cfg = self.engine.config
        self.assertEqual((cfg.telegram_chat_id, cfg.telegram_commands), (str(OWNER), True))
        self.assertIsNone(self.bot.snapshot()["pairing"])
        self.assertEqual(await self._say(f"/start {code}", chat=9), "")  # kod ikinci kez işe yaramaz
        self.assertEqual(self.engine.config.telegram_chat_id, str(OWNER))

    async def test_code_expires_and_belongs_to_one_bot(self) -> None:
        self.engine.update_config({"telegram_bot_token": TOKEN})
        code = (await self.bot.start_pairing())["pairing"]["code"]
        self.engine.update_config({"telegram_bot_token": "9:baska"})
        self.assertIsNone(self.bot.snapshot()["pairing"])
        self.engine.update_config({"telegram_bot_token": TOKEN})
        token, _, until = self.bot._pairing
        self.bot._pairing = (token, code, until.replace(year=2000))
        await self._say(f"/start {code}")
        self.assertEqual(self.engine.config.telegram_chat_id, "")

    async def test_secrets_stay_out_of_dumps_and_logs(self) -> None:
        self._connect()
        code = (await self.bot.start_pairing())["pairing"]["code"]
        dump = json.dumps(self.engine.get_debug_dump())
        for secret in (TOKEN, code, f'"{OWNER}"'):
            self.assertNotIn(secret, dump)
        self.api.fail["sendMessage"] = httpx.ConnectError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        with self.assertRaises(TelegramError) as caught:
            await self._say("/durum")
        self.assertNotIn(TOKEN, str(caught.exception))


class CommandTests(TelegramCase):
    async def test_strangers_groups_and_disabled_commands_are_ignored(self) -> None:
        self._connect()
        self.rt.status.running = True
        for text, extra in (("/durdur", {"chat": 9}), ("/durdur", {"kind": "group"}), ("/durdur", {"sender": 9}), ("/durdur", {"age": 3600})):
            self.assertEqual(await self._say(text, **extra), "")
        await self.bot._handle(_press("stop", chat=9))
        self.engine.update_config({"telegram_commands": False})
        await self._say("/durdur")
        self.assertEqual((self.api.sent, self.rt.status.running), ([], True))
        self.assertEqual(self._logs().count("yok sayıldı"), 2)  # her sohbet için bir kez

    async def test_status_shows_every_drop_in_progress(self) -> None:
        self._connect()
        self.rt.campaigns = [_campaign("c", "R<b>st", _reward("Şapka", 60, 30), _reward("Pelerin", 120, 30))]
        self.rt.status.running = True
        self.engine._begin_session(self.rt, _channel("yayinci", "R<b>st"), self.rt.campaigns[0], manual=False, status_message="")
        self.rt.status.watch_session.active_reward_id = "Şapka"
        text = await self._say("/durum")
        for part in ("R&lt;b&gt;st · yayinci", "▰▰▰▰▰▱▱▱▱▱ 30/60 · 30dk kaldı", "+1 ödül birlikte ilerliyor", "Bugün: 0 ödül"):
            self.assertIn(part, text)
        self.assertIn("stop", self.api.buttons())
        self.engine.update_config({"language": "en"})
        self.assertIn("30m left", await self._say("/status"))

    async def test_power_commands_and_refresh_button(self) -> None:
        self._connect()
        self.assertIn("Hesaplar başlatıldı", await self._say("/başlat"))
        self.assertTrue(self.rt.status.running)
        self.assertIn("durduruldu", await self._say("/durdur@deneme_bot"))
        self.assertFalse(self.rt.status.running)
        self.api.sent.clear()
        await self.bot._handle(_press("view|status"))
        self.assertEqual([m for m, _ in self.api.sent], ["answerCallbackQuery", "editMessageText"])
        self.api.fail["editMessageText"] = _error(400, "Bad Request: message is not modified")
        await self.bot._handle(_press("view|status"))  # değişmeyen ileti hata sayılmaz
        self.api.fail = {"answerCallbackQuery": _error(400, "Bad Request: query is too old")}
        await self.bot._handle(_press("run"))  # program kapalıyken basılmış düğme çalıştırılmaz
        self.assertFalse(self.rt.status.running)

    async def test_up_next_buttons_choose_the_campaign(self) -> None:
        self._connect()
        self.rt.campaigns = [_campaign("a", "A", hours=5), _campaign("b", "B", hours=50)]
        text = await self._say("/siradakiler")
        self.assertIn("1. A", text)
        self.assertIn("2g 1sa sonra bitiyor", text)
        self.assertIn("watch|twitch|b", self.api.buttons())
        self.engine._begin_session(self.rt, _channel("k", "A"), self.rt.campaigns[0], manual=False, status_message="")
        self.assertIn("1. B", await self._say("/siradakiler"))  # izlenen kampanya sırada yinelenmez
        chosen: list[str | None] = []

        async def pin(key: str, *, campaign_id: str | None = None) -> None:
            chosen.append(campaign_id)

        self.engine.pin_watch = pin  # type: ignore[method-assign]
        await self.bot._handle(_press("watch|twitch|b"))
        await self.bot._handle(_press("watch|twitch|silinmis"))
        self.assertEqual(chosen, ["b"])
        self.assertIn("artık listede yok", self.api.texts()[-1])
        self.rt.status.manual_campaign_id = "b"
        await self._say("/durum")
        self.assertIn("auto|twitch", self.api.buttons())
        await self.bot._handle(_press("auto|twitch"))
        self.assertIsNone(self.rt.status.manual_campaign_id)

    async def test_games_can_be_edited(self) -> None:
        self._connect(priority_games=["Rust"], excluded_games=["Sea of Thieves"])
        self.rt.campaigns = [_campaign("t", "Sea of Thieves"), _campaign("w1", "World of Tanks"), _campaign("w2", "World of Warships")]
        self.assertIn("eklendi", await self._say("/ekle thieves"))
        self.assertEqual((self.engine.config.priority_games, self.engine.config.excluded_games), (["Rust", "Sea of Thieves"], []))
        self.assertIn("zaten listede", await self._say("/ekle sea of thieves"))
        self.assertIn("Birden çok oyun", await self._say("/ekle world of"))
        self.assertIn("kampanyası yok", await self._say("/ekle Yeni <Oyun>"))
        self.assertIn("listede yok", await self._say("/cikar dota"))
        self.assertIn("adını da yazın", await self._say("/cikar"))
        await self._say("/cikar rust")
        self.assertEqual(self.engine.config.priority_games, ["Sea of Thieves", "Yeni <Oyun>"])
        self.assertIn("Yeni &lt;Oyun&gt;", await self._say("/oyunlar"))

    async def test_other_views_scan_and_length_limit(self) -> None:
        self._connect()
        self.engine.claimed_history = [ClaimedRecord(platform="twitch", campaign_name="k", game_name="Rust", reward_name="Kask")]
        self.campaigns = [_campaign("h", "Dota", _reward("hazir", 60, 60)).model_copy(update={"is_account_linked": False})]

        async def refuse(*_: object) -> tuple[bool, str]:
            return False, "hesap bağlı değil"

        self.prov.claim_reward = refuse  # type: ignore[method-assign]
        self.assertIn("1 aktif kampanya", await self._scan())
        drops = await self._say("/oduller")
        self.assertIn("Rust: Kask", drops)
        self.assertIn("Dota · 1 (oyun hesabı bağlı değil)", drops)
        self.engine._set_balance(self.engine._points_row(self.rt, _channel("k", "Rust")), 12345)
        self.assertIn("k: 12.345", await self._say("/puanlar"))
        self.assertIn("/siradakiler", await self._say("merhaba"))
        self.engine.config = self.engine.config.model_copy(update={"priority_games": ["Oyun " * 10] * 200})
        self.assertLess(len(await self._say("/oyunlar")), 4096)

    async def _scan(self) -> str:
        await self._say("/tara")
        await asyncio.gather(*self.bot._jobs)
        return self.api.texts()[-1]


class AllowedUserTests(TelegramCase):
    FRIEND, STRANGER = 77, 9

    def _requests(self) -> list[str]:
        return [r["id"] for r in self.bot.snapshot()["requests"]]

    async def test_only_the_owner_and_allowed_users_are_answered(self) -> None:
        self._connect(telegram_allowed_users={str(self.FRIEND): "Ali"})
        self.rt.status.running = True
        self.assertEqual(await self._say("/durdur", chat=self.STRANGER), "")
        self.assertEqual(await self._say("/durdur", chat=-5, kind="group", sender=self.FRIEND), "")  # grupta izinli kişi bile komut veremez
        await self.bot._handle(_press("stop", chat=self.STRANGER))
        self.assertEqual((self.api.sent, self.rt.status.running), ([("leaveChat", {"chat_id": -5})], True))
        self.assertIn("durduruldu", await self._say("/durdur", chat=self.FRIEND))
        self.assertEqual({p["chat_id"] for _, p in self.api.sent}, {str(self.FRIEND)})
        self.assertFalse(self.rt.status.running)
        self.assertIn("Telegram'dan istendi (Ali): durdur", self._logs())
        self.assertIn("Bugün", await self._say("/durum"))

    async def test_removed_user_loses_access_at_once(self) -> None:
        self._connect(telegram_allowed_users={str(self.FRIEND): "Ali"})
        self.assertIn("Bugün", await self._say("/durum", chat=self.FRIEND))
        self.engine.update_config({"telegram_allowed_users": {}})
        self.assertEqual(await self._say("/durum", chat=self.FRIEND), "")
        await self.bot._handle(_press("run", chat=self.FRIEND))  # eski iletideki düğme
        self.assertEqual((self.api.sent, self.rt.status.running), ([], False))

    async def test_scan_result_is_not_sent_after_access_is_removed(self) -> None:
        self._connect(telegram_allowed_users={str(self.FRIEND): "Ali"})

        async def refresh(_key: str) -> None:
            self.engine.update_config({"telegram_allowed_users": {}})

        with patch.object(self.engine, "refresh_campaigns", refresh):
            await self.bot._scan(str(self.FRIEND))
        self.assertEqual([t for t in self.api.texts() if "aktif kampanya" in t], [])
        self.assertEqual(len(self.api.texts()), 1)  # yalnızca "taranıyor"

    async def test_stranger_waits_in_the_panel_until_allowed_or_dismissed(self) -> None:
        self._connect()
        self.engine._started = True
        await self._say("/start", chat=self.STRANGER, first_name="Ay\u202eşe\n", last_name="K", username="ayse")
        await self._say("/start", chat=self.STRANGER, first_name="Başka ad")
        await self._say("/start", chat=11)
        shown = self.bot.snapshot()["requests"]
        self.assertEqual([(r["id"], r["name"], r["username"]) for r in shown], [("9", "Ay şe K", "ayse"), ("11", "", "")])
        self.assertEqual(self.api.sent, [])
        self.engine.update_config({"telegram_allowed_users": {"9": shown[0]["name"]}})
        self.assertEqual(self._requests(), ["11"])
        self.bot.dismiss("11")
        self.bot.dismiss("yok")
        await self._say("/start", chat=11)
        self.assertEqual(self._requests(), [])
        for chat in range(100, 130):
            await self._say("/start", chat=chat)
        self.assertEqual(self._requests(), [str(n) for n in range(100, 110)])  # satırlar kaymaz

    async def test_no_requests_while_commands_are_off(self) -> None:
        self._connect(telegram_commands=False, telegram_allowed_users={str(self.FRIEND): ""})
        self.assertEqual(await self._say("/durum", chat=self.FRIEND), "")
        self.assertEqual(self._requests(), [])

    async def test_panel_address_stays_with_the_owner(self) -> None:
        self.engine.remote.state, self.engine.remote.url = "connected", "https://a-b.trycloudflare.com"
        self._connect(telegram_allowed_users={str(self.FRIEND): "Ali"})
        self.assertIn("trycloudflare", await self._say("/panel"))
        self.assertNotIn("trycloudflare", await self._say("/panel", chat=self.FRIEND))
        self.api.sent.clear()
        await self.bot._handle(_press("view|panel", chat=self.FRIEND))
        self.assertNotIn("trycloudflare", "".join(self.api.texts()))

    async def test_only_numeric_ids_are_accepted(self) -> None:
        for bad in ("@ali", "-100200", "0", "12 34", "", "\u0661\u0662"):
            with self.assertRaises(ValidationError, msg=bad):
                self.engine.update_config({"telegram_allowed_users": {bad: ""}})
        cfg = self.engine.update_config({"telegram_allowed_users": {" 77 ": " Ali\n"}})
        self.assertEqual(cfg.telegram_allowed_users, {"77": "Ali"})
        kept, dropped = keep_valid(AppConfig, {"telegram_allowed_users": {"77": "Ali", "@veli": ""}})
        self.assertEqual((kept["telegram_allowed_users"], len(dropped)), ({"77": "Ali"}, 1))  # bozuk satır kimseye izin vermez
        with patch.dict("os.environ", {"SDM_TELEGRAM_ALLOWED_USERS": "77=Ali, 88"}):
            env = load_runtime_env(load_file=False)
        self.assertEqual(env.config_overrides["telegram_allowed_users"], {"77": "Ali", "88": ""})

    async def test_ids_and_names_stay_out_of_the_debug_file(self) -> None:
        self._connect(telegram_allowed_users={"7654321": "Gizliad"})
        await self._say("/start", chat=1234567, first_name="Yabancı", username="yabanci_biri")
        dump = json.dumps(self.engine.get_debug_dump(), ensure_ascii=False)
        for private in ("7654321", "Gizliad", "1234567", "yabanci_biri"):
            self.assertNotIn(private, dump)

    def test_panel_can_allow_and_dismiss(self) -> None:
        with TestClient(create_app(self.engine)) as client:
            res = client.put("/api/config", json={"telegram_allowed_users": {"@ali": ""}})
            self.assertEqual(res.status_code, 422)
            self.assertIn("yalnızca rakamlardan", res.json()["detail"])
            self.assertEqual(client.put("/api/config", json={"telegram_allowed_users": {"77": "Ali"}}).status_code, 200)
            self.bot._note_stranger({"id": 9, "first_name": "Ayşe"})
            self.assertEqual(client.get("/api/state").json()["telegram"]["requests"][0]["name"], "Ayşe")
            self.assertEqual(client.post("/api/telegram/requests/9/dismiss").json()["telegram"]["requests"], [])


class ListeningTests(TelegramCase):
    async def test_command_menu_follows_the_allowed_users(self) -> None:
        self._connect(telegram_allowed_users={"77": "Ali"})
        menus = lambda: [(m, p["scope"]["chat_id"]) for m, p in self.api.sent if m.endswith("MyCommands")]  # noqa: E731
        await self._run_until(lambda: len(menus()) == 2)
        self.assertEqual(menus(), [("setMyCommands", str(OWNER)), ("setMyCommands", "77")])
        self.engine.update_config({"telegram_allowed_users": {"88": ""}})
        await _wait_until(lambda: len(menus()) == 4)
        self.assertEqual(menus()[2:], [("deleteMyCommands", "77"), ("setMyCommands", "88")])

    async def test_allowed_users_work_even_when_alerts_go_to_a_group(self) -> None:
        self.engine._started = True
        self.engine.update_config({"telegram_bot_token": TOKEN, "telegram_chat_id": "-100200", "telegram_commands": True})
        self.assertIsNone(self.bot._task)
        self.api.updates = [_message("/durum", chat=77, uid=5)]
        self.engine.update_config({"telegram_allowed_users": {"77": "Ali"}})
        await _wait_until(lambda: self.api.texts())
        self.engine.update_config({"telegram_allowed_users": {}})
        self.assertEqual((self.bot._task, self.bot.state), (None, "off"))

    async def _run_until(self, check: Callable[[], object]) -> None:
        self.engine._started = True
        self.bot.sync()
        await _wait_until(check)

    async def test_commands_run_once_even_after_a_restart(self) -> None:
        self._connect()
        self.api.updates = [_message("/durum", uid=10), _message("/yardim", uid=11)]
        await self._run_until(lambda: len(self.api.texts()) == 2 and 12 in self.api.offsets)
        self.assertEqual((self.bot.state, self.bot.username), ("connected", "deneme_bot"))
        self.assertEqual(self.api.sent[0][0], "setMyCommands")
        self.assertEqual(self.api.sent[0][1]["scope"], {"type": "chat", "chat_id": str(OWNER)})
        await self.bot.close()
        self.api.sent.clear()
        self.api.offsets.clear()
        again = MinerEngine(store=self.store)
        again.telegram._client = self.api.client  # type: ignore[method-assign]
        again._started = True
        again.telegram.sync()
        await _wait_until(lambda: len(self.api.offsets) > 2)
        self.assertEqual((self.api.texts(), set(self.api.offsets)), ([], {12}))
        await again.telegram.close()

    async def test_settings_start_and_stop_the_bot(self) -> None:
        self.engine._started = True
        self.engine.update_config({"telegram_bot_token": TOKEN, "telegram_chat_id": str(OWNER)})
        self.assertIsNone(self.bot._task)  # komutlar kapalıyken yalnızca bildirim gider
        self.engine.update_config({"telegram_commands": True})
        await _wait_until(lambda: self.bot.state == "connected")
        task = self.bot._task
        self.engine.update_config({"theme": "light"})
        self.assertIs(self.bot._task, task)
        self.engine.update_config({"telegram_chat_id": "-100200"})  # grup komut veremez
        self.assertEqual((self.bot._task, self.bot.state), (None, "off"))

    async def test_invalid_token_stops_and_conflicts_recover(self) -> None:
        self._connect()
        self.api.fail["getMe"] = _error(401, "Unauthorized")
        await self._run_until(lambda: self.bot.state == "error")
        await _wait_until(lambda: self.bot._task.done())
        self.assertIn("geçersiz", self.bot.error)
        waits: list[float] = []

        async def pause(seconds: float) -> None:
            waits.append(seconds)
            if len(waits) == 3:
                self.api.fail.clear()
            await asyncio.sleep(0)

        self.bot._pause = pause  # type: ignore[method-assign]
        self.api.fail = {"getUpdates": _error(409, "Conflict: terminated by other getUpdates request")}
        await self._run_until(lambda: self.bot.state == "connected")
        self.assertEqual(waits, [5, 10, 20])
        self.assertEqual(self._logs().count("başka bir programda"), 1)
        self.assertNotIn(TOKEN, self._logs())

    async def test_rate_limit_wait_is_respected(self) -> None:
        self._connect()
        self.api.fail["getUpdates"] = _error(429, "Too Many Requests", parameters={"retry_after": 17})
        waits: list[float] = []

        async def pause(seconds: float) -> None:
            waits.append(seconds)
            self.api.fail.clear()

        self.bot._pause = pause  # type: ignore[method-assign]
        await self._run_until(lambda: self.bot.state == "connected")
        self.assertEqual(waits, [17])


class TelegramOutputTests(TelegramCase):
    async def test_alerts_are_formatted_and_errors_are_explained(self) -> None:
        async def send() -> tuple[bool, str | None]:
            with patch("dropminer.notifications.httpx.AsyncClient", lambda **_: self.api.client()):
                return await Notifier().notify(
                    title="Drop <1>", message="**Rust & Co**\nKask", url="https://example.com/?a=1&b=2", telegram_bot_token=TOKEN, telegram_chat_id="-100", desktop_enabled=False,
                )

        self.assertEqual(await send(), (True, None))
        payload = self.api.sent[-1][1]
        self.assertEqual(payload["text"], "<b>Drop &lt;1&gt;</b>\n\n<b>Rust &amp; Co</b>\nKask\n\nhttps://example.com/?a=1&amp;b=2")
        self.assertEqual((payload["parse_mode"], payload["chat_id"]), ("HTML", "-100"))
        self.api.fail["sendMessage"] = _error(400, "Bad Request: chat not found")
        self.assertEqual(await send(), (False, "Telegram: Bad Request: chat not found"))

    def test_pair_endpoint_and_defaults(self) -> None:
        self.assertFalse(AppConfig().telegram_commands)
        with TestClient(create_app(self.engine)) as client:
            self.assertEqual(client.post("/api/telegram/pair").status_code, 400)
            client.put("/api/config", json={"telegram_bot_token": TOKEN})
            self.assertEqual(client.post("/api/telegram/pair").json()["telegram"]["username"], "deneme_bot")
            state = client.get("/api/state").json()["telegram"]
            self.assertTrue(state["pairing"]["url"].startswith("https://t.me/deneme_bot?start="))


class GroupTests(TelegramCase):
    GROUP = -100500

    def _added(self, status: str = "member", kind: str = "supergroup") -> dict:
        return {"update_id": 1, "my_chat_member": {"chat": {"id": self.GROUP, "type": kind}, "from": {"id": OWNER}, "date": 0, "new_chat_member": {"status": status}}}

    async def test_bot_leaves_groups_and_channels(self) -> None:
        self._connect()
        for update in (
            self._added(), self._added("administrator", "channel"), _message("/durum", chat=self.GROUP, kind="supergroup", sender=OWNER),
            {"update_id": 1, "channel_post": {"date": 0, "text": "/durum", "chat": {"id": self.GROUP, "type": "channel"}}},
        ):
            self.api.sent.clear()
            await self.bot._handle(update)
            self.assertEqual(self.api.sent, [("leaveChat", {"chat_id": self.GROUP})], update)
        self.api.sent.clear()
        await self.bot._handle(self._added("kicked"))  # zaten çıkarılmış
        await self.bot._handle({"update_id": 1, "my_chat_member": {"chat": {"id": 9, "type": "private"}, "from": {"id": 9}, "new_chat_member": {"status": "member"}}})
        self.assertEqual(self.api.sent, [])

    async def test_buttons_do_not_work_in_a_group(self) -> None:
        self._connect()
        self.rt.status.running = True
        press = _press("stop")
        press["callback_query"]["message"]["chat"] = {"id": self.GROUP, "type": "group"}
        await self.bot._handle(press)
        self.assertEqual((self.api.sent, self.rt.status.running), ([("leaveChat", {"chat_id": self.GROUP})], True))

    async def test_group_chosen_for_alerts_is_kept_but_cannot_command(self) -> None:
        self._connect(telegram_chat_id=str(self.GROUP), telegram_allowed_users={"77": ""})
        self.rt.status.running = True
        await self.bot._handle(self._added())
        self.assertEqual(await self._say("/durdur", chat=self.GROUP, kind="group", sender=77), "")
        self.assertEqual((self.api.sent, self.rt.status.running), ([], True))


class WatchingTests(TelegramCase):
    async def test_watching_can_be_turned_off_and_on(self) -> None:
        self._connect()
        self.engine._started, self.engine._loop = True, asyncio.get_running_loop()
        await self._say("/baslat")
        self.assertIn("watching|off", await self._buttons("/izleme"))
        self.assertIn("kapatıldı", await self._say("/izleme kapat"))
        await _wait_until(lambda: not self.rt.status.running)
        self.assertFalse(self.engine.config.watching_enabled)
        self.assertIn("yalnızca bot ve panel", await self._say("/durum"))
        self.assertIn("Kapalı", await self._say("/baslat"))  # açılmadan hesap başlamaz
        self.assertEqual(await self.engine.start_all(), {key: "izleme_kapali" for key in self.engine._runtimes})
        for work in (self.engine.start_platform("twitch"), self.engine.pin_watch("twitch", channel_login="x")):
            with self.assertRaisesRegex(ProviderError, "izleme kapalı"):
                await work
        self.assertFalse(self.rt.status.running)
        await self.bot._handle(_press("watching|on"))
        await _wait_until(lambda: self.rt.status.running)
        self.engine.update_config({"watching_enabled": False})
        self.engine.update_config({"watching_enabled": True})
        self.engine.update_config({"watching_enabled": False})
        await _wait_until(lambda: not self.rt.status.running)
        await asyncio.sleep(0.05)
        self.assertFalse(self.rt.status.running)

    async def _buttons(self, text: str) -> list[str]:
        await self._say(text)
        return self.api.buttons()

    async def test_stays_off_after_a_restart_even_with_auto_start(self) -> None:
        self.engine.update_config({"watching_enabled": False, "auto_start_mining": True})
        with patch.dict("os.environ", {"SDM_AUTO_START": "true"}):
            env = load_runtime_env(load_file=False)
        again = MinerEngine(store=self.store, runtime_env=env)
        started: list[str] = []

        async def start(name: str) -> None:
            started.append(name)

        again.start_platform = start  # type: ignore[method-assign]
        for rt in again._runtimes.values():
            rt.status.account = self.rt.status.account
            rt.provider.has_saved_credentials = lambda: False  # type: ignore[method-assign]
            rt.provider.fetch_campaigns = self.prov.fetch_campaigns  # type: ignore[method-assign]
        await again.startup()
        await again._run_scheduled_jobs()
        self.assertEqual((again.config.auto_start_mining, started, again.schedule), (True, [], {}))
        await again.shutdown()


class WebAppTests(TelegramCase):
    URL = "https://a-b.trycloudflare.com"
    CF = {"cf-ray": "1-IST", "x-forwarded-proto": "https"}

    def _menu(self) -> list[tuple[int, str]]:
        return [(p["chat_id"], p["menu_button"].get("web_app", {}).get("url", "")) for m, p in self.api.sent if m == "setChatMenuButton"]

    async def _go_live(self, url: str = URL) -> None:
        self.engine.remote.url = url
        self.engine.remote._set("connected")
        await asyncio.gather(*self.bot._jobs)

    def test_only_a_fresh_and_untouched_signature_is_accepted(self) -> None:
        self.assertEqual(web_app_user(_init_data(), TOKEN), str(OWNER))
        other = json.dumps({"id": 9})
        for name, bad in {
            "başka bot": _init_data(token="1:baska"), "eski": _init_data(age=3600), "gelecek": _init_data(age=-600),
            "kimlik değişmiş": _init_data(9, user=json.dumps({"id": OWNER})), "imzasız": urlencode({"user": other, "auth_date": "1"}),
            "alan eklenmiş": _init_data() + "&x=1", "boş": "", "bozuk": "hash=ş&user=%",
        }.items():
            self.assertEqual(web_app_user(bad, TOKEN), "", name)
        self.assertEqual(web_app_user(_init_data(token=""), ""), "")  # bot kurulmamışken boş anahtarla imzalanmış veri

    def test_panel_opens_only_for_the_owner(self) -> None:
        self._connect(telegram_allowed_users={"77": "Ali"})
        env = RuntimeEnv(web_password="uzun-bir-sifre")
        client = TestClient(create_app(self.engine, env), base_url="https://a-b.trycloudflare.com", headers=self.CF)
        login = lambda data: client.post("/api/panel-auth/telegram", json={"init_data": data})  # noqa: E731
        for data in (_init_data(77), _init_data(9), _init_data(age=3600), "", "hash=x"):
            self.assertEqual(login(data).status_code, 401)
        self.assertEqual(client.get("/api/state").status_code, 401)
        res = login(_init_data())
        self.assertEqual(res.status_code, 200)
        for part in ("HttpOnly", "Secure", "SameSite=lax", "Max-Age=43200"):
            self.assertIn(part, res.headers["set-cookie"])
        self.assertNotIn("token", res.json())
        self.assertEqual(client.get("/api/state").status_code, 200)
        client.cookies.clear()
        self.engine.update_config({"telegram_commands": False})  # bot kapatılınca mini uygulama da kapanır
        self.assertEqual(login(_init_data()).status_code, 401)
        self.assertNotIn(str(OWNER), " ".join(entry["message"] for entry in self.engine.get_logs(50)))

    async def test_menu_button_follows_the_tunnel_address(self) -> None:
        self._connect(telegram_allowed_users={"77": "Ali"})
        self.engine._started = True
        self.bot.sync()
        await _wait_until(lambda: self._menu())
        self.assertEqual(self._menu(), [(OWNER, "")])  # tünel kapalıyken eski adres düğmede kalmaz
        await self._go_live()
        await self._go_live()
        self.assertEqual(self._menu()[1:], [(OWNER, f"{self.URL}/")])
        self.engine.remote._set("starting")  # kısa kopma
        await self._go_live("https://yeni.trycloudflare.com")
        self.engine.remote._set("off")
        await asyncio.gather(*self.bot._jobs)
        self.assertEqual(self._menu()[2:], [(OWNER, "https://yeni.trycloudflare.com/"), (OWNER, "")])

    async def test_open_button_is_shown_to_the_owner_only(self) -> None:
        self._connect(telegram_allowed_users={"77": "Ali"})
        await self._go_live()
        apps = lambda: [b["web_app"]["url"] for row in self.api.sent[-1][1]["reply_markup"]["inline_keyboard"] for b in row if "web_app" in b]  # noqa: E731
        for text in ("/durum", "/panel", "/yardim"):
            await self._say(text)
            self.assertEqual(apps(), [f"{self.URL}/"], text)
            await self._say(text, chat=77)
            self.assertEqual(apps(), [], text)
            self.assertNotIn(self.URL, json.dumps(self.api.sent))

    async def test_only_the_owner_restarts_the_tunnel(self) -> None:
        self._connect(telegram_allowed_users={"77": "Ali"}, remote_access=True)
        restarts: list[bool] = []
        self.engine.remote.sync = lambda *, restart=False: restarts.append(restart)  # type: ignore[method-assign]
        await self.bot._handle(_press("tunnel|restart", chat=77))
        self.assertEqual(restarts, [])
        await self.bot._handle(_press("tunnel|restart"))
        self.assertEqual(restarts, [True])
        self.assertIn("yeniden başlatılıyor", self.api.texts()[-1])
        await self._go_live()
        await self.bot._handle(_press("view|panel"))  # Yenile düğmesi yeni adresi gösterir
        self.assertIn(self.URL, self.api.texts()[-1])
        self.engine.update_config({"remote_access": False})
        restarts.clear()
        await self.bot._handle(_press("tunnel|restart"))
        self.assertEqual(restarts, [])


class RemotePanelTests(TelegramCase):
    async def test_address_goes_only_to_the_owner(self) -> None:
        remote = self.engine.remote
        remote.state, remote.url = "connected", "https://a-b.trycloudflare.com"
        self.bot.announce_panel()
        self.assertEqual(self.bot._jobs, set())  # bağlı sohbet yok
        self._connect(language="tr")
        self.api.sent.clear()
        self.bot.announce_panel()
        await asyncio.gather(*self.bot._jobs)
        sent = [p for m, p in self.api.sent if m == "sendMessage"]
        self.assertEqual([p["chat_id"] for p in sent], [str(OWNER)])
        self.assertIn(remote.url, sent[0]["text"])
        self.assertIn(remote.url, await self._say("/panel"))
        self.assertEqual(await self._say("/panel", chat=9), "")
        remote.state = "off"
        self.assertIn("kapalı", await self._say("/panel"))

