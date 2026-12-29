"""Otomatik ödül alma: VK Video Live kampanyaları, SOOP envanteri ve motorun alma kuralları."""

from __future__ import annotations

import asyncio
import json
import time
import unittest
from typing import Any
from urllib.parse import quote

import httpx

from dropminer.models import CampaignStatus, DropCampaign, DropReward, PlatformAccount, RewardCode
from dropminer.providers.base import AuthRequiredError
from dropminer.providers.registry import PLATFORMS
from tests.test_features import FeatureCase
from tests.test_realtime import _channel
from tests.test_regressions import _http, _make

GAME = "oyun-1"


def _vk_raw(vk_id: str = "7", mode: str = "one_time", rules: tuple[int, ...] = (3600,), **info: Any) -> dict[str, Any]:
    now = int(time.time())
    ids = [f"{vk_id}{n}" for n in range(1, len(rules) + 1)]
    return {
        "data": {
            "id": vk_id, "title": "Kış ödülleri", "type": "category", "state": "in_progress", "rulesMode": mode, "ruleIds": ids,
            "startAt": now - 3600, "stopAt": now + 86400, "categoryId": GAME, "schedulePointsIds": [], **info,
        },
        "refs": {
            "dropCampaignRules": {
                rid: {
                    "data": {"id": rid, "watchingDuration": seconds, "productIds": [f"p{rid}"]},
                    "refs": {"dropCampaignProducts": {f"p{rid}": {"id": f"p{rid}", "title": f"Kasa {rid}", "logoUrl": "https://img.test/k.png"}}},
                }
                for rid, seconds in zip(ids, rules, strict=True)
            },
            "dropCampaignSchedulePoints": {},
        },
    }


class FakeVk:
    """VK Video Live'ın drop uçları; `account` sunucunun bildiği ilerlemedir."""

    def __init__(self, raw: dict[str, Any] | None = None) -> None:
        self.raw = raw or _vk_raw()
        self.account: dict[str, Any] = {"productRequestState": "product_request_state_unspecified"}
        self.claims: list[str | None] = []
        self.beats: list[tuple[str, str | None]] = []
        self.claim_status = 200
        self.beat_status = 200

    def watched(self, seconds: int, rule: str = "71", goal: int = 3600, state: str = "") -> None:
        self.account = {
            "dropCampaignProgress": {
                "currentRuleId": rule, "currentWatchingDuration": seconds, "goalWatchingDuration": goal, "goalReached": seconds >= goal,
            },
            "productRequestState": state,
        }

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, auth = req.url.path, req.headers.get("authorization")
        vk_id = self.raw["data"]["id"]
        refs = {"dropCampaigns": {vk_id: self.raw}, "categories": {GAME: {"id": GAME, "title": "Warface"}}}
        if path == "/v8/drop_campaign/relevant":
            return httpx.Response(200, json={"data": {"availableIds": [vk_id]}, "refs": refs})
        if path == f"/v8/drop_campaign/{vk_id}":
            return httpx.Response(200, json={"data": {"dropCampaignId": vk_id, **self.account}, "refs": refs})
        if path == f"/v8/drop_campaign/{vk_id}/random_channel":
            return httpx.Response(200, json={"data": {"channelUrl": "yayinci"}})
        if path == f"/v1/drop_campaign/{vk_id}/products_request" and req.method == "PUT":
            self.claims.append(auth)
            if self.claim_status != 200:
                return httpx.Response(self.claim_status, json={"error_description": "olmadı"})
            self.account["productRequestState"] = "new"
            return httpx.Response(200, json={"data": {"dropProgress": {"currentRule": {"request": {"state": "new"}}}}})
        if path.endswith("/heartbeat") and req.method == "PUT":
            self.beats.append((path, auth))
            return httpx.Response(self.beat_status, json={"data": {"nextRequestInterval": 45}})
        if path.endswith("/public_video_stream"):
            return httpx.Response(200, json={
                "isOnline": True, "id": "akis-9", "title": "drops", "category": {"id": GAME, "title": "Warface"},
                "count": {"viewers": 5}, "user": {"id": 1, "displayName": "Yayıncı"}, "data": [],
            })
        if req.url.host == "live.vkvideo.ru":
            return httpx.Response(200, text='{"blogUrl":"yayinci"}')
        return httpx.Response(404, json={})


def _vk(server: FakeVk, *, signed_in: bool = True) -> Any:
    prov = _make("vkvideo", server, {"cookie_header": f"theme=dark; auth={quote(json.dumps({'accessToken': 'bilet'}))}"})
    prov.account = PlatformAccount(platform="vkvideo", authenticated=signed_in)
    return prov


