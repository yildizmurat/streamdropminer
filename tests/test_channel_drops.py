"""Twitch'te yalnızca belirli kanallarda ilerleyen ödüller: canlı kanal arama, öncelik, hatırlama ve panel ucu."""

from __future__ import annotations

import copy
import unittest
from typing import Any

from fastapi.testclient import TestClient

from dropminer.engine import MinerEngine, rank_campaigns, select_candidate_campaigns
from dropminer.models import AppConfig, DropCampaign, LiveChannel, PlatformAccount
from dropminer.providers.base import AuthRequiredError, ProviderError
from dropminer.providers.twitch import TwitchProvider
from dropminer.web.server import create_app
from tests.test_features import FeatureCase
from tests.test_realtime import _campaign, _channel
from tests.test_regressions import _make, _status


def _names(count: int) -> tuple[str, ...]:
    return tuple(f"k{i}" for i in range(count))


class FakeTwitch:
    """Toplu kanal sorgusunu yanıtlar; `live` yayındaki kanalların oyunudur."""

    def __init__(self, live: dict[str, str]) -> None:
        self.live = live
        self.batches: list[int] = []
        self.errors: list[Exception] = []

    async def __call__(self, ops: Any) -> Any:
        ids = ops["variables"]["ids"]
        self.batches.append(len(ids))
        if self.errors:
            raise self.errors.pop(0)
        users: list[Any] = [None]  # kapatılmış hesaplar boş döner
        for uid in ids:
            login = uid.removeprefix("id-")
            game = self.live.get(login)
            stream = {"id": "1", "viewersCount": len(login), "game": {"id": game, "name": game} if game else None}
            users.append({"id": uid, "login": login, "displayName": login.upper(), "stream": stream if login in self.live else None})
        return {"data": {"users": users}}


class ChannelSearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.prov = _make("twitch", _status(200))
        self.twitch = self.prov._gql_request = FakeTwitch({"k1": "9", "k130": "5", "k7777": "5"})

    async def test_every_channel_of_a_long_list_is_checked(self) -> None:
        self.twitch.live["k840"] = "5"
        camp = _campaign("c", "5", acl=_names(855))
        self.assertEqual({c.login for c in await self.prov.find_live_channels(camp)}, {"k130", "k840"})
        self.assertEqual(sorted(self.twitch.batches), [55, *[100] * 8])
        await self.prov.list_campaign_channels(camp, 2000)
        self.assertEqual(len(self.twitch.batches), 9)  # hemen ardından gelen soru yeni istek üretmez

    async def test_channels_giving_the_drop_come_first(self) -> None:
        rows = await self.prov.list_campaign_channels(_campaign("c", "5", acl=_names(200)), 200)
        self.assertEqual([(c.login, c.is_live) for c in rows[:3]], [("k130", True), ("k1", True), ("k0", False)])
        self.assertEqual(len(rows), 200)
        self.assertTrue(all(c.acl_based for c in rows))

    async def test_a_failed_part_does_not_hide_the_rest(self) -> None:
        self.twitch.errors = [ProviderError("yoğun")]
        camp = _campaign("c", "5", acl=_names(200))
        self.assertEqual([c.login for c in await self.prov.find_live_channels(camp)], ["k130"])

    async def test_refused_bulk_query_falls_back_to_single_lookups(self) -> None:
        self.twitch.errors = [ProviderError("kapalı")] * 2
        asked: list[int] = []

        async def info(logins: list[str], limit: int = 60) -> list[LiveChannel]:
            asked.append(min(len(logins), limit))
            return [_channel("k3", "5")]

        self.prov._bulk_stream_info = info
        self.assertEqual([c.login for c in await self.prov.find_live_channels(_campaign("c", "5", acl=_names(200)))], ["k3"])
        self.assertEqual(asked, [200])

    async def test_ended_session_is_reported(self) -> None:
        self.twitch.errors = [AuthRequiredError("bitti")]
        with self.assertRaises(AuthRequiredError):
            await self.prov.find_live_channels(_campaign("c", "5", acl=_names(200)))


class ScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [_campaign("genel", "Rust", hours=2), _campaign("ozel", "R6", acl=("a",), hours=90), _campaign("genel2", "R6", hours=50)]

    def _order(self, **config: Any) -> list[str]:
        return [c.id for c in select_candidate_campaigns(self.rows, AppConfig(**config))]

    def test_scope_decides_the_order(self) -> None:
        self.assertEqual(self._order(), ["ozel", "genel", "genel2"])
        self.assertEqual(self._order(twitch_drop_scope="all"), ["genel", "genel2", "ozel"])
        self.assertEqual(self._order(twitch_drop_scope="streamers_only"), ["ozel"])
        self.assertEqual(self._order(twitch_drop_scope="general_only"), ["genel", "genel2"])
        self.assertEqual(self._order(kick_drop_scope="streamers_only"), ["ozel", "genel", "genel2"])  # Kick ayarı Twitch'i etkilemez

    def test_game_list_still_comes_first(self) -> None:
        self.assertEqual(self._order(priority_games=["Rust"]), ["genel", "ozel", "genel2"])

    def test_general_campaign_of_the_same_game_is_not_pulled_forward(self) -> None:
        ordered = select_candidate_campaigns(self.rows, AppConfig())
        ranks = rank_campaigns(ordered, split=True)
        self.assertLess(ranks["ozel"], ranks["genel"])
        self.assertLess(ranks["genel"], ranks["genel2"])
        self.assertEqual(rank_campaigns(ordered)["genel2"][0], rank_campaigns(ordered)["ozel"][0])


def _raw(cid: str, *channels: str, hours: float = 24, minutes: int = 0) -> dict[str, Any]:
    camp = _campaign(cid, "R6", hours=hours)
    return {
        "id": cid, "name": cid, "status": "ACTIVE", "startAt": camp.starts_at, "endAt": camp.ends_at, "game": {"id": "R6", "name": "R6"},
        "self": {"isAccountConnected": True},
        "allow": {"isEnabled": bool(channels), "channels": [{"id": f"id-{x}", "name": x, "displayName": x} for x in channels] or None},
        "timeBasedDrops": [{
            "id": f"{cid}-r", "name": "Kasa", "startAt": camp.starts_at, "endAt": camp.ends_at, "requiredMinutesWatched": 60,
            "benefitEdges": [], "self": {"currentMinutesWatched": minutes, "isClaimed": False},
        }],
    }


class RememberTests(FeatureCase):
    """Twitch kanala özel kampanyayı yalnızca yayıncı canlıyken bildirir."""

    def _connect(self, prov: Any, on_air: dict[str, dict[str, Any]]) -> None:
        prov.account = PlatformAccount(platform="twitch", authenticated=True, user_id="1", username="u")

        async def scan(_sort: str, _seen: set[str]) -> None:
            prov._scan.found_on.update(dict.fromkeys(on_air, "1"))

        async def games(*_: object) -> None:
            return None

        async def read(_ids: list[str]) -> None:
            prov._found_raw.update(copy.deepcopy(on_air))

        async def gql(ops: Any) -> Any:
            return {"data": {"currentUser": {"inventory": {}, "dropCampaigns": None}}}

        prov._scan_streams, prov._scan_games, prov._read_found_campaigns, prov._gql_request = scan, games, read, gql
        prov.fetch_campaigns = TwitchProvider.fetch_campaigns.__get__(prov)

    async def test_channel_only_campaign_survives_a_restart(self) -> None:
        self._connect(self.prov, {"ozel": _raw("ozel", "a", minutes=30), "genel": _raw("genel")})
        self.assertEqual({c.id for c in await self.engine.refresh_campaigns("twitch")}, {"ozel", "genel"})
        saved = self.store.load_json("campaign_memory.json", {})
        self.assertEqual(list(saved["twitch"]), ["ozel"])
        self.assertNotIn("self", saved["twitch"]["ozel"]["timeBasedDrops"][0])

        again = MinerEngine(store=self.store)
        self.addAsyncCleanup(again.shutdown)
        self._connect(again._runtimes["twitch"].provider, {})
        camp = (await again.refresh_campaigns("twitch"))[0]
        self.assertEqual((camp.id, camp.allowed_channel_logins, camp.is_account_linked), ("ozel", ["a"], True))

    async def test_ended_campaign_and_signed_out_account_are_forgotten(self) -> None:
        self.prov.remembered = {"eski": _raw("eski", "a", hours=-1), "yeni": _raw("yeni", "a")}
        self._connect(self.prov, {})
        self.assertEqual([c.id for c in await self.engine.refresh_campaigns("twitch")], ["yeni"])
        self.assertEqual(list(self.store.load_json("campaign_memory.json", {})["twitch"]), ["yeni"])
        await self.engine.logout_platform("twitch")
        self.assertEqual(self.store.load_json("campaign_memory.json", {}), {})


