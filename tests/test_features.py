"""Oyun listeleri, hesap sırası, uyku saati, günlük işler, kanal puanları, bildirimler ve OIDC girişi."""

from __future__ import annotations

import base64
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from dropminer.engine import MinerEngine, select_candidate_campaigns
from dropminer.env_config import RuntimeEnv
from dropminer.models import AppConfig, ClaimedRecord, DropCampaign, LiveChannel, PlatformAccount
from dropminer.notifications import Notifier
from dropminer.providers.base import ProviderError
from dropminer.providers.kick import KickProvider
from dropminer.providers.twitch import TwitchProvider
from dropminer.storage import LocalStore
from dropminer.web.server import create_app
from tests.test_realtime import _campaign, _channel, _reward

_REAL_CLIENT = httpx.AsyncClient


class FeatureCase(unittest.IsolatedAsyncioTestCase):
    platform = "twitch"

    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LocalStore(Path(tmp.name))
        self.engine = MinerEngine(store=self.store)
        self.rt = self.engine._runtimes[self.platform]
        self.prov = self.rt.provider
        self.rt.status.account = self.prov.account = PlatformAccount(
            platform=self.platform, authenticated=True, user_id="1", username="u"
        )
        self.notes: list[dict[str, object]] = []
        self.live: list[LiveChannel] = []
        self.started: list[str] = []
        self.side: list[str] = []
        self.campaigns: list[DropCampaign] = []

        async def notify(**kwargs: object) -> tuple[bool, None]:
            self.notes.append(kwargs)
            return True, None

        async def followed() -> list[LiveChannel]:
            return self.live

        async def resolve(login: str) -> LiveChannel | None:
            return next((c for c in self.live if c.login == login), None)

        async def start(channel: LiveChannel, _camp: DropCampaign | None) -> bool:
            self.prov._current_channel = channel  # type: ignore[attr-defined]
            self.started.append(channel.login)
            return True

        async def start_side(channel: LiveChannel) -> bool:
            self.side.append(channel.login)
            return True

        async def tick() -> tuple[bool, None]:
            return True, None

        async def fetch() -> list[DropCampaign]:
            return self.campaigns

        async def nothing(*_: object) -> None:
            return None

        self.engine._send_notification = notify  # type: ignore[method-assign]
        for name, fn in {
            "followed_live": followed, "resolve_channel": resolve, "start_watch": start, "start_side_watch": start_side,
            "tick_side_watch": tick, "tick_watch": tick, "fetch_campaigns": fetch, "stop_watch": nothing, "stop_side_watch": nothing,
        }.items():
            setattr(self.prov, name, fn)


