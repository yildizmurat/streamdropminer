"""Herkese açık Steam profilinden oyun okuma: sayfa çözümü, tam liste yolları ve arka plan denetimi. Veriler uydurmadır."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import httpx

from dropminer import account_features, steam_profile
from dropminer.engine import MinerEngine
from dropminer.models import AppConfig, PlatformAccount, profile_path
from dropminer.providers.base import ProviderError, RateLimitedError
from dropminer.storage import LocalStore
from tests.test_realtime import _campaign

STEAM_ID = "76561190000000001"
KEY = "0123456789ABCDEF" * 2
XML = f"""<?xml version="1.0" encoding="UTF-8"?><profile><steamID64>{STEAM_ID}</steamID64><steamID><![CDATA[Örnek]]></steamID>
<privacyState>public</privacyState><mostPlayedGames><mostPlayedGame><gameName><![CDATA[Brawlhalla]]></gameName>
<gameLink><![CDATA[https://steamcommunity.com/app/291550]]></gameLink><hoursOnRecord>1,200.5</hoursOnRecord></mostPlayedGame></mostPlayedGames></profile>"""
HOME = """<a href="https://steamcommunity.com/id/ornek/games/?tab=all"><span class="count_link_label">Games</span>&nbsp;
<span class="profile_count_link_total">1,234 </span></a>"""
BADGES = """<div class="badge_row"><a class="badge_row_overlay" href="https://steamcommunity.com/id/ornek/gamecards/359550/"></a>
<div class="badge_title_stats_playtime">12.5 hrs on record</div><div class="badge_title">Tom Clancy&#39;s Rainbow Six® Siege&nbsp;<span></span></div></div>"""
SHOTS = """<div onclick="SelectSharedFilesContentFilter({ 'appid': '0' });">All</div>
<div onclick="SelectSharedFilesContentFilter({ 'appid': '230410' });">Warframe</div>"""
EMPTY_STATS = "<playerstats><achievements><achievement closed=\"0\"/></achievements></playerstats>"


def _reviews(*apps: int, total: int) -> str:
    boxes = "".join(f'<div class="review_box"><a href="https://steamcommunity.com/app/{app}">x</a><div class="hours">{app % 10}.0 hrs on record</div></div>' for app in apps)
    return f"{boxes}<div>Showing 1-{len(apps)} of {total} entries</div>"


class ProfileCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LocalStore(Path(tmp.name))
        self.engine = MinerEngine(store=self.store)
        self.prov = self.engine._runtimes["steam"].provider
        self.asked: list[httpx.URL] = []
        self.pages: dict[str, str | Callable[[httpx.URL], httpx.Response]] = {
            "/id/ornek/": lambda url: httpx.Response(200, text=XML if "xml" in url.params else HOME),
            "/id/ornek/badges/": BADGES,
            "/id/ornek/screenshots/": SHOTS,
            "/id/ornek/recommended/": lambda url: httpx.Response(200, text=_reviews(*((252491, 359552) if url.params["p"] == "1" else (2437170,)), total=3)),
            "/IStoreBrowseService/GetItems/v1/": self._names,
            "/api/storesearch/": lambda url: httpx.Response(200, json={"items": [{"id": 9, "name": "Rust Soundtrack"}, {"id": 252490, "name": "Rust"}] if url.params["term"] == "Rust" else []}),
        }
        self.prov.get_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(self._answer))  # type: ignore[method-assign]
        self.enterContext(patch.object(steam_profile, "_RETRY_DELAYS", (0.0,)))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request.url)
        page = self.pages.get(request.url.path, EMPTY_STATS)
        return page(request.url) if callable(page) else httpx.Response(200, text=page)

    @staticmethod
    def _names(url: httpx.URL) -> httpx.Response:
        names = {252491: "Birinci Oyun", 359552: "İkinci Oyun", 2437170: "SMITE 2"}
        asked = [row["appid"] for row in json.loads(url.params["input_json"])["ids"]]
        return httpx.Response(200, json={"response": {"store_items": [{"appid": app, "name": names[app]} for app in asked] + [{"appid": 5}]}})

    async def _read(self) -> dict[str, object]:
        self.engine.update_config({"steam_profile": "https://steamcommunity.com/id/ornek"})
        return await self.engine.refresh_steam_library("profile")