class VkCampaignTests(unittest.IsolatedAsyncioTestCase):
    async def test_official_campaigns_are_listed_without_an_account(self) -> None:
        campaigns = await _vk(FakeVk(), signed_in=False).fetch_campaigns()
        self.assertEqual([c.id for c in campaigns], ["vkc-7"])  # aynı oyunun "drops" başlıklı yayını ayrıca listelenmez
        camp = campaigns[0]
        self.assertEqual((camp.game_name, camp.game_id, camp.status), ("Warface", GAME, CampaignStatus.ACTIVE))
        self.assertEqual((camp.rewards[0].name, camp.rewards[0].required_minutes), ("Kasa 71", 60))
        self.assertFalse(camp.reports_progress)

    async def test_progress_becomes_a_claimable_reward(self) -> None:
        server = FakeVk()
        prov = _vk(server)
        server.watched(1500)
        camp = (await prov.fetch_campaigns())[0]
        reward = camp.rewards[0]
        self.assertTrue(camp.reports_progress)
        self.assertEqual((reward.current_minutes, reward.is_ready_to_claim), (25, False))
        server.watched(3600)
        self.assertEqual(await prov.refresh_progress([camp], await prov.resolve_channel("yayinci")), (True, {"vkc-7-71": 60}))
        self.assertTrue(reward.is_ready_to_claim)
        self.assertTrue((await prov.claim_reward(camp, reward))[0])
        self.assertEqual(server.claims, ["Bearer bilet"])  # belirteç `auth` çerezinden okunur
        self.assertTrue((await prov.fetch_campaigns())[0].rewards[0].is_claimed)

    async def test_claim_follows_the_state_the_site_reports(self) -> None:
        cases = {  # (tür, istek durumu) -> (alındı mı, alınabilir mi)
            ("one_time", ""): (False, True), ("one_time", "send_error"): (False, True),
            ("one_time", "new"): (True, False), ("one_time", "done"): (True, False),
            ("loop", "new"): (True, False), ("loop", "done"): (False, False),
        }
        for (mode, state), expected in cases.items():
            server = FakeVk(_vk_raw(mode=mode))
            server.watched(3600, state=state)
            reward = (await _vk(server).fetch_campaigns())[0].rewards[0]
            self.assertEqual((reward.is_claimed, reward.is_ready_to_claim), expected, (mode, state))
            self.assertEqual(reward.repeatable, mode == "loop")

    async def test_earlier_rules_count_as_done(self) -> None:
        server = FakeVk(_vk_raw(rules=(3600, 7200, 10800)))
        server.watched(600, rule="72", goal=7200)
        camp = (await _vk(server).fetch_campaigns())[0]
        self.assertEqual([r.is_claimed for r in camp.rewards], [True, False, False])
        self.assertEqual(camp.next_watchable_reward().id, "vkc-7-72")

    async def test_schedule_decides_whether_a_campaign_is_open(self) -> None:
        now = int(time.time())
        raw = _vk_raw(schedulePointsIds=["a", "b"])
        raw["refs"]["dropCampaignSchedulePoints"] = {
            "a": {"id": "a", "startAt": now - 900, "stopAt": now - 600}, "b": {"id": "b", "startAt": now + 600, "stopAt": now + 900},
        }
        self.assertEqual((await _vk(FakeVk(raw), signed_in=False).fetch_campaigns())[0].status, CampaignStatus.UPCOMING)

    async def test_refusals_are_reported(self) -> None:
        server = FakeVk()
        server.watched(3600)
        prov = _vk(server)
        camp = (await prov.fetch_campaigns())[0]
        server.claim_status = 409
        ok, message = await prov.claim_reward(camp, camp.rewards[0])
        self.assertFalse(ok)
        self.assertIn("olmadı", message)
        server.claim_status = 401
        with self.assertRaises(AuthRequiredError):
            await prov.claim_reward(camp, camp.rewards[0])

    async def test_watching_sends_the_heartbeat_at_the_requested_pace(self) -> None:
        server = FakeVk()
        prov = _vk(server)
        camp = (await prov.fetch_campaigns())[0]
        channel = (await prov.find_live_channels(camp))[0]
        self.assertTrue(camp.can_watch_on(channel))
        self.assertTrue(await prov.start_watch(channel, camp))
        await prov.tick_watch()
        await prov.tick_watch()
        self.assertEqual(server.beats, [("/v8/channel/yayinci/stream/akis-9/heartbeat", "Bearer bilet")])
        self.assertAlmostEqual(prov._heartbeat_due - time.monotonic(), 45, delta=2)
        prov._heartbeat_due, server.beat_status = 0.0, 500
        self.assertEqual(await prov.tick_watch(), (True, None))  # tek sinyal gitmedi diye izleme bırakılmaz
        prov._heartbeat_due, server.beat_status = 0.0, 401
        with self.assertRaises(AuthRequiredError):
            await prov.tick_watch()


