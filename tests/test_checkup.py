"""Hata denetimi: bulgular, komut satırı ve Telegram komutu."""

from __future__ import annotations

import asyncio
import contextlib
import io
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import uvicorn

import main
from dropminer.checkup import memory_usage, print_checkup
from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv
from dropminer.models import AccountSettings, PlatformAccount
from dropminer.providers.base import ProviderError
from dropminer.storage import LocalStore
from dropminer.web.auth import PanelAuth
from dropminer.web.server import create_app
from tests.test_features import FeatureCase
from tests.test_realtime import _campaign, _channel, _reward
from tests.test_telegram import OWNER, TOKEN, FakeTelegram, _message, _press


class CheckCase(FeatureCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.device = ("203.0.113.1", datetime.now(timezone.utc))
        self.engine.checkup._trace = AsyncMock(side_effect=lambda *_: self.device)  # type: ignore[method-assign]
        self.prov.validate_session = AsyncMock(return_value=self.prov.account)  # type: ignore[method-assign]
        self.engine.update_config({"realtime_updates": False})

    async def _check(self) -> dict[str, list[tuple[str, str]]]:
        result = await self.engine.checkup.run()
        found: dict[str, list[tuple[str, str]]] = {}
        for row in result["findings"]:
            found.setdefault(row["state"], []).append((row["title"]["tr"], row["detail"]["tr"]))
        self.assertEqual({state: len(rows) for state, rows in found.items()}, {k: v for k, v in result["counts"].items() if v})
        return found

    def _watch(self, *, manual: bool = False) -> None:
        self.rt.campaigns = [_campaign("c", "Rust", _reward("r", 60, 30))]
        self.engine._begin_session(self.rt, _channel("yayinci", "Rust"), self.rt.campaigns[0], manual=manual, status_message="")
        self.rt.status.running = True
        self.rt.session_started_mono = self.rt.last_tick_mono = self.rt.last_progress_changed_mono = time.monotonic()
        self.rt.task = asyncio.create_task(asyncio.sleep(60))
        self.addCleanup(self.rt.task.cancel)


class FindingTests(CheckCase):
    async def test_working_program_has_no_errors(self) -> None:
        self._watch()
        found = await self._check()
        self.assertEqual((found.get("error"), found.get("warn")), (None, None))
        self.assertIn(("Twitch · u", "İzleniyor: Rust"), found["ok"])
        self.assertIn(("Veri klasörü", "Yazılabiliyor."), found["ok"])
        self.assertEqual([p.name for p in self.store.data_dir.glob(".denetim-*")], [])

    async def test_worst_problems_come_first(self) -> None:
        self.device = ("203.0.113.1", datetime.now(timezone.utc) - timedelta(minutes=9))
        self.prov.validate_session.return_value = PlatformAccount(platform="twitch", error="belirteç geçersiz")  # type: ignore[attr-defined]
        self.engine.log("ERROR", "twitch", "Bir şey bozuldu")
        result = await self.engine.checkup.run()
        order = [row["state"] for row in result["findings"]]
        self.assertEqual(order, sorted(order, key=("error", "warn", "info", "ok").index))
        text = " ".join(row["detail"]["tr"] for row in result["findings"])
        for part in ("saati 9 dakika yanlış", "Oturum geçersiz, yeniden giriş yapın. belirteç geçersiz", "1 hata, 0 uyarı. Son iletiler: Bir şey bozuldu"):
            self.assertIn(part, text)

    async def test_stopped_worker_and_silent_channel_are_found(self) -> None:
        self._watch()
        self.rt.last_tick_mono = self.rt.session_started_mono = time.monotonic() - 400
        self.assertIn("5 dakikadır izleme bildirilemiyor", str((await self._check())["error"]))
        self.rt.last_tick_mono = time.monotonic()
        self.rt.last_progress_changed_mono = self.rt.session_started_mono = time.monotonic() - 3600
        self.assertIn(("Twitch · u", "Ödül 60 dakikadır ilerlemiyor."), (await self._check())["warn"])
        self.rt.task.cancel()
        await asyncio.gather(self.rt.task, return_exceptions=True)
        self.assertIn("izleme işi durmuş", str((await self._check())["error"]))

    async def test_hand_picked_campaign_explains_why_games_do_not_take_turns(self) -> None:
        self.engine.update_config({"multi_game": "turns"})
        self._watch(manual=True)
        self.assertEqual(self.engine.get_state_snapshot()["platforms"]["twitch"]["multi_game"], "pinned")
        self.assertIn("Elle seçtiğiniz kampanya izleniyor", str((await self._check())["info"]))

    async def test_start_up_is_not_reported_as_stopped(self) -> None:
        self.engine.starting_until = time.monotonic() + 60
        self.assertIn("Program yeni açıldı", str((await self._check())["info"]))
        self.rt.status.account = PlatformAccount(platform="twitch")
        found = await self._check()
        self.assertIn(("Hesaplar", "Program yeni açıldı, hesaplar bağlanıyor."), found["info"])
        self.assertNotIn("Bağlı hesap yok", str(found))
        self.engine.starting_until = 0.0
        self.assertIn("Bağlı hesap yok", str((await self._check())["warn"]))

    async def test_new_tunnel_gets_a_few_minutes(self) -> None:
        self.engine.config.remote_access = True
        with patch.object(self.engine.remote, "binary", return_value="cloudflared"):
            self.engine.remote._set("starting")
            self.assertIn("Tünel bağlanıyor", str((await self._check())["info"]))
            self.engine.remote.since -= 600
            self.assertIn("Tünel 10 dakikadır bağlanamıyor", str((await self._check())["warn"]))

    async def test_account_with_its_own_connection(self) -> None:
        self.engine._store_account_settings("twitch", AccountSettings(connection="proxy", proxy_url="http://127.0.0.1:9"))
        cases = ({"ip": "198.51.100.7", "country": "NL"}, "ok", "Proxy ile bağlı, IP: 198.51.100.7"), ({"ip": "203.0.113.1", "country": "TR"}, "warn", "bu cihazınkiyle aynı")
        for reply, state, text in cases:
            with patch.object(self.engine, "check_account_ip", AsyncMock(return_value=reply)):
                self.assertIn(text, str((await self._check())[state]))
        with patch.object(self.engine, "check_account_ip", AsyncMock(side_effect=ProviderError("çıkılamadı"))):
            self.assertIn(("Twitch · u", "Proxy: çıkılamadı"), (await self._check())["error"])

    async def test_one_broken_part_does_not_stop_the_others(self) -> None:
        self.engine.checkup._trace = AsyncMock(side_effect=RuntimeError("beklenmeyen"))  # type: ignore[method-assign]
        found = await self._check()
        self.assertIn(("İnternet", "Denetlenemedi: RuntimeError: beklenmeyen"), found["warn"])
        self.assertIn("Veri klasörü", str(found["ok"]))

    async def test_no_connection_names_the_general_proxy(self) -> None:
        self.engine.checkup._trace = AsyncMock(side_effect=httpx.ConnectError("reddedildi"))  # type: ignore[method-assign]
        self.assertIn(("İnternet", "Bağlantı yok: reddedildi"), (await self._check())["error"])
        self.engine.config.proxy_url = "http://127.0.0.1:9"
        self.assertIn("Genel proxy", str((await self._check())["error"]))

    async def test_simultaneous_requests_share_one_check(self) -> None:
        first, second = await asyncio.gather(self.engine.checkup.run(), self.engine.checkup.run())
        self.assertIs(first, second)
        self.assertEqual(self.prov.validate_session.await_count, 1)  # type: ignore[attr-defined]

    async def test_steam_key_is_tried(self) -> None:
        self.engine.config.steam_profile, self.engine.config.steam_api_key = "id/ornek", "0" * 32
        steam = self.engine._runtimes["steam"].provider
        for status, state in ((200, "ok"), (401, "error"), (403, "error"), (500, "error")):
            steam.http_request = AsyncMock(return_value=httpx.Response(status))  # type: ignore[method-assign]
            self.assertIn("Steam anahtarı", str((await self._check())[state]), status)

    async def test_missing_account_and_tunnel_address(self) -> None:
        self.rt.status.account = PlatformAccount(platform="twitch")
        self.engine.log("WARNING", "system", "Adres: https://abc-def.trycloudflare.com")
        found = await self._check()
        self.assertIn("Bağlı hesap yok", str(found["warn"]))
        self.assertNotIn("abc-def", str(found))


class MemoryTests(unittest.TestCase):
    def test_service_limit_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            group = Path(tmp)
            for name, text in {"memory.max": "536870912\n", "memory.current": "100000000\n", "memory.stat": "anon 1\ninactive_file 40000000\n", "memory.events": "oom 2\noom_kill 1\n"}.items():
                (group / name).write_text(text)
            self.assertEqual(memory_usage(group), (60000000, 536870912, 1))
            (group / "memory.max").write_text("max\n")
            self.assertIsNone(memory_usage(group))
            self.assertIsNone(memory_usage(group / "yok"))


class TelegramCheckTests(CheckCase):
    async def test_only_the_owner_gets_the_result(self) -> None:
        api, bot = FakeTelegram(), self.engine.telegram
        bot._client, bot._http = api.client, api.client()  # type: ignore[method-assign]
        self.addAsyncCleanup(bot.close)
        self.engine.update_config({"telegram_bot_token": TOKEN, "telegram_chat_id": str(OWNER), "telegram_commands": True, "telegram_allowed_users": {"77": "Ali"}})
        self.engine.log("ERROR", "twitch", "<b>bozuk</b>")
        await bot._handle(_message("/denetim", chat=77))
        self.assertIn("yalnızca botun sahibi", api.texts()[-1])
        self.assertEqual(bot._jobs, set())
        for step in (_message("/denetim"), _press("check")):
            await bot._handle(step)
            await asyncio.gather(*bot._jobs)
            self.assertIn("Hata denetimi", api.texts()[-1])
            self.assertIn("&lt;b&gt;bozuk", api.texts()[-1])


class CommandLineTests(unittest.IsolatedAsyncioTestCase):
    async def _serve(self, password: str) -> RuntimeEnv:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = RuntimeEnv(data_dir=Path(tmp.name), web_password=password)
        engine = MinerEngine(store=LocalStore(env.data_dir), runtime_env=env)
        engine.checkup._trace = AsyncMock(return_value=("203.0.113.1", datetime.now(timezone.utc)))  # type: ignore[method-assign]
        server = uvicorn.Server(uvicorn.Config(create_app(engine, runtime_env=env), host="127.0.0.1", port=0, lifespan="off", log_level="error"))
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.01)
        env.port = server.servers[0].sockets[0].getsockname()[1]

        async def stop() -> None:
            server.should_exit = True
            await task

        self.addAsyncCleanup(stop)
        return env

    async def _run(self, env: RuntimeEnv) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = await asyncio.to_thread(main._run_check, env)
        return code, output.getvalue()

    async def test_signs_in_with_the_program_s_own_key(self) -> None:
        for password in ("", "panel sifresi 1"):
            env = await self._serve(password)
            code, text = await self._run(env)
            self.assertEqual(code, 0, text)
            self.assertIn("[UYARI] Hesaplar: Bağlı hesap yok", text)
            self.assertNotIn(password or "\0", text)

    async def test_another_data_folder_is_refused_and_left_alone(self) -> None:
        env = await self._serve("panel sifresi 1")
        with tempfile.TemporaryDirectory() as other:
            code, text = await self._run(RuntimeEnv(data_dir=Path(other), web_password="panel sifresi 1", port=env.port))
            self.assertEqual((code, list(Path(other).iterdir())), (2, []))
            PanelAuth("baska", "", Path(other))
            self.assertEqual((await self._run(RuntimeEnv(data_dir=Path(other), web_password="baska", port=env.port)))[0], 2)
        self.assertIn("Oturum anahtarı bulunamadı", text)

    async def test_stopped_program(self) -> None:
        code, text = await self._run(RuntimeEnv(port=9))
        self.assertEqual(code, 2)
        self.assertIn("yanıt vermiyor", text)

    def test_unreadable_settings_are_explained(self) -> None:
        output = io.StringIO()
        with patch.object(main, "load_runtime_env", side_effect=PermissionError(13, "Permission denied", "/opt/x/.env")), patch("sys.argv", ["main.py", "--check"]):
            with contextlib.redirect_stdout(output):
                self.assertEqual(main.main(), 2)
        self.assertIn("/opt/x/.env. Komutu sudo ile çalıştırın.", output.getvalue())

    def test_exit_code_and_languages(self) -> None:
        result = {"seconds": 1.0, "counts": {"error": 1, "warn": 0, "info": 0, "ok": 0}, "findings": [{"state": "error", "title": {"tr": "Disk", "en": "Disk"}, "detail": {"tr": "dolu", "en": "full"}}]}
        for language, text in (("tr", "[HATA ] Disk: dolu"), ("en", "[ERROR] Disk: full")):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(print_checkup(result, language), 1)
            self.assertIn(text, output.getvalue())


if __name__ == "__main__":
    unittest.main()
