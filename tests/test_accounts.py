"""Aynı platformda birden çok hesap: ayrı oturum, ayrı kuyruk, ortak tarama."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from dropminer.engine import MinerEngine
from dropminer.models import PlatformAccount, platform_of
from dropminer.providers.base import ProviderError
from dropminer.storage import LocalStore
from dropminer.web.server import create_app


def _account(key: str, user_id: str) -> PlatformAccount:
    return PlatformAccount(platform=key, authenticated=True, user_id=user_id, username=f"u{user_id}")


class MultiAccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.engine = MinerEngine(store=LocalStore(self.dir))

    async def _login(self, key: str, user_id: str) -> None:
        rt = self.engine._require_runtime(key)

        async def login(_: dict[str, object]) -> PlatformAccount:
            rt.provider.session_data = {"access_token": f"tok-{user_id}"}
            rt.provider.persist_session()
            rt.provider.account = _account(key, user_id)
            return rt.provider.account

        async def nothing(*_: object, **__: object) -> list[object]:
            return []

        with patch.object(rt.provider, "login_with_credentials", login), patch.object(self.engine, "refresh_campaigns", nothing):
            await self.engine.login_with_token(key, {"token": "x"})

    async def test_accounts_are_separate_and_survive_a_restart(self) -> None:
        self.assertEqual([self.engine.add_account(p) for p in ("twitch", "kick", "twitch:2")], ["twitch:2", "kick:2", "twitch:3"])
        await self._login("twitch", "1")
        await self._login("twitch:2", "2")
        again = MinerEngine(store=LocalStore(self.dir))
        keys = list(again._runtimes)
        self.assertEqual(keys[:5], ["twitch", "twitch:2", "twitch:3", "kick", "kick:2"])
        self.assertEqual(again._runtimes["twitch"].provider.session_data["access_token"], "tok-1")
        self.assertEqual(again._runtimes["twitch:2"].provider.session_data["access_token"], "tok-2")
        self.assertFalse(again._runtimes["twitch:3"].provider.has_saved_credentials())
        row = again.get_state_snapshot()["platforms"]["twitch:2"]
        self.assertEqual((row["base_platform"], row["slot"], row["display_name"]), ("twitch", 2, "Twitch 2"))

    async def test_same_user_cannot_be_connected_twice(self) -> None:
        self.engine.add_account("twitch")
        await self._login("twitch", "1")
        await self._login("twitch:2", "2")
        with self.assertRaises(ProviderError):
            await self._login("twitch:2", "1")
        self.assertEqual(self.engine._sessions["twitch:2"]["access_token"], "tok-2")  # önceki oturum bozulmaz
        await self._login("twitch:2", "2")  # aynı hesabın yeniden girişi serbest

    async def test_removing_an_account_clears_only_its_own_data(self) -> None:
        key = self.engine.add_account("kick")
        await self._login("kick", "1")
        await self._login(key, "2")
        self.engine.add_queue_item("https://kick.com/bir", platform="kick")
        item = self.engine.add_queue_item("https://kick.com/bir", platform=key)
        self.assertEqual(item.platform, key)
        self.assertEqual(self.engine.add_queue_item("https://www.twitch.tv/iki", platform=key).platform, "twitch")
        profile = self.engine._runtimes[key].provider.browser_profile_dir()
        first = self.engine._runtimes["kick"].provider.browser_profile_dir()
        for folder in (profile, first):
            folder.mkdir(parents=True)
        await self.engine.remove_account(key)
        self.assertEqual((profile.exists(), first.exists()), (False, True))
        self.assertNotIn(key, self.engine._runtimes)
        self.assertEqual(sorted(self.engine._sessions), ["kick"])
        self.assertEqual(sorted(q.platform for q in self.engine.queue), ["kick", "twitch"])
        self.assertEqual(MinerEngine(store=LocalStore(self.dir)).config.extra_accounts, [])
        with self.assertRaises(ProviderError):
            await self.engine.remove_account("kick")

    async def test_twitch_accounts_share_one_scan_and_the_socket_budget(self) -> None:
        first = self.engine._require_runtime("twitch")
        self.engine.config.connection_quality = 6
        alone = self.engine._pool_limit(first)
        for _ in range(3):
            self.engine.add_account("twitch")
        second = self.engine._require_runtime("twitch:2")
        self.assertIs(first.provider._scan, second.provider._scan)
        self.assertLess(self.engine._pool_limit(first), alone)
        calls: list[str] = []

        async def scan(sort: str, _: set[str]) -> None:
            calls.append(sort)
            await asyncio.sleep(0.01)
            first.provider._scan.found_on["c"] = "1"

        async def read(_: list[str]) -> None:
            calls.append("ayrinti")

        for rt in (first, second):
            rt.provider._scan_streams, rt.provider._read_found_campaigns = scan, read
        await asyncio.gather(first.provider._discover_campaigns(), second.provider._discover_campaigns())
        self.assertEqual(sorted(calls), ["VIEWER_COUNT", "VIEWER_COUNT_ASC", "ayrinti", "ayrinti"])

    async def test_settings_reach_every_account_of_the_platform(self) -> None:
        self.engine.add_account("twitch")
        self.engine.update_config({"enabled_platforms": {"twitch": False}, "extra_accounts": ["kick:9"]})
        self.assertEqual([self.engine._runtimes[k].status.enabled for k in ("twitch", "twitch:2", "kick")], [False, False, True])
        self.assertEqual(self.engine.config.extra_accounts, ["twitch:2"])
        self.assertEqual(platform_of("twitch:2"), "twitch")

    async def test_api(self) -> None:
        client = TestClient(create_app(self.engine))
        self.assertEqual(client.post("/api/accounts", json={"platform": "yok"}).status_code, 404)
        key = client.post("/api/accounts", json={"platform": "twitch"}).json()["platform"]
        self.assertIn(key, client.get("/api/state").json()["platforms"])
        self.assertEqual(client.delete(f"/api/accounts/{key}").json(), {"ok": True})
        self.assertEqual(client.delete("/api/accounts/twitch").status_code, 400)


if __name__ == "__main__":
    unittest.main()