class SelectionTests(FeatureCase):
    def _order(self) -> list[str]:
        return [c.id for c in self.engine._watch_order(self.rt)]

    async def test_each_account_mines_its_own_list_and_skips_its_own_games(self) -> None:
        self.engine.add_account("twitch")
        second = self.engine._runtimes["twitch:2"]
        self.rt.campaigns = second.campaigns = [_campaign("r", "Rust", hours=3), _campaign("v", "Valorant", hours=9), _campaign("d", "Dota", hours=5)]
        self.engine.update_config({"priority_games": ["Dota"], "game_lists": {" Akşam ": ["Valorant", " "]}})
        self.assertEqual(self.engine.config.game_lists, {"Akşam": ["Valorant"]})
        self.engine.update_account_settings("twitch:2", {"game_list": "Akşam", "skipped_games": ["rust"]})
        self.assertEqual(self._order(), ["d", "r", "v"])
        self.assertEqual([c.id for c in self.engine._watch_order(second)], ["v", "d"])
        self.assertEqual(second.provider.config.priority_games, ["Valorant"])
        with self.assertRaises(ProviderError):
            self.engine.update_account_settings("twitch", {"game_list": "yok"})
        self.engine.update_config({"game_lists": {}})  # liste silinince hesap ana listeye döner
        self.assertEqual([c.id for c in self.engine._watch_order(second)], ["d", "v"])
        self.engine.update_account_settings("twitch:2", {"mode": "drops"})

    async def test_queue_can_be_reordered_and_survives_restart(self) -> None:
        self.rt.campaigns = [_campaign(c, c.upper(), hours=h) for c, h in (("a", 3), ("b", 4), ("c", 5), ("d", 6))]
        self.engine.move_up_next("twitch", "c", -1)
        self.assertEqual(self._order(), ["a", "c", "b", "d"])
        self.assertEqual(self.engine.account_settings("twitch").campaign_order, ["a", "c", "b"])
        again = MinerEngine(store=self.store)
        again._runtimes["twitch"].campaigns = self.rt.campaigns
        self.assertEqual([c.id for c in again._watch_order(again._runtimes["twitch"])], ["a", "c", "b", "d"])
        self.engine.reset_up_next("twitch")
        self.assertEqual(self._order(), ["a", "b", "c", "d"])

    async def test_mine_next_waits_for_the_current_campaign(self) -> None:
        self.rt.campaigns = [_campaign(c, c.upper(), hours=h) for c, h in (("a", 3), ("b", 4), ("c", 5))]
        self.rt.status.running = True
        self.engine._begin_session(self.rt, _channel("x", "B"), self.rt.campaigns[1], manual=False, status_message="")
        self.engine.mine_next("twitch", "c")
        self.assertEqual(self._order(), ["b", "c", "a"])
        self.assertNotEqual(self.rt.consecutive_tick_failures, 99)  # izlenen kampanya kesilmez

    async def test_mine_next_explains_campaigns_that_cannot_be_mined(self) -> None:
        self.rt.campaigns = [_campaign("a", "A"), _campaign("b", "B"), _campaign("kisa", "C", _reward("k", 120), hours=1)]
        self.engine.mine_next("twitch", "b")
        self.assertEqual(self._order(), ["b", "a"])
        with self.assertRaisesRegex(ProviderError, "yetişmiyor"):
            self.engine.mine_next("twitch", "kisa")
        self.engine.update_config({"only_listed_games": True, "priority_games": ["A"]})
        self.assertEqual(self._order(), ["a"])  # önceden elle sıralanmış oyun da listede değilse izlenmez
        with self.assertRaisesRegex(ProviderError, "listenizde yok"):
            self.engine.mine_next("twitch", "b")

    async def test_only_my_games_works_with_every_order_and_covers_points(self) -> None:
        cfg = self.engine.update_config({"priority_mode": "priority_only", "priority_games": ["Tom Clancy's Rainbow Six® Siege"]})
        self.assertEqual((cfg.priority_mode.value, cfg.only_listed_games), ("ending_soonest", True))  # eski ayar değeri
        self.engine.update_config({"priority_mode": "lowest_availability"})
        self.rt.campaigns = [_campaign("r6", "Tom Clancy’s Rainbow Six Siege"), _campaign("v", "Valorant", hours=1)]
        self.assertEqual(self._order(), ["r6"])
        self.live = [_channel("vlr", "Valorant"), _channel("r6k", "Tom Clancy's Rainbow Six Siege"), _channel("sohbet", "Just Chatting")]
        self.engine.update_account_settings("twitch", {"points_channels": ["sohbet"]})
        self.assertEqual({c.login for c in await self.engine._points_candidates(self.rt)}, {"r6k", "sohbet"})
        self.engine.update_account_settings("twitch", {"mode": "points"})  # yalnızca puan toplayan hesap listeyle sınırlanmaz
        self.assertEqual(len(await self.engine._points_candidates(self.rt)), 3)

    async def test_only_linked_rewards_are_mined(self) -> None:
        self.rt.campaigns = [_campaign("a", "A"), _campaign("b", "B").model_copy(update={"is_account_linked": False})]
        self.assertEqual(self._order(), ["a"])
        with self.assertRaisesRegex(ProviderError, "bağlamanız gerekiyor"):
            self.engine.mine_next("twitch", "b")
        self.engine.update_config({"skip_unlinked_campaigns": False})
        self.assertEqual(sorted(self._order()), ["a", "b"])