def _item(n: int, **extra: Any) -> dict[str, Any]:
    return {
        "itemCodeIdx": n, "itemIdx": 100 + n, "itemName": f"Ödül {n}", "itemType": "1", "useFlag": "N", "renewFlag": "N",
        "expFlag": "N", "gameTitle": "PUBG", **extra,
    }


class FakeSoop:
    def __init__(self, *items: dict[str, Any]) -> None:
        self.items = list(items)
        self.status = 200
        self.used: list[dict[str, Any]] = []
        self.info: dict[str, Any] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "live.sooplive.com":
            rows = [{"user_id": "yayinci", "is_drops": 1, "category_name": "PUBG", "broad_no": 1}]
            return httpx.Response(200, json={"broad": rows if req.url.params.get("pageNo") == "1" else []})
        if self.status != 200:
            return httpx.Response(self.status, json={"result": -1, "message": "giriş gerekli"})
        body = json.loads(req.content)
        if req.url.path == "/api/get_drops_list.php":
            start = (body["pageNo"] - 1) * body["prePageNo"]
            return httpx.Response(200, json={"result": 1, "data": self.items[start:start + 20], "totalCount": str(len(self.items))})
        self.used.append(body)
        return httpx.Response(200, json={"result": 1, "data": {"itemType": "1", "itemCode": "KOD-1", "itemName": "Sandık", **self.info}})


def _soop(server: FakeSoop) -> Any:
    prov = _make("soop", server, {"cookie_header": "AuthTicket=x"})
    prov.account = PlatformAccount(platform="soop", authenticated=True)
    return prov


class SoopInventoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_waiting_rewards_are_offered(self) -> None:
        server = FakeSoop(
            _item(1), _item(2, useFlag="Y"), _item(3, renewFlag="Y"), _item(4, expFlag="Y", expDate="2020-01-01 00:00:00"),
            _item(5, expFlag="Y", expDate="2099-01-01 00:00:00"), _item(6, itemType="4", acctConn=False), _item(7, itemType="4", acctConn=True),
            *(_item(n, useFlag="Y") for n in range(10, 30)), _item(40),
        )
        campaigns = [c for c in await _soop(server).fetch_campaigns() if c.id.startswith("soop-storage")]
        found = {c.id: ([r.id for r in c.rewards], c.needs_link) for c in campaigns}
        self.assertEqual(found, {
            "soop-storage-pubg": (["soop-1:101", "soop-5:105", "soop-7:107", "soop-40:140"], False),
            "soop-storage-pubg-link": (["soop-6:106"], True),
        })
        self.assertTrue(all(r.is_ready_to_claim for c in campaigns for r in c.rewards))
        self.assertTrue(all(c.next_watchable_reward() is None for c in campaigns))  # izlenecek bir şey değil

    async def test_claiming_keeps_the_code(self) -> None:
        server = FakeSoop(_item(1))
        prov = _soop(server)
        camp = (await prov.fetch_campaigns())[-1]
        ok, message = await prov.claim_reward(camp, camp.rewards[0])
        self.assertTrue(ok)
        self.assertNotIn("KOD-1", message)  # kod günlüğe düşmez
        self.assertEqual(server.used, [{"itemCodeIdx": 1, "itemIdx": 101}])
        self.assertEqual([(c.title, c.code) for c in prov.claimed_codes], [("Sandık", "KOD-1")])

    async def test_in_game_and_out_of_stock_rewards_have_no_code(self) -> None:
        server = FakeSoop(_item(1, itemType="4", acctConn=True))
        prov = _soop(server)
        camp = (await prov.fetch_campaigns())[-1]
        server.info = {"itemType": "4"}
        self.assertTrue((await prov.claim_reward(camp, camp.rewards[0]))[0])
        server.info = {"renewFlag": "Y"}
        self.assertFalse((await prov.claim_reward(camp, camp.rewards[0]))[0])
        self.assertEqual(prov.claimed_codes, [])

    async def test_unreadable_inventory_does_not_stop_watching(self) -> None:
        server = FakeSoop()
        prov = _soop(server)
        server.status, logs = 401, []
        prov.log = lambda level, message: logs.append(level)
        for _ in range(2):
            self.assertEqual([c.id for c in await prov.fetch_campaigns()], ["soop-drops-pubg"])
        self.assertEqual(logs, ["WARNING"])  # aynı sorun her taramada yazılmaz