class ChannelPoolTests(FeatureCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.live = {"k130": "R6", "k840": "R6", "k2": "Chess", "r1": "Rust", "r2": "Rust"}

        async def listed(camp: DropCampaign) -> list[LiveChannel]:
            return [_channel(x, self.live[x], acl=True) for x in camp.allowed_channel_logins if x in self.live]

        async def find(camp: DropCampaign) -> list[LiveChannel]:
            rows = await self.prov._listed_live(camp) if not camp.is_general else [_channel(x, g) for x, g in self.live.items()]
            return [c for c in rows if c.game_name == camp.game_name]

        self.prov._read_listed, self.prov.find_live_channels = listed, find
        self.prov.list_campaign_channels = TwitchProvider.list_campaign_channels.__get__(self.prov)
        self.camp = _campaign("ozel", "R6", acl=_names(855))
        self.rt.campaigns = [self.camp, _campaign("genel", "Rust")]

    async def test_long_list_leaves_room_for_other_games(self) -> None:
        await self.engine._collect_channel_pool(self.rt)
        pool = self.rt.tracked_channels
        self.assertEqual(len(pool), self.engine._pool_limit(self.rt))
        self.assertTrue({"k130", "k840", "r1", "r2"} <= set(pool))
        self.assertFalse(pool["r1"].acl_based)
        self.assertEqual(self.engine.get_state_snapshot()["live_channels"], {"twitch": {"ozel": 2}})

    async def test_only_live_streamer_of_a_short_list_is_watched_first(self) -> None:
        started: list[str] = []

        async def start(channel: LiveChannel, _camp: DropCampaign | None) -> bool:
            started.append(channel.login)
            return True

        self.prov.start_watch = start
        self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
        self.assertIn(started[0], ("k130", "k840"))
        self.live = {"r1": "Rust"}  # özel kanalların hepsi kapandı: beklemek yerine genel kampanya izlenir
        self.prov._scan.live.clear()
        self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
        self.assertEqual(started[-1], "r1")
        self.assertEqual(self.camp.live_channels, 0)

    async def test_panel_lists_channels_with_live_ones_first(self) -> None:
        listing = TestClient(create_app(self.engine), base_url="http://127.0.0.1")
        campaign = next(c for c in listing.get("/api/campaigns").json()["campaigns"] if c["id"] == "ozel")
        self.assertEqual(campaign["channel_count"], 855)
        self.assertNotIn("allowed_channels", campaign)  # liste yüzlerce kanal; yalnızca pencere açılınca istenir
        body = listing.get("/api/campaigns/ozel/channels", params={"platform": "twitch"}).json()
        self.assertEqual((body["live"], body["total"], body["error"]), (2, 855, ""))
        self.assertEqual([(r["login"], r["gives_drops"], r["is_live"]) for r in body["channels"][:4]],
                         [("k130", True, True), ("k840", True, True), ("k2", False, True), ("k0", False, False)])
        self.assertEqual(listing.get("/api/campaigns/yok/channels", params={"platform": "twitch"}).status_code, 404)

    async def test_list_is_shown_even_when_the_platform_does_not_answer(self) -> None:
        async def broken(*_: object) -> list[LiveChannel]:
            raise ProviderError("yanıt yok")

        self.prov.list_campaign_channels = broken
        body = await self.engine.get_campaign_channels("twitch", "ozel")
        self.assertEqual((body["live"], body["total"], body["error"]), (0, 855, "yanıt yok"))

    async def test_adding_all_channels_starts_with_live_ones(self) -> None:
        await self.engine.get_campaign_channels("twitch", "ozel")
        added = self.engine.add_campaign_to_queue("twitch", "ozel")
        self.assertEqual({q.channel for q in added[:2]}, {"k130", "k840"})


if __name__ == "__main__":
    unittest.main()