class MultiDropTests(FeatureCase):
    def _setup(self) -> tuple[LiveChannel, LiveChannel]:
        """Aynı oyunda üç kampanya: biri genel, ikisi yayıncıya özel; `cok` ikisinin de listesinde."""
        self.rt.campaigns = [
            _campaign("genel", "Rust", _reward("g1", 60, 10), _reward("g2", 120, 10)),
            _campaign("o1", "Rust", _reward("o1a", 60), acl=("az", "cok")),
            _campaign("o2", "Rust", _reward("o2a", 60), acl=("cok",)),
        ]
        few, many = _channel("az", "Rust", viewers=9000), _channel("cok", "Rust", viewers=5)
        self.engine.update_account_settings("twitch", {"mode": "drops"})
        return few, many

    async def test_channel_with_most_simultaneous_drops_is_picked(self) -> None:
        few, many = self._setup()

        async def find(_: DropCampaign) -> list[LiveChannel]:
            return [few, many]

        self.prov.find_live_channels = find  # type: ignore[method-assign]
        self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
        self.assertEqual(self.started, ["cok"])
        self.engine.update_config({"multi_drop": False})
        self.rt.status.watch_session = None
        self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
        self.assertEqual(self.started, ["cok", "az"])

    async def test_switches_to_a_channel_that_adds_drops_but_not_back(self) -> None:
        few, many = self._setup()
        self.rt.tracked_channels = {"az": few, "cok": many}
        self.rt.status.running = True
        self.engine._begin_session(self.rt, few, self.rt.campaigns[1], manual=False, status_message="")
        await self.engine._switch_if_better(self.rt)
        self.assertIsNone(self.rt.status.watch_session)
        self.assertEqual(self.rt.next_target[1], "cok")
        self.engine._begin_session(self.rt, many, self.rt.campaigns[1], manual=False, status_message="")
        await self.engine._switch_if_better(self.rt)
        self.assertIsNotNone(self.rt.status.watch_session)

    async def test_panel_sees_every_drop_that_progresses_together(self) -> None:
        _, many = self._setup()
        self.rt.campaigns.append(_campaign("baska", "Dota", _reward("d1", 60)))
        self.rt.status.running = True
        self.engine._begin_session(self.rt, many, self.rt.campaigns[0], manual=False, status_message="")
        together = lambda: {r["id"]: r["current_minutes"] + r["extra_minutes"] for r in self.engine.get_live_progress()["twitch"]["together"]}  # noqa: E731
        self.assertEqual(together(), {"g1": 10, "g2": 10, "o1a": 0, "o2a": 0})
        many.game_id = None  # oyun kimliği bilinmeyen kanalda başka oyunun ödülü sayılmaz
        self.assertNotIn("d1", together())
        self.engine._apply_progress(self.rt, {"g1": 13})
        self.assertEqual(together(), {"g1": 13, "g2": 13, "o1a": 3, "o2a": 3})
        self.assertEqual(self.rt.campaigns[1].rewards[0].current_minutes, 0)  # tahmin, onaylı dakikaya karışmaz
        self.assertFalse(self.rt.refresh_requested)
        session = self.rt.status.watch_session
        session.active_reward_id = "g1"
        self.rt.campaigns[0].rewards[0].extra_minutes = 2  # onay beklenirken geçen süre hepsinde görünür
        self.assertEqual(together(), {"g1": 15, "g2": 15, "o1a": 5, "o2a": 5})
        self.rt.campaigns[2].rewards[0].confirm_minutes(59)
        self.engine._apply_progress(self.rt, {"g1": 14})
        self.assertTrue(self.rt.refresh_requested)  # süresi dolmuş görünen ödül için tarama istenir


class ClaimHistoryTests(FeatureCase):
    async def test_same_named_rewards_are_kept_apart_after_a_restart(self) -> None:
        def record(name: str, rid: str = "") -> ClaimedRecord:
            return ClaimedRecord(platform="twitch", campaign_name="k", game_name="Warframe", reward_name=name, reward_id=rid)

        for rec in (record("Eski"), record("Eski"), record("Rare", "1"), record("Rare", "2"), record("Rare", "2")):
            self.store.append_claimed(rec)
        self.assertEqual([(r.reward_name, r.reward_id) for r in self.store.load_claimed_history()], [("Eski", ""), ("Rare", "1"), ("Rare", "2")])
        first, second = _reward("a", 60, 60), _reward("b", 120, 120)
        first.name = second.name = "Common"

        async def claim(*_: object) -> tuple[bool, str]:
            return True, ""

        self.prov.claim_reward = claim  # type: ignore[method-assign]
        self.rt.campaigns = [_campaign("c", "Rust", first, second)]
        for reward in (first, second):
            await self.engine._claim_single(self.rt, self.rt.campaigns[0], reward)
        self.assertEqual([r.reward_id for r in MinerEngine(store=self.store).claimed_history][-2:], ["a", "b"])