class ProfileTests(ProfileCase):
    def test_address_forms(self) -> None:
        for text in ("ornek", " steamcommunity.com/id/ornek ", "https://steamcommunity.com/id/ornek/games?tab=all"):
            self.assertEqual(profile_path(text), "id/ornek", text)
        for text in (STEAM_ID, f"http://www.steamcommunity.com/profiles/{STEAM_ID}/"):
            self.assertEqual(profile_path(text), f"profiles/{STEAM_ID}", text)
        for text in ("https://kotu.test/id/ornek", "id/a b", "profiles/12", "../x"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "geçersiz"):
                AppConfig(steam_profile=text)
        with self.assertRaisesRegex(ValueError, "32"):
            AppConfig(steam_api_key="kisa")

    async def test_open_pages_are_collected(self) -> None:
        library = await self._read()
        games = {g["appid"]: (g["name"], g["playtime_minutes"]) for g in library["games"]}  # type: ignore[attr-defined]
        self.assertEqual(games, {
            291550: ("Brawlhalla", 72030), 359550: ("Tom Clancy's Rainbow Six Siege", 750), 230410: ("Warframe", 0),
            252491: ("Birinci Oyun", 60), 359552: ("İkinci Oyun", 120), 2437170: ("SMITE 2", 0),
        })
        self.assertEqual((library["total"], library["complete"], library["profile_name"]), (1234, False, "Örnek"))
        self.assertEqual(len(MinerEngine(store=self.store).get_steam_library()["games"]), 6)  # yeniden başlayınca durur

    async def test_missing_review_page_keeps_the_rest(self) -> None:
        self.pages["/id/ornek/recommended/"] = lambda url: httpx.Response(200, text=_reviews(252491, 359552, total=3)) if url.params["p"] == "1" else httpx.Response(500)
        self.assertEqual(len((await self._read())["games"]), 5)  # type: ignore[arg-type]

    async def test_full_list_with_a_key_or_a_signed_in_account(self) -> None:
        self.pages["/IPlayerService/GetOwnedGames/v1/"] = lambda url: httpx.Response(200, json={"response": {"games": [{"appid": n, "name": f"Oyun {n}"} for n in range(1, 1235)]}})
        self.engine.update_config({"steam_api_key": KEY.lower()})
        library = await self._read()
        self.assertEqual((library["complete"], len(library["games"])), (True, 1234))  # type: ignore[arg-type]
        owned = next(url for url in self.asked if "GetOwnedGames" in url.path)
        self.assertEqual((owned.params["key"], owned.params["steamid"]), (KEY, STEAM_ID))
        self.assertFalse(any("badges" in url.path for url in self.asked))
        self.assertNotIn(KEY, json.dumps([self.engine.get_logs(50), self.engine.steam_library, self.engine.get_debug_dump()], default=str))
        self.assertNotIn("id/ornek", json.dumps(self.engine.get_debug_dump(), default=str))

        self.engine.update_config({"steam_api_key": ""})
        self.prov.session_data = {"steam_login_secure": "76561198000000009%7C%7Cgizli.anahtar"}
        self.engine._runtimes["steam"].status.account = PlatformAccount(platform="steam", authenticated=True, username="u")
        self.asked.clear()
        self.assertTrue((await self._read())["complete"])
        owned = next(url for url in self.asked if "GetOwnedGames" in url.path)
        self.assertEqual((owned.params["access_token"], owned.params["steamid"]), ("gizli.anahtar", STEAM_ID))

    async def test_refused_key_is_explained(self) -> None:
        self.pages["/IPlayerService/GetOwnedGames/v1/"] = lambda url: httpx.Response(403)
        self.engine.update_config({"steam_api_key": KEY})
        with self.assertRaisesRegex(ProviderError, "anahtarını kabul etmedi"):
            await self._read()

    async def test_closed_missing_and_limited_profiles_are_explained(self) -> None:
        await self._read()
        cases = (
            (httpx.Response(200, text=XML.replace("public", "private")), "herkese açık değil"),
            (httpx.Response(200, text="<response><error>x</error></response>"), "bulunamadı"),
            (httpx.Response(200, text="<html>&nbsp;"), "okunamadı"),
            (httpx.Response(429), "çok sık"),
        )
        for reply, text in cases:
            self.pages["/id/ornek/"] = lambda url, reply=reply: reply  # type: ignore[misc]
            with self.subTest(text=text), self.assertRaisesRegex(ProviderError, text):
                await self.engine.refresh_steam_library("profile")
        self.assertEqual(len(self.engine.get_steam_library()["games"]), 6)  # okunamayınca eski liste korunur
        self.engine.config.steam_profile = ""
        with self.assertRaisesRegex(ProviderError, "profil adresinizi"):
            await self.engine.refresh_steam_library("profile")


class BackgroundCheckTests(ProfileCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.engine._runtimes["twitch"].campaigns = [_campaign(str(n), name) for n, name in enumerate(("Rainbow Six Siege", "Rust", "Olmayan Oyun", "Rust"))]
        self.pages["/id/ornek/stats/252490/"] = '<playerstats><achievement closed="1"/></playerstats>'

    async def test_reward_games_are_checked_once(self) -> None:
        self.assertEqual((await self._read())["unchecked"], 2)
        self.asked.clear()
        await self.engine.check_steam_games()
        library = self.engine.get_steam_library()
        self.assertEqual((library["unchecked"], len(library["games"])), (0, 7))
        rust = next(g for g in library["games"] if g["appid"] == 252490)
        self.assertEqual((rust["add_as"], rust["campaigns"]), ("Rust", 2))
        self.assertEqual(len(self.asked), 3)  # iki ad araması, tek başarım sayfası
        await self.engine.check_steam_games()
        self.assertEqual(len(self.asked), 3)
        self.assertIn("Rust", [g["name"] for g in MinerEngine(store=self.store).get_steam_library()["games"]])

    async def test_limited_check_waits_and_keeps_what_it_found(self) -> None:
        await self._read()
        self.pages["/id/ornek/stats/252490/"] = lambda url: httpx.Response(429)
        await self.engine.check_steam_games()
        self.asked.clear()
        await self.engine.check_steam_games()
        self.assertEqual((self.asked, len(self.engine.get_steam_library()["games"])), ([], 6))
        self.engine._steam_check_after = 0.0
        self.pages["/id/ornek/stats/252490/"] = '<achievement closed="1"/>'
        await self.engine.check_steam_games()
        self.assertEqual(len(self.engine.get_steam_library()["games"]), 7)

    async def test_first_read_is_repeated_until_it_works(self) -> None:
        self.engine.update_config({"steam_profile": "id/ornek"})
        calls: list[str] = []

        async def read(source: str) -> dict[str, object]:
            calls.append(source)
            if len(calls) < 2:
                raise RateLimitedError("sınır", 1.0)
            self.engine.steam_library = {"profile": "id/ornek"}
            return {}

        with patch.object(account_features, "_STEAM_FIRST_READ_DELAYS", (0.0, 0.0, 0.0)), patch.object(self.engine, "refresh_steam_library", read):
            await self.engine.read_steam_profile_once()
        self.assertEqual(calls, ["profile", "profile"])


if __name__ == "__main__":
    unittest.main()