class EngineClaimTests(FeatureCase):
    platform = "vkvideo"

    def _camp(self, **reward: Any) -> DropCampaign:
        return DropCampaign(
            id="c", platform=self.platform, name="Kış", game_name="Warface", game_id="Warface", reports_progress=True,
            rewards=[DropReward(id="r", campaign_id="c", platform=self.platform, name="Kasa", required_minutes=60, **reward)],
        )

    def _claims(self, *codes: RewardCode) -> list[str]:
        asked: list[str] = []

        async def claim(_camp: DropCampaign, reward: DropReward) -> tuple[bool, str]:
            asked.append(reward.id)
            self.prov.claimed_codes.extend(codes)
            return True, "alındı"

        self.prov.claim_reward = claim  # type: ignore[method-assign]
        return asked

    async def test_repeatable_reward_is_recorded_every_time(self) -> None:
        asked = self._claims()
        for _ in range(2):
            self.rt.campaigns = [self._camp(claim_id="7", repeatable=True)]
            await self.engine._process_auto_claims(self.rt)
            self.rt.campaigns = [self._camp(claim_id="7", repeatable=True)]
            await self.engine._process_auto_claims(self.rt)  # platform henüz yeni tura geçmedi: hemen yeniden istenmez
            self.rt.claim_cooldowns.clear()
        self.assertEqual(len(asked), 2)
        self.assertEqual([r.reward_name for r in self.engine.claimed_history], ["Kasa", "Kasa"])

    async def test_code_from_a_claim_is_saved_and_announced(self) -> None:
        self._claims(RewardCode(id="soop:1", platform="soop", title="Sandık", code="KOD-1"))
        self.rt.campaigns = [self._camp(claim_id="7")]
        await self.engine._process_auto_claims(self.rt)
        self.assertEqual([c["code"] for c in self.engine.get_codes()], ["KOD-1"])
        self.assertEqual(self.store.load_json("reward_codes.json", [])[0]["code"], "KOD-1")
        self.assertEqual(self.prov.claimed_codes, [])
        self.assertIn("Kodlar", str(self.notes[0]["message"]))
        self.assertNotIn("KOD-1", str(self.notes) + str(self.engine.get_logs()))

    async def test_known_progress_is_not_watched_in_turns(self) -> None:
        camp = self._camp()
        self.rt.campaigns = [camp]
        self.engine._begin_session(self.rt, _channel("x", "Warface"), camp, manual=False, status_message="")
        session = self.rt.status.watch_session
        self.engine._count_watched(self.rt, session, 3 * 3600)
        self.assertEqual(self.engine._rounds(self.rt, camp), 0)
        now = time.monotonic()
        self.assertIsNone(await self.engine._review_session(self.rt, session, now))
        # Platform ilerlemeyi bildirdiği için duran sayaç fark edilir ve başka kanala geçilir
        stalled = now + self.engine.config.stall_rotate_minutes * 60 + 5
        self.assertEqual(await self.engine._review_session(self.rt, session, stalled), 0.0)
        self.assertIn("x", self.rt.skipped_channels)

    async def test_stopped_account_collects_during_the_daily_sweep(self) -> None:
        server = FakeVk()
        server.watched(3600)
        self.prov.session_data = {"token": "bilet"}
        _http(self.prov, server)
        self.prov.fetch_campaigns = type(self.prov).fetch_campaigns.__get__(self.prov)  # type: ignore[method-assign]
        self.assertFalse(self.rt.status.running)
        await self.engine._run_scheduled_jobs()
        self.assertEqual(server.claims, ["Bearer bilet"])
        self.assertEqual([r.reward_name for r in self.engine.claimed_history], ["Kasa 71"])

    async def test_switched_off_auto_claim_leaves_rewards_alone(self) -> None:
        asked = self._claims()
        self.engine.config = self.engine.config.model_copy(update={"auto_claim": False})
        self.campaigns = [self._camp(claim_id="7")]
        await self.engine.refresh_campaigns(self.platform)
        self.assertEqual(asked, [])
        self.assertEqual(self.rt.status.ready_rewards_count, 1)
        self.engine._loop = asyncio.get_running_loop()
        self.engine.update_config({"auto_claim": True})  # ayar açılınca bekleyen ödül hemen alınır
        for _ in range(50):
            await asyncio.sleep(0.01)
            if asked:
                break
        self.assertEqual(asked, ["r"])


class CapabilityTests(unittest.TestCase):
    def test_platforms_that_claim_say_so(self) -> None:
        claiming = {name for name, cls in PLATFORMS.items() if "auto_claim" in cls.capabilities}
        self.assertEqual(claiming, {"twitch", "kick", "chzzk", "soop", "vkvideo"})


if __name__ == "__main__":
    unittest.main()