class SteamLibraryTests(FeatureCase):
    platform = "steam"

    def _steam_folder(self) -> Path:
        root = self.store.data_dir / "Steam"
        other = self.store.data_dir / "Baska Disk"
        for folder, games in ((root, {228980: "Steamworks Common Redistributables", 230410: "Warframe"}), (other, {359550: "Tom Clancy's Rainbow Six® Siege X"})):
            (folder / "steamapps").mkdir(parents=True)
            for appid, name in games.items():
                text = f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"UserConfig"\n\t{{\n\t\t"name"\t\t"ic"\n\t}}\n}}\n'
                (folder / "steamapps" / f"appmanifest_{appid}.acf").write_text(text, encoding="utf-8")
        path = str(other).replace("\\", "\\\\")
        (root / "steamapps" / "libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{path}"\n\t}}\n}}\n', encoding="utf-8")
        return root

    async def test_installed_games_are_matched_with_campaigns(self) -> None:
        self.engine._runtimes["twitch"].campaigns = [
            _campaign("r6", "Rainbow Six Siege"),
            _campaign("e", "Warframe").model_copy(update={"is_account_linked": False, "account_link_url": "https://example.com/l"}),
        ]
        with patch("dropminer.steam_library.steam_root", return_value=self._steam_folder()):
            library = await self.engine.refresh_steam_library("local")
        self.assertEqual([(g["add_as"], g["campaigns"], g["needs_link"]) for g in library["games"]], [("Rainbow Six Siege", 1, False), ("Warframe", 1, True)])
        self.assertEqual(library["games"][1]["link_url"], "https://example.com/l")
        self.assertEqual(len(MinerEngine(store=self.store).get_steam_library()["games"]), 2)  # yeniden başlayınca durur
        with patch("dropminer.steam_library.steam_root", return_value=None), self.assertRaisesRegex(ProviderError, "bulunamadı"):
            await self.engine.refresh_steam_library("local")

    async def test_account_library_uses_the_saved_session_and_never_leaks_it(self) -> None:
        self.prov.session_data = {"steam_login_secure": "76561198000000001%7C%7Cgizli.anahtar"}
        seen: list[httpx.Request] = []
        answer = httpx.Response(200, json={"response": {"games": [
            {"appid": 730, "name": "Counter-Strike 2", "playtime_forever": 90}, {"appid": 1, "name": ""}, {"appid": 2437170, "name": "SMITE 2"},
        ]}})

        def reply(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return answer

        self.prov.get_client = lambda: _REAL_CLIENT(transport=httpx.MockTransport(reply))  # type: ignore[method-assign]
        library = await self.engine.refresh_steam_library("account")
        self.assertEqual([g["add_as"] for g in library["games"]], ["Counter-Strike", "SMITE 2"])
        self.assertEqual((seen[0].url.host, seen[0].url.params["access_token"]), ("api.steampowered.com", "gizli.anahtar"))
        answer = httpx.Response(401, text="Unauthorized")
        with self.assertRaisesRegex(ProviderError, "süresi dolmuş"):
            await self.engine.refresh_steam_library("account")
        self.assertEqual(len(self.engine.get_steam_library()["games"]), 2)  # okunamayınca eski liste korunur
        self.assertNotIn("gizli", json.dumps([self.engine.get_logs(50), self.engine.steam_library]))
        self.rt.status.account = PlatformAccount(platform="steam")
        with self.assertRaisesRegex(ProviderError, "giriş yapın"):
            await self.engine.refresh_steam_library("account")

    def test_library_endpoints(self) -> None:
        with TestClient(create_app(self.engine)) as client, patch("dropminer.steam_library.steam_root", return_value=self._steam_folder()):
            self.assertEqual(client.get("/api/steam/library").json()["games"], [])
            self.assertEqual(len(client.post("/api/steam/library/refresh", json={"source": "local"}).json()["games"]), 2)
            self.assertEqual(client.post("/api/steam/library/refresh", json={"source": "account"}).status_code, 400)
            self.assertEqual(client.post("/api/steam/library/refresh", json={"source": "x"}).status_code, 422)

    async def test_unfinishable_drops_are_skipped(self) -> None:
        camp = _campaign("a", "A", _reward("uzun", 90), _reward("kisa", 100, 60), hours=1)
        late = _campaign("b", "B", _reward("gec", 61), hours=1)
        cfg = AppConfig()
        self.assertEqual([c.id for c in select_candidate_campaigns([camp, late], cfg)], ["a"])
        self.assertEqual(self.engine._next_reward(camp).id, "kisa")
        cfg.skip_unfinishable = False
        self.assertEqual(len(select_candidate_campaigns([camp, late], cfg)), 2)


class ScheduleTests(FeatureCase):
    def test_sleep_window_crosses_midnight(self) -> None:
        self.engine.update_config({"sleep_enabled": True, "sleep_start": "23:30", "sleep_end": "07:00", "timezone": "Europe/Istanbul"})
        tz = ZoneInfo("Europe/Istanbul")
        for hour, minute, expect in ((23, 29, None), (23, 30, 13), (3, 0, 12), (6, 59, 12), (7, 0, None)):
            until = self.engine.sleep_until(datetime(2026, 5, 12, hour, minute, tzinfo=tz))
            self.assertEqual(until and (until.day, until.hour), expect and (expect, 7))
        for bad in ({"timezone": "Mars/Olympus"}, {"sleep_start": "25:00"}):
            with self.assertRaises(ValueError):
                self.engine.update_config(bad)

    async def test_accounts_pause_and_resume_with_the_window(self) -> None:
        await self.engine.start_platform("twitch")
        until = datetime.now().astimezone() + timedelta(hours=2)
        with patch.object(self.engine, "sleep_until", return_value=until):
            await self.engine._apply_sleep_window()
            self.assertFalse(self.rt.status.running)
            self.assertIn("Uyku saati", self.rt.status.status_message)
            await self.engine.start_platform("twitch")  # elle başlatılan hesap uyku bitene kadar yeniden durdurulmaz
            await self.engine._apply_sleep_window()
            self.assertTrue(self.rt.status.running)
            await self.engine.stop_platform("twitch")
            self.rt.status.paused_until = "x"
        with patch.object(self.engine, "sleep_until", return_value=None):
            await self.engine._apply_sleep_window()
        self.assertTrue(self.rt.status.running)
        self.assertIsNone(self.rt.status.paused_until)
        await self.engine.stop_all()

    async def test_daily_sweep_claims_once_even_when_not_mining(self) -> None:
        claims: list[str] = []

        async def claim(_camp: DropCampaign, reward: object) -> tuple[bool, str]:
            claims.append(reward.id)  # type: ignore[attr-defined]
            return True, "ok"

        self.prov.claim_reward = claim  # type: ignore[method-assign]
        self.campaigns = [_campaign("a", "A", _reward("hazir", 60, 60))]
        await self.engine._run_scheduled_jobs()
        await self.engine._run_scheduled_jobs()
        self.assertEqual(claims, ["hazir"])

    async def test_reward_the_platform_keeps_offering_is_counted_once(self) -> None:
        async def claim(*_: object) -> tuple[bool, str]:
            return True, "ok"

        self.prov.claim_reward = claim  # type: ignore[method-assign]
        for _ in range(3):
            self.campaigns = [_campaign("a", "A", _reward("hazir", 60, 60))]
            self.rt.claim_cooldowns.clear()
            await self.engine.refresh_campaigns("twitch")
        self.assertEqual((len(self.engine.claimed_history), self.engine._today().drops_claimed, len(self.notes)), (1, 1, 1))

    async def test_reward_that_needs_a_linked_account_waits(self) -> None:
        async def claim(*_: object) -> tuple[bool, str]:
            return False, "bağlı değil"

        self.prov.claim_reward = claim  # type: ignore[method-assign]
        camp = _campaign("a", "A", _reward("hazir", 60, 60))
        camp.is_account_linked, camp.account_link_url = False, "https://example.com/link"
        self.campaigns = [camp]
        for _ in range(2):
            self.rt.claim_cooldowns.clear()
            await self.engine.refresh_campaigns("twitch")
        self.assertEqual([n["event"] for n in self.notes], ["needs_link"])
        self.assertFalse(camp.rewards[0].is_claimed)

    async def test_daily_summary_is_sent_once_after_its_time(self) -> None:
        self.engine.update_config({"daily_summary": True, "daily_summary_time": "00:00", "daily_claim_sweep": False})
        await self.engine._run_scheduled_jobs()
        await self.engine._run_scheduled_jobs()
        self.assertEqual([n["event"] for n in self.notes], ["summary"])

    def test_repeated_history_rows_are_cleaned_up(self) -> None:
        row = {"platform": "twitch", "campaign_name": "c", "game_name": "g", "reward_name": "r"}
        self.store.save_json("claimed_history.json", [row, row, {**row, "reward_name": "r2"}])
        self.assertEqual([r.reward_name for r in self.store.load_claimed_history()], ["r", "r2"])


class PointsTests(FeatureCase):
    async def test_points_channel_is_the_fallback_unless_the_account_mines_drops_only(self) -> None:
        self.live = [_channel("a", "Chess")]
        self.engine.update_account_settings("twitch", {"mode": "drops"})
        self.assertFalse(await self.engine._start_points_watch(self.rt))
        self.engine.update_account_settings("twitch", {"mode": "drops_points"})
        self.assertTrue(await self.engine._start_points_watch(self.rt))
        session = self.rt.status.watch_session
        self.assertEqual((session.purpose, session.campaign_id, session.channel.login), ("points", None, "a"))
        self.rt.campaigns = [_campaign("c", "Chess")]
        ordered = self.engine._watch_order(self.rt)
        self.assertGreater(self.engine._session_rank(session, ordered, self.engine._ranks(self.rt, ordered)), (0, 1))
        self.engine.update_account_settings("twitch", {"mode": "points"})
        self.assertEqual(self.engine._watch_order(self.rt), [])

    async def test_streaks_are_collected_one_channel_after_another(self) -> None:
        self.live = [_channel(x, "Chess") for x in ("a", "b")]
        for ch in self.live:
            ch.stream_id = f"s-{ch.login}"
        await self.engine._start_points_watch(self.rt)
        session = self.rt.status.watch_session
        self.assertIsNone(await self.engine._review_points_session(self.rt, session))
        self.prov._on_realtime_message(
            "community-points-user-v1", "1",
            {"type": "points-earned", "data": {"channel_id": "id-a", "point_gain": {"total_points": 450, "reason_code": "WATCH_STREAK"}, "balance": {"balance": 1450}}},
        )
        self.assertEqual(await self.engine._review_points_session(self.rt, session), 0.0)
        await self.engine._start_points_watch(self.rt)
        self.assertEqual(self.started, ["a", "b"])
        self.rt.session_started_mono -= 601  # bildirim gelmese de süre dolunca seri tamam sayılır
        await self.engine._review_points_session(self.rt, self.rt.status.watch_session)
        self.assertEqual(self.rt.streaks_done, {"s-a", "s-b"})
        row = self.engine.get_points()["accounts"][0]["channels"][0]
        self.assertEqual((row["login"], row["balance"], row["earned"]), ("a", 1450, 450))

    async def test_second_channel_avoids_the_main_one_and_drop_channels(self) -> None:
        self.live = [_channel("main", "Rust"), _channel("drop", "Rust"), _channel("puan", "Chess")]
        self.rt.campaigns = [_campaign("c", "Rust")]
        self.engine._begin_session(self.rt, self.live[0], self.rt.campaigns[0], manual=False, status_message="")
        await self.engine._sync_side_watch(self.rt)
        self.assertEqual(self.side, [])  # varsayılan kapalı
        self.engine.config.twitch_second_channel = True
        await self.engine._sync_side_watch(self.rt)
        self.assertEqual((self.side, self.rt.status.side_channel.login), (["puan"], "puan"))
        self.engine.config.twitch_second_channel = False
        await self.engine._sync_side_watch(self.rt)
        self.assertIsNone(self.rt.status.side_channel)

    async def test_raid_is_joined_once_and_followed_while_collecting_points(self) -> None:
        joined: list[str] = []

        async def join(raid_id: str) -> bool:
            joined.append(raid_id)
            return True

        self.prov.join_raid = join  # type: ignore[method-assign]
        self.live = [_channel("a", "Chess")]
        await self.engine._start_points_watch(self.rt)
        for _ in range(3):
            self.prov._on_realtime_message("raid", "id-a", {"type": "raid_update_v2", "raid": {"id": "r1", "target_login": "Hedef"}})
            await self.engine._follow_raids(self.rt)
        self.assertEqual((joined, self.rt.points_target), (["r1"], "hedef"))

    async def test_reward_codes_are_read_from_notifications(self) -> None:
        def note(nid: str, kind: str, body: str) -> dict[str, object]:
            return {"node": {"id": nid, "type": f"quests_viewer_reward_campaign_{kind}", "body": body, "createdAt": "2026-12-26T00:00:00Z", "actions": [{"url": "https://example.com/redeem"}]}}

        notes = [note("1", "earned_code", "You received a reward for : Kar Oku! Click here to redeem: AB12C-DE34F,."), note("2", "earned_badge", "You’ve earned the badge!")]

        async def gql(_: object) -> dict[str, object]:
            return {"data": {"currentUser": {"notifications": {"edges": notes}}}}

        self.prov._gql_request = gql  # type: ignore[method-assign]
        await self.engine._collect_codes(self.rt)
        self.assertEqual(self.notes, [])  # ilk okumada eski kodlar için bildirim gitmez
        notes.append(note("3", "earned_code", "You received a reward for : Yeni! Click here to redeem: ZZ99,."))
        await self.engine._collect_codes(self.rt)
        self.assertEqual([(c["title"], c["code"], c["url"]) for c in self.engine.get_codes()][:1], [("Kar Oku", "AB12C-DE34F", "https://example.com/redeem")])
        self.assertEqual(sorted(c["code"] for c in self.engine.get_codes()), ["AB12C-DE34F", "ZZ99"])
        self.assertEqual([n["event"] for n in self.notes], ["code"])


class TwitchClaimTests(FeatureCase):
    async def test_ok_answer_for_an_unlinked_account_is_checked(self) -> None:
        claimed = False

        async def gql(op: dict[str, object]) -> dict[str, object]:
            if op["operationName"] == "Inventory":
                drops = [{"id": "r", "self": {"isClaimed": claimed}}]
                return {"data": {"currentUser": {"inventory": {"dropCampaignsInProgress": [{"timeBasedDrops": drops}]}}}}
            return {"data": {"claimDropRewards": {"status": "ELIGIBLE_FOR_ALL", "isUserAccountConnected": False}}}

        self.prov._gql_request = gql  # type: ignore[method-assign]
        camp = _campaign("a", "A", _reward("r", 60, 60))
        self.assertTrue((await self.prov.claim_reward(camp, camp.rewards[0]))[0])
        camp.is_account_linked, camp.account_link_url = False, "https://example.com/link"
        self.assertFalse((await self.prov.claim_reward(camp, camp.rewards[0]))[0])
        claimed = True
        self.assertTrue((await self.prov.claim_reward(camp, camp.rewards[0]))[0])

    async def test_campaign_streamer_playing_another_game_is_not_used(self) -> None:
        async def listed(_camp: DropCampaign) -> list[LiveChannel]:
            return [_channel("s", "Baska Oyun")]

        self.prov._read_listed = listed  # type: ignore[method-assign]
        self.assertEqual(await TwitchProvider.find_live_channels(self.prov, _campaign("a", "A", acl=("s",))), [])


class KickDailyRewardTests(FeatureCase):
    platform = "kick"

    async def _run(self, *answers: httpx.Response) -> list[str]:
        calls: list[str] = []
        queue = list(answers)

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(f"{req.method} {req.url.path}")
            return queue.pop(0)

        self.prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        self.rt.daily_reward_due = 0.0
        await self.engine._run_scheduled_jobs()
        return calls

    async def test_reward_is_off_by_default_and_claimed_only_when_ready(self) -> None:
        self.assertIsInstance(self.prov, KickProvider)
        self.engine.config.daily_claim_sweep = False
        self.assertEqual(await self._run(), [])
        self.engine.config.kick_daily_reward = True

        def challenge(status: str) -> httpx.Response:
            row = {"id": "g1", "recurrence": "daily", "status": status, "condition": {"progress": 20, "threshold": 60}, "window": {"ends_at": "2026-12-28T00:00:00Z"}}
            return httpx.Response(200, json={"data": [row]})

        self.assertEqual(await self._run(challenge("in_progress")), ["GET /api/v1/gamification/challenges"])
        self.assertEqual(self.rt.status.daily_reward["progress"], 20)
        calls = await self._run(challenge("claimable"), httpx.Response(200, json={"data": {"winner": {"display_label": "Rozet"}}}))
        self.assertEqual(calls[1], "POST /api/v1/gamification/challenges/g1/claim")
        self.assertEqual((self.rt.status.daily_reward["status"], self.notes[0]["message"]), ("claimed", "Rozet"))
        await self._run(httpx.Response(403, json={}))
        self.assertGreater(self.rt.daily_reward_due - time.monotonic(), 20_000)  # reddedilince zorlanmaz
        self.assertIsNone(self.prov.pending_challenge)

    async def test_balance_increase_counts_as_earned(self) -> None:
        self.live = [_channel("a", "Chess")]
        self.rt.points_pool = self.live
        for balance in (100, 110, 60):
            self.prov.emit("points_balance", channel_id="id-a", balance=balance)
        row = self.engine.points["kick"]["a"]
        self.assertEqual((row.balance, row.earned, self.rt.status.channel_points_earned), (60, 10, 10))


class NotifierTests(unittest.IsolatedAsyncioTestCase):
    async def test_ntfy_and_json_webhook(self) -> None:
        sent: list[tuple[str, dict[str, object], str | None]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            sent.append((str(req.url), json.loads(req.content), req.headers.get("authorization")))
            return httpx.Response(200)

        def client(**_: object) -> httpx.AsyncClient:
            return _REAL_CLIENT(transport=httpx.MockTransport(handler))

        with patch("dropminer.notifications.httpx.AsyncClient", client):
            ok = await Notifier().notify(event="drop", title="Ödül", message="**Oyun** şapka", ntfy_url="https://ntfy.sh/konu", ntfy_token="t", json_webhook_url="https://hook.test/x")
            bad = await Notifier().notify(title="x", message="y", ntfy_url="ntfy.sh/konu", json_webhook_url="ftp://x")
        self.assertEqual((ok, bad[0]), ((True, None), False))
        self.assertEqual(sent[0], ("https://ntfy.sh", {"topic": "konu", "title": "Ödül", "message": "Oyun şapka"}, "Bearer t"))
        self.assertEqual((sent[1][0], sent[1][1]["event"], sent[1][1]["message"]), ("https://hook.test/x", "drop", "Oyun şapka"))


class ApiTests(unittest.TestCase):
    def test_account_queue_points_and_code_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))
            rt = engine._runtimes["twitch"]
            rt.status.account = rt.provider.account = PlatformAccount(platform="twitch", authenticated=True, user_id="1", username="u")
            rt.campaigns = [_campaign(c, c.upper(), hours=h) for c, h in (("a", 3), ("b", 4), ("c", 5))]
            client = TestClient(create_app(engine))
            order = lambda res: [row["campaign_id"] for row in res.json()["up_next"]["twitch"]]  # noqa: E731
            self.assertEqual(order(client.post("/api/accounts/twitch/up-next", json={"action": "next", "campaign_id": "c"})), ["c", "a", "b"])
            self.assertEqual(order(client.post("/api/accounts/twitch/up-next", json={"action": "move", "campaign_id": "c", "direction": 1})), ["a", "c", "b"])
            self.assertEqual(order(client.post("/api/accounts/twitch/up-next", json={"action": "reset"})), ["a", "b", "c"])
            self.assertEqual(client.post("/api/accounts/twitch/up-next", json={"action": "next", "campaign_id": "yok"}).status_code, 400)

            url = "/api/accounts/twitch/settings"
            self.assertEqual(client.put(url, json={"mode": "points"}).json()["settings"]["mode"], "points")
            self.assertGreaterEqual(client.put(url, json={"mode": "olmayan"}).status_code, 400)
            self.assertGreaterEqual(client.put("/api/accounts/yok/settings", json={}).status_code, 400)
            self.assertEqual(engine.account_settings("twitch").mode, "points")
            self.assertEqual([a["platform"] for a in client.get("/api/points").json()["accounts"]], ["twitch"])
            self.assertEqual(client.get("/api/codes").json()["codes"], [])


    def test_debug_dump_hides_every_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))
            engine.update_config(
                {"discord_webhook_url": "https://gizli.test/1", "telegram_bot_token": "gizli2", "ntfy_url": "https://gizli.test/3",
                 "ntfy_token": "gizli4", "json_webhook_url": "https://gizli.test/5", "proxy_url": "http://u:gizli6@vekil.test"}
            )
            self.assertNotIn("gizli", json.dumps(engine.get_debug_dump(), default=str))


class OidcTests(unittest.TestCase):
    ISSUER = "https://id.test"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = RuntimeEnv(data_dir=Path(tmp.name), oidc_issuer=self.ISSUER, oidc_client_id="panel", oidc_client_secret="s", oidc_allowed=["ben@example.com"])
        self.app = create_app(MinerEngine(store=LocalStore(Path(tmp.name)), runtime_env=self.env))
        self.claims: dict[str, object] = {}
        self.forms: list[dict[str, list[str]]] = []

    def _handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"issuer": self.ISSUER, "authorization_endpoint": f"{self.ISSUER}/auth", "token_endpoint": f"{self.ISSUER}/token"})
        self.forms.append(parse_qs(req.content.decode()))
        body = base64.urlsafe_b64encode(json.dumps(self.claims).encode()).decode().rstrip("=")
        return httpx.Response(200, json={"id_token": f"h.{body}.s"})

    def _login(self, **claims: object) -> tuple[TestClient, httpx.Response]:
        client = TestClient(self.app, follow_redirects=False)
        with patch("dropminer.web.oidc.httpx.AsyncClient", lambda **_: _REAL_CLIENT(transport=httpx.MockTransport(self._handler))):
            query = parse_qs(urlsplit(client.get("/api/panel-auth/oidc/login").headers["location"]).query)
            self.claims = {"iss": self.ISSUER, "aud": "panel", "exp": time.time() + 60, "nonce": query["nonce"][0], "sub": "7", "email": "ben@example.com", "email_verified": True, **claims}
            state = str(claims.get("_state") or query["state"][0])
            return client, client.get("/api/panel-auth/oidc/callback", params={"code": "c", "state": state})

    def test_allowed_user_gets_a_session(self) -> None:
        self.assertEqual(TestClient(self.app).get("/api/state").status_code, 401)
        client, answer = self._login()
        self.assertEqual(answer.headers["location"], "/")
        self.assertEqual(client.get("/api/state").status_code, 200)
        self.assertTrue(self.forms[0]["code_verifier"][0])

    def test_everyone_else_is_refused(self) -> None:
        cases = {"yabancı": {"email": "biri@example.com"}, "doğrulanmamış e-posta": {"email_verified": False}, "nonce": {"nonce": "x"}, "aud": {"aud": "baska"}, "süre": {"exp": 1}, "iss": {"iss": "https://kotu.test"}, "state": {"_state": "x"}}
        for name, claims in cases.items():
            with self.subTest(name):
                client, answer = self._login(**claims)
                self.assertIn("login_error", answer.headers["location"])
                self.assertEqual(client.get("/api/state").status_code, 401)

    def test_empty_password_never_works_and_allow_list_is_required(self) -> None:
        self.assertEqual(TestClient(self.app).post("/api/panel-auth/login", json={"password": ""}).status_code, 401)
        self.env.oidc_allowed = []
        self.assertFalse(self.env.oidc_enabled)


if __name__ == "__main__":
    unittest.main()
