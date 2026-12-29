from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import time
import unittest
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import websockets
from fastapi.testclient import TestClient

import dropminer.engine as engine_mod
import dropminer.providers.twitch_realtime as rt_mod
from dropminer.bandwidth import BandwidthTracker
from dropminer.engine import MinerEngine, match_channel, next_time_boundary, rank_campaigns, select_candidate_campaigns
from dropminer.models import (
    AppConfig,
    CampaignStatus,
    ChannelPreview,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    PlatformState,
)
from dropminer.providers.base import NEVER, AuthRequiredError, ProviderError
from dropminer.providers.twitch import (
    DEFAULT_ANDROID_CLIENT_ID,
    DEVICE_LOGIN_CLIENT_ID,
    TwitchProvider,
    _DropScan,
    extract_twitch_token,
)
from dropminer.providers.twitch_realtime import TOPICS_PER_SOCKET, TwitchRealtime
from dropminer.storage import LocalStore
from dropminer.web.server import create_app

NOW = datetime.now(timezone.utc)


async def _wait_until(check: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("beklenen durum oluşmadı")
        await asyncio.sleep(0.01)


def _reward(rid: str, required: int = 60, current: int = 0, **extra: object) -> DropReward:
    return DropReward(
        id=rid, campaign_id="", platform="twitch", name=rid, required_minutes=required, current_minutes=current, **extra
    )


def _campaign(cid: str, game: str, *rewards: DropReward, acl: tuple[str, ...] = (), hours: float = 24) -> DropCampaign:
    return DropCampaign(
        id=cid,
        platform="twitch",
        name=f"{game} {cid}",
        game_name=game,
        game_id=game,
        starts_at=(NOW - timedelta(hours=1)).isoformat(),
        ends_at=(NOW + timedelta(hours=hours)).isoformat(),
        is_general=not acl,
        allowed_channel_logins=list(acl),
        allowed_channel_ids=[f"id-{x}" for x in acl],
        allowed_channels=[ChannelPreview(id=f"id-{x}", login=x, display_name=x) for x in acl],
        rewards=list(rewards) or [_reward(f"{cid}-r")],
    )


def _channel(login: str, game: str, viewers: int = 10, live: bool = True, acl: bool = False) -> LiveChannel:
    return LiveChannel(
        platform="twitch", id=f"id-{login}", login=login, display_name=login, game_name=game, game_id=game,
        viewers=viewers, is_live=live, acl_based=acl,
    )


class ModelTests(unittest.TestCase):
    def test_parallel_progress_and_estimate_reset(self) -> None:
        camp = _campaign("c", "Rust", _reward("a", 60, 10), _reward("b", 120, 10), _reward("d", 30, precondition_ids=["a"]))
        camp.rewards[0].extra_minutes = 4
        self.assertTrue(camp.apply_progress({"a": 25}, NOW))
        self.assertEqual([r.current_minutes for r in camp.rewards], [25, 25, 0])
        self.assertEqual(camp.rewards[0].extra_minutes, 0)
        self.assertFalse(camp.apply_progress({"yok": 5}, NOW))

    def test_remaining_minutes_follow_precondition_chain(self) -> None:
        camp = _campaign("c", "Rust", _reward("a", 60, 15), _reward("b", 120, precondition_ids=["a"]), _reward("x", 90))
        self.assertEqual(camp.total_remaining_minutes, 165)
        loop = _campaign("c", "Rust", _reward("a", 10, precondition_ids=["b"]), _reward("b", 10, precondition_ids=["a"]))
        self.assertEqual(loop.total_remaining_minutes, 20)

    def test_reward_window_and_ready_rewards_are_not_watched(self) -> None:
        later = (NOW + timedelta(hours=2)).isoformat()
        camp = _campaign("c", "Rust", _reward("a", 60, 60), _reward("b", 60, starts_at=later))
        self.assertIsNone(camp.next_watchable_reward(NOW))
        self.assertEqual(camp.next_watchable_reward(NOW + timedelta(hours=3)).id, "b")
        self.assertEqual(select_candidate_campaigns([camp], AppConfig(), now=NOW), [])
        self.assertEqual(next_time_boundary([camp], NOW), datetime.fromisoformat(later).timestamp())

    def test_channel_matching_prefers_game_order_then_acl(self) -> None:
        special = _campaign("s", "Special")
        special.any_game = True
        ordered = [_campaign("r", "Rust"), _campaign("ra", "Rust", acl=("vip",)), _campaign("v", "Valorant"), special]
        ranks = rank_campaigns(ordered)
        self.assertEqual(ranks, {"r": (0, 1), "ra": (0, 0), "v": (1, 1), "s": (2, 1)})

        def found(ch: LiveChannel) -> tuple[tuple[int, int], str] | None:
            hit = match_channel(ch, ordered, ranks)
            return (hit[0], hit[1].id) if hit else None

        self.assertEqual(found(_channel("vip", "Rust")), ((0, 0), "ra"))
        self.assertEqual(found(_channel("x", "Rust")), ((0, 1), "r"))
        self.assertEqual(found(_channel("x", "Valorant")), ((1, 1), "v"))
        self.assertEqual(found(_channel("x", "Chess")), ((2, 1), "s"))
        special.any_game = False
        self.assertIsNone(found(_channel("x", "Chess")))

    def test_token_from_redirect_url(self) -> None:
        url = "https://www.twitch.tv/#access_token=abc123&scope=&token_type=bearer"
        for raw in (url, "#access_token=abc123&scope=", "OAuth abc123", " abc123 "):
            self.assertEqual(extract_twitch_token(raw), "abc123")


class _FakePubSub:
    """LISTEN isteklerini kaydeden ve istenen konuları reddedebilen yerel PubSub sunucusu."""

    def __init__(self) -> None:
        self.listened: list[list[str]] = []
        self.unlistened: list[str] = []
        self.pings = 0
        self.connections: list = []
        self.reject: set[str] = set()
        self.answer_ping = True

    async def handler(self, ws) -> None:
        self.connections.append(ws)
        async for raw in ws:
            msg = json.loads(raw)
            if msg["type"] == "PING":
                self.pings += 1
                if self.answer_ping:
                    await ws.send('{"type":"PONG"}')
                continue
            topics = msg["data"]["topics"]
            if msg["type"] == "UNLISTEN":
                self.unlistened += topics
                error = ""
            else:
                self.listened.append(topics)
                error = "ERR_BADAUTH" if self.reject & set(topics) else ""
            await ws.send(json.dumps({"type": "RESPONSE", "nonce": msg["nonce"], "error": error}))

    async def push(self, topic: str, message: dict, index: int = -1) -> None:
        payload = {"type": "MESSAGE", "data": {"topic": topic, "message": json.dumps(message)}}
        await self.connections[index].send(json.dumps(payload))


class PubSubClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = _FakePubSub()
        self.server = await websockets.serve(self.fake.handler, "127.0.0.1", 0)
        self.addAsyncCleanup(self._close_server)
        self.got: list[tuple[str, str, dict]] = []
        self.logs: list[str] = []
        for name, value in (("RECONNECT_BASE", 0.02), ("_RECV_TIMEOUT", 0.02)):
            patcher = patch.object(rt_mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        port = self.server.sockets[0].getsockname()[1]
        self.client = TwitchRealtime(
            token_getter=lambda: "tok",
            on_message=lambda *args: self.got.append(args),
            log=lambda _lvl, msg: self.logs.append(msg),
            url=f"ws://127.0.0.1:{port}",
        )
        self.client.start()
        self.addAsyncCleanup(self.client.stop)

    async def _close_server(self) -> None:
        self.server.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.server.wait_closed(), 2)

    async def test_listen_message_and_unlisten(self) -> None:
        await self.client.set_topics(["user-drop-events.1", "video-playback-by-id.2"])
        await _wait_until(lambda: self.fake.listened and self.fake.pings)
        self.assertTrue(self.client.is_listening("user-drop-events.1"))
        await self.fake.push("user-drop-events.1", {"type": "drop-progress", "data": {"drop_id": "d"}})
        await self.fake.connections[0].send("bozuk json")
        await self.fake.push("video-playback-by-id.2", {"type": "viewcount", "viewers": 5})
        await _wait_until(lambda: len(self.got) == 2)
        self.assertEqual(self.got[1][:2], ("video-playback-by-id", "2"))
        await self.client.set_topics(["user-drop-events.1"])
        await _wait_until(lambda: self.fake.unlistened == ["video-playback-by-id.2"])
        self.assertEqual(len(self.fake.listened), 1)  # Yerinde kalan konuya yeniden abone olunmaz

    async def test_many_topics_are_split_and_kept_in_place(self) -> None:
        topics = [f"t.{i}" for i in range(TOPICS_PER_SOCKET * 2 + 10)]
        await self.client.set_topics(topics)
        await _wait_until(lambda: sum(map(len, self.fake.listened)) == len(topics))
        self.assertEqual(self.client.status()["sockets"], 3)
        self.assertLessEqual(max(map(len, self.fake.listened)), 20)
        await self.client.set_topics(topics[:TOPICS_PER_SOCKET])
        await _wait_until(lambda: self.client.status()["sockets_total"] == 1)
        self.assertEqual(self.client.status()["topics"], TOPICS_PER_SOCKET)

    async def test_rejected_topic_does_not_block_others(self) -> None:
        self.fake.reject = {"community-points-user-v1.1"}
        await self.client.set_topics(["user-drop-events.1", "community-points-user-v1.1"])
        await _wait_until(lambda: self.client.rejected_topics)
        self.assertEqual(self.client.rejected_topics, {"community-points-user-v1.1"})
        await _wait_until(lambda: ["user-drop-events.1"] in self.fake.listened)
        self.assertTrue(self.client.is_listening("user-drop-events.1"))
        self.assertFalse(self.client.is_listening("community-points-user-v1.1"))
        self.assertEqual(len([m for m in self.logs if "reddetti" in m]), 1)

    async def test_reconnects_on_request_and_missing_pong(self) -> None:
        await self.client.set_topics(["a.1"])
        await _wait_until(lambda: self.fake.listened)
        await self.fake.connections[0].send('{"type":"RECONNECT"}')
        await _wait_until(lambda: len(self.fake.connections) == 2 and len(self.fake.listened) == 2)
        self.fake.answer_ping = False
        with patch.object(rt_mod, "PONG_TIMEOUT", 0.05):
            await self.fake.connections[1].send('{"type":"RECONNECT"}')
            await _wait_until(lambda: len(self.fake.connections) >= 4)


class RealtimeEngineTests(unittest.IsolatedAsyncioTestCase):
    """Gerçek TwitchProvider ayrıştırıcısı ve motor; ağ çağrıları sahte."""

    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = LocalStore(Path(tmp.name))
        store.save_config(AppConfig(online_delay_seconds=0, auto_claim_channel_points=True, twitch_watch_interval_seconds=15))
        self.engine = MinerEngine(store=store)
        self.rt = self.engine._runtimes["twitch"]
        self.prov: TwitchProvider = self.rt.provider  # type: ignore[assignment]
        account = PlatformAccount(platform="twitch", authenticated=True, user_id="1", username="u")
        self.rt.status.account = self.prov.account = account
        self.campaigns = [
            _campaign("rust", "Rust", _reward("r1", 60, 10), _reward("r2", 60, precondition_ids=["r1"]), hours=5),
            _campaign("val", "Valorant", hours=50),
        ]
        self.live: dict[str, LiveChannel] = {c.login: c for c in (_channel("v1", "Valorant", 90), _channel("v2", "Valorant", 50))}
        self.offline_starts: set[str] = set()
        self.started: list[str] = []
        self.claims: list[tuple[str, str | None]] = []
        self.searches: list[str] = []
        self.fetches = 0
        self.realtime_on = False
        self.topics: list[str] = []
        self.progress: dict[str, int] = {}
        self.progress_polls = 0

        async def fetch() -> list[DropCampaign]:
            self.fetches += 1
            return self.campaigns

        async def find(camp: DropCampaign) -> list[LiveChannel]:
            self.searches.append(camp.id)
            hits = [c.model_copy() for c in self.live.values() if camp.can_watch_on(c)]
            return sorted(hits, key=lambda c: -c.viewers)

        async def resolve(login: str) -> LiveChannel | None:
            return self.live.get(login)

        async def start(channel: LiveChannel, _camp: DropCampaign | None) -> bool:
            if channel.login not in self.live:
                return False
            self.prov._current_channel = channel
            self.started.append(channel.login)
            return True

        async def tick() -> tuple[bool, None]:
            return True, None

        async def progress(*_: object) -> tuple[bool, dict[str, int]]:
            self.progress_polls += 1
            return True, dict(self.progress)

        async def claim(_camp: DropCampaign, reward: DropReward) -> tuple[bool, str]:
            self.claims.append((reward.id, reward.claim_id))
            return True, "ok"

        async def start_realtime() -> None:
            self.realtime_on = True

        async def stop_realtime() -> None:
            self.realtime_on = False

        async def track(ids: list[str]) -> None:
            self.topics = ids

        async def notify(**_: object) -> tuple[bool, None]:
            return True, None

        async def listed(camp: DropCampaign) -> list[LiveChannel]:
            return [self.live[x] for x in camp.allowed_channel_logins if x in self.live]

        async def points(_ch: LiveChannel) -> int:
            return 0

        async def nothing() -> list[object]:
            return []

        self.point_claims: list[tuple[str, str]] = []

        async def claim_points(channel_id: str, claim_id: str) -> bool:
            self.point_claims.append((channel_id, claim_id))
            return True

        for name, fn in {
            "fetch_campaigns": fetch, "find_live_channels": find, "resolve_channel": resolve, "start_watch": start,
            "tick_watch": tick, "refresh_progress": progress, "claim_reward": claim, "start_realtime": start_realtime,
            "stop_realtime": stop_realtime, "track_channels": track, "_read_listed": listed,
            "followed_live": nothing, "fetch_reward_codes": nothing, "check_and_claim_channel_points": points, "claim_channel_points": claim_points,
            "realtime_status": lambda: {"connected": True} if self.realtime_on else None,
            "is_realtime_active": lambda: self.realtime_on,
        }.items():
            setattr(self.prov, name, fn)
        self.engine._send_notification = notify  # type: ignore[method-assign]
        self.addAsyncCleanup(self.engine.stop_all)

    def _message(self, topic: str, target: str, kind: str, **fields: object) -> None:
        self.prov._on_realtime_message(topic, target, {"type": kind, **fields})

    def _watching(self) -> str | None:
        session = self.rt.status.watch_session
        return session.channel.login if session else None

    async def _start(self, expect: str) -> None:
        await self.engine.start_platform("twitch")
        await _wait_until(lambda: self._watching() == expect and self.topics)

    async def test_stream_down_switches_to_tracked_channel_without_search(self) -> None:
        await self._start("v1")
        self.assertEqual(self.topics[0], "id-v1")
        self.searches.clear()
        del self.live["v1"]
        self._message("video-playback-by-id", "id-v1", "stream-down")
        await _wait_until(lambda: self._watching() == "v2")
        self.assertNotIn("val", self.searches)

    async def test_campaign_streamer_is_picked_first_without_a_second_switch(self) -> None:
        # Aynı oyunda genel kampanya daha erken bitse de özel yayıncı iki kampanyayı birden ilerletir
        self.campaigns.insert(0, _campaign("special", "Rust", hours=90, acl=("s1",)))
        self.live.update({"s1": _channel("s1", "Rust", 5), "r1": _channel("r1", "Rust", 900)})
        await self._start("s1")
        await asyncio.sleep(0.1)
        self.assertEqual(self.started, ["s1"])
        self.assertEqual([row["campaign_id"] for row in self.engine.get_up_next()["twitch"]], ["special", "rust", "val"])

    async def test_snapshot_carries_live_progress(self) -> None:
        self.live["r"] = _channel("r", "Rust")
        await self._start("r")
        self.prov.emit("drop_progress", reward_id="r1", minutes=11)
        live = self.engine.get_state_snapshot()["progress"]["twitch"]
        self.assertEqual((live["campaign_id"], live["rewards"][0]["current_minutes"]), ("rust", 11))

    async def test_stream_up_of_higher_priority_game_preempts(self) -> None:
        self.campaigns[0] = _campaign("rust", "Rust", acl=("vip",), hours=5)
        await self._start("v1")
        self.assertIn("id-vip", self.topics)  # Çevrimdışı özel yayıncı da dinlenir
        self.live["vip"] = _channel("vip", "Rust", 3)
        self._message("video-playback-by-id", "id-vip", "stream-up")
        await _wait_until(lambda: self._watching() == "vip")
        session = self.rt.status.watch_session
        assert session is not None
        self.assertEqual((session.campaign_id, session.acl_based), ("rust", True))
        rows = self.engine.get_tracked_channels("twitch")
        self.assertEqual((rows[0]["login"], rows[0]["watching"], rows[0]["priority_rank"]), ("vip", True, 1))

    async def test_game_change_leaves_channel_but_title_change_does_not(self) -> None:
        await self._start("v1")
        self._message("broadcast-settings-update", "id-v1", "broadcast_settings_update", status="yeni", game="Valorant", game_id="Valorant")
        await asyncio.sleep(0.05)
        self.assertEqual(self.started, ["v1"])
        self.live["v1"] = _channel("v1", "Chess")
        self._message("broadcast-settings-update", "id-v1", "broadcast_settings_update", status="", game="Chess", game_id="Chess")
        await _wait_until(lambda: self._watching() == "v2")

    async def test_drop_events_update_progress_and_claim_immediately(self) -> None:
        self.live = {"r": _channel("r", "Rust")}
        await self._start("r")
        self._message("user-drop-events", "1", "drop-progress", data={"drop_id": "r1", "current_progress_min": 42})
        self.assertEqual(self.campaigns[0].rewards[0].current_minutes, 42)
        self._message("user-drop-events", "1", "drop-claim", data={"drop_id": "r1", "drop_instance_id": "inst"})
        await _wait_until(lambda: self.claims == [("r1", "inst")])
        session = self.rt.status.watch_session
        assert session is not None
        await _wait_until(lambda: session.active_reward_id == "r2")
        snap = self.engine.get_state_snapshot()
        self.assertEqual((snap["today"]["drops_claimed"], snap["claimed_total"]), (1, 1))
        self.assertEqual([row["reward_id"] for row in snap["up_next"]["twitch"]], ["r2", "val-r"])

    async def test_claim_is_not_automatic_when_disabled(self) -> None:
        self.engine.config.auto_claim = False
        await self._start("v1")
        self._message("user-drop-events", "1", "drop-claim", data={"drop_id": "val-r", "drop_instance_id": "inst"})
        await _wait_until(lambda: self._watching() is None)
        self.assertEqual(self.claims, [])
        self.assertEqual(self.rt.status.ready_rewards_count, 1)

    async def test_live_progress_replaces_polling(self) -> None:
        await self._start("v1")
        self.rt.last_progress_mono = NEVER
        self.rt.last_progress_event_mono = time.monotonic()
        await self.engine._check_progress(self.rt)
        self.assertEqual(self.progress_polls, 0)
        self.rt.last_progress_mono = self.rt.last_progress_event_mono = NEVER
        self.rt.last_progress_changed_mono = time.monotonic() - 190
        await self.engine._check_progress(self.rt)
        self.assertEqual(self.progress_polls, 1)
        self.assertEqual(self.campaigns[1].rewards[0].extra_minutes, 3)

    async def test_points_events(self) -> None:
        await self._start("v1")
        self._message("community-points-user-v1", "1", "points-earned", data={"channel_id": "9", "point_gain": {"total_points": 12}})
        self._message("community-points-user-v1", "1", "claim-available", data={"claim": {"id": "c1", "channel_id": "9"}})
        self.rt.wake_event.set()
        await _wait_until(lambda: self.point_claims == [("9", "c1")])
        self.assertEqual((self.rt.status.channel_points_earned, self.rt.status.channel_points_claimed), (12, 1))

    async def test_notification_refreshes_inventory_but_is_throttled(self) -> None:
        await self._start("v1")
        note = {"notification": {"type": "user_drop_reward_reminder_notification"}}
        self._message("onsite-notifications", "1", "create-notification", data=note)
        await asyncio.sleep(0.05)
        self.assertEqual(self.fetches, 1)
        self.assertLessEqual(self.engine._next_wakeup(self.rt, 900), engine_mod._MIN_REFRESH_GAP)
        self.rt.last_refresh_mono -= engine_mod._MIN_REFRESH_GAP
        self.rt.wake_event.set()
        await _wait_until(lambda: self.fetches == 2)
        self.assertFalse(self.rt.refresh_requested)

    async def test_unknown_reward_requests_one_refresh(self) -> None:
        await self._start("v1")
        event = {"drop_id": "yeni", "current_progress_min": 1}
        self._message("user-drop-events", "1", "drop-progress", data=event)
        self.assertTrue(self.rt.refresh_requested)
        self.rt.refresh_requested = False
        self._message("user-drop-events", "1", "drop-progress", data=event)
        self.assertFalse(self.rt.refresh_requested)

    async def test_priority_and_exclusion_changes_apply_at_once(self) -> None:
        self.live["r"] = _channel("r", "Rust")
        await self._start("r")
        self.engine.update_config({"priority_games": ["Valorant"]})
        await _wait_until(lambda: self._watching() == "v1")
        self.engine.update_config({"excluded_games": ["Valorant"]})
        await _wait_until(lambda: self._watching() == "r")

    async def test_early_wakeups_do_not_inflate_watch_time(self) -> None:
        await self._start("v1")
        for _ in range(5):
            self.rt.wake_event.set()
            await asyncio.sleep(0.02)
        self.assertEqual(self.engine._today().watch_seconds, 15)

    async def test_wakeup_runs_one_step_instead_of_spinning(self) -> None:
        await self._start("v1")
        await asyncio.sleep(0.05)
        steps = 0
        real_step = self.engine._worker_step

        async def counted(rt: object) -> float:
            nonlocal steps
            steps += 1
            return await real_step(rt)  # type: ignore[arg-type]

        self.engine._worker_step = counted  # type: ignore[method-assign]
        self.rt.wake_event.set()
        await asyncio.sleep(0.1)
        self.assertEqual(steps, 1)

    async def test_setting_disables_realtime_and_stop_closes_it(self) -> None:
        await self._start("v1")
        self.assertEqual(self.rt.status.realtime, {"connected": True})
        self.engine.update_config({"realtime_updates": False})
        await _wait_until(lambda: not self.realtime_on and self.rt.status.realtime is None)
        self.engine.update_config({"realtime_updates": True})
        await _wait_until(lambda: self.realtime_on)
        await self.engine.stop_platform("twitch")
        self.assertFalse(self.realtime_on)
        self.assertEqual(self.rt.status.state, PlatformState.IDLE)

    async def test_old_campaign_rewards_are_not_claimed(self) -> None:
        old = _campaign("old", "Eski", _reward("o", 60, 60), hours=-30)
        recent = _campaign("recent", "Yeni", _reward("n", 60, 60), hours=-2)
        old.status = recent.status = CampaignStatus.EXPIRED
        self.rt.campaigns = [old, recent]
        await self.engine._process_auto_claims(self.rt)
        self.assertEqual([rid for rid, _ in self.claims], ["n"])


class RealtimeEngineAfterBootTests(RealtimeEngineTests):
    """Bilgisayar yeni açılmışken (monotonic küçükken) de aynı davranış beklenir."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        real, start = time.monotonic, time.monotonic()
        patcher = patch("time.monotonic", lambda: real() - start + 5)
        patcher.start()
        cls.addClassCleanup(patcher.stop)


class ProviderChannelTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_acl_channels_are_listed(self) -> None:
        prov = TwitchProvider(
            config_getter=AppConfig, bandwidth=BandwidthTracker(), log_fn=lambda *_: None, save_session_fn=lambda *_: None
        )

        async def listed(_camp: DropCampaign) -> list[LiveChannel]:
            return [_channel("b", "Rust", acl=True)]

        prov._read_listed = listed  # type: ignore[method-assign]
        rows = await prov.list_campaign_channels(_campaign("c", "Rust", acl=("a", "b", "d")), 10)
        self.assertEqual([(c.login, c.is_live, c.acl_based) for c in rows], [("b", True, True), ("a", False, True), ("d", False, True)])

    async def test_rejected_web_session_asks_for_new_login_instead_of_retrying(self) -> None:
        class _Response:
            status_code = 200

            def json(self) -> dict[str, object]:
                return {"errors": [{"message": "failed integrity check"}]}

        async def request(*_: object, **__: object) -> _Response:
            return _Response()

        for client_id, expected in (
            ("kimne78kx3ncx6brgo4mv6wki5h1ko", AuthRequiredError),
            (DEFAULT_ANDROID_CLIENT_ID, ProviderError),
            (DEVICE_LOGIN_CLIENT_ID, ProviderError),
        ):
            prov = TwitchProvider(
                config_getter=AppConfig, bandwidth=BandwidthTracker(), log_fn=lambda *_: None, save_session_fn=lambda *_: None
            )
            prov.session_data = {"access_token": "x", "client_id": client_id}
            prov.http_request = request  # type: ignore[method-assign]
            with self.assertRaises(ProviderError) as caught:
                await prov._gql_request({})
            self.assertIs(type(caught.exception), expected)


class _Reply:
    def __init__(self, status: int, body: object) -> None:
        self.status_code, self._body = status, body

    def json(self) -> object:
        return self._body


class CodeLoginTests(unittest.IsolatedAsyncioTestCase):
    GRANT = {"device_code": "gizli", "device_id": "d", "code": "ABCDEFGH", "url": "https://www.twitch.tv/activate", "expires_in": 60, "interval": 0}

    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.engine = MinerEngine(store=LocalStore(Path(self._tmp.name)))
        self.rt = self.engine._require_runtime("twitch")
        self.prov = self.rt.provider

    async def _start(self, *polls: object) -> list[dict[str, object]]:
        """Sırayla verilen sorgu sonuçlarıyla girişi başlatır; motorun giriş denemelerini döndürür."""
        results, logins = list(polls), []

        async def start() -> dict[str, object]:
            return dict(self.GRANT)

        async def poll(_: object) -> object:
            item = results.pop(0) if results else None
            if isinstance(item, Exception):
                raise item
            return item

        async def login(_: str, payload: dict[str, object]) -> None:
            logins.append(payload)

        self.prov.start_device_login, self.prov.poll_device_login = start, poll  # type: ignore[method-assign]
        self.engine.login_with_token = login  # type: ignore[method-assign, assignment]
        await self.engine.start_device_login("twitch")
        return logins

    async def test_twitch_answers_are_understood(self) -> None:
        calls: list[dict[str, str]] = []
        replies: list[_Reply] = []

        async def request(_: str, url: str, **kw: object) -> _Reply:
            calls.append({"url": url, **kw["data"]})  # type: ignore[dict-item]
            return replies.pop(0)

        self.prov.http_request = request  # type: ignore[method-assign, assignment]
        grant_body = {"device_code": "dc", "user_code": "ABCDEFGH", "verification_uri": "https://www.twitch.tv/activate", "expires_in": 1800, "interval": 5}
        replies.append(_Reply(200, grant_body))
        grant = await self.prov.start_device_login()
        self.assertEqual((grant["code"], grant["url"], grant["interval"]), ("ABCDEFGH", "https://www.twitch.tv/activate", 5))
        replies += [_Reply(400, {"message": "authorization_pending"}), _Reply(200, {"access_token": "tok"})]
        self.assertIsNone(await self.prov.poll_device_login(grant))
        self.assertEqual(await self.prov.poll_device_login(grant), "tok")
        self.assertEqual({c["client_id"] for c in calls}, {DEVICE_LOGIN_CLIENT_ID})
        for reply, expected in ((_Reply(400, {"message": "invalid device code"}), AuthRequiredError), (_Reply(503, {}), ProviderError)):
            replies.append(reply)
            with self.assertRaises(ProviderError) as caught:
                await self.prov.poll_device_login(grant)
            self.assertIs(type(caught.exception), expected)
        for bad in (_Reply(400, {"message": "invalid client"}), _Reply(200, {**grant_body, "verification_uri": "https://ornek.test/"})):
            replies.append(bad)
            with self.assertRaises(ProviderError):
                await self.prov.start_device_login()

    async def test_approval_logs_in_and_survives_a_network_error(self) -> None:
        logins = await self._start(None, ProviderError("ağ"), "tok")
        shown = self.engine.get_state_snapshot()["platforms"]["twitch"]["login_code"]
        self.assertEqual(shown["code"], "ABCDEFGH")
        self.assertNotIn("gizli", json.dumps(self.engine.get_state_snapshot()))
        self.assertNotIn("ABCDEFGH", json.dumps(self.engine.get_debug_dump()))
        self.assertEqual((await self.engine.start_device_login("twitch"))["code"], "ABCDEFGH")  # ikinci istek aynı kodu gösterir
        await _wait_until(lambda: self.rt.device_login is None)
        self.assertEqual(logins, [{"token": "tok", "device_id": "d"}])

    async def test_code_disappears_when_refused_or_cancelled(self) -> None:
        self.assertEqual(await self._start(AuthRequiredError("geçersiz")), [])
        await _wait_until(lambda: self.rt.device_login is None)
        logins = await self._start()
        task = self.rt.device_task
        self.engine.cancel_device_login("twitch")
        await _wait_until(lambda: task is not None and task.done())
        self.assertEqual((logins, self.rt.device_login, self.rt.device_task), ([], None, None))

    async def test_only_twitch_offers_code_login(self) -> None:
        with self.assertRaises(ProviderError):
            await self.engine.start_device_login("kick")
        offered = [n for n, rt in self.engine._runtimes.items() if "device_login" in rt.provider.capabilities]
        self.assertEqual(offered, ["twitch"])


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    """Kodla alınan oturumda dropCampaigns boş gelir; kampanyalar drop'lu yayınlardan bulunur."""

    def setUp(self) -> None:
        self.config = AppConfig(priority_games=["Az İzlenen"])
        self.prov = TwitchProvider(
            config_getter=lambda: self.config, bandwidth=BandwidthTracker(), log_fn=lambda *_: None, save_session_fn=lambda *_: None
        )
        self.prov.account = PlatformAccount(platform="twitch", authenticated=True, user_id="1", username="u")
        self.queries: list[str] = []
        self.fail: str | None = None
        # kanal -> kampanyalar; "c3" yalnızca oyun araması yapılınca görünür
        self.on_channel = {"10": ["c1"], "11": ["c1", "c2"], "12": ["c3"], "13": ["abonelik"]}
        self.prov._gql_request = self._answer  # type: ignore[method-assign, assignment]

    def _edge(self, channel: str) -> dict[str, object]:
        camps = [{"id": c, "game": None if c == "abonelik" else {"id": "g"}} for c in self.on_channel[channel]]
        return {"cursor": f"k{channel}", "node": {"id": f"s{channel}", "broadcaster": {"id": channel, "channel": {"viewerDropCampaigns": camps}}}}

    def _raw(self, cid: str) -> dict[str, object]:
        drop = {"id": f"{cid}-d", "name": "Ödül", "requiredMinutesWatched": 60, "self": {"currentMinutesWatched": 5}}
        return {
            "id": cid, "name": cid, "status": "ACTIVE", "startAt": (NOW - timedelta(days=1)).isoformat(),
            "endAt": (NOW + timedelta(days=1)).isoformat(), "game": {"id": "g", "name": "Oyun"},
            "self": {"isAccountConnected": True}, "allow": {"isEnabled": False, "channels": None}, "timeBasedDrops": [drop],
        }

    async def _answer(self, ops: dict[str, object]) -> dict[str, object]:
        name = ops.get("operationName")
        if name == "Inventory":
            progress = self._raw("c1")
            progress["timeBasedDrops"][0]["self"]["currentMinutesWatched"] = 42  # type: ignore[index]
            return {"data": {"currentUser": {"inventory": {"dropCampaignsInProgress": [progress], "gameEventDrops": []}}}}
        if name == "ViewerDropsDashboard":
            return {"data": {"currentUser": {"id": "1", "dropCampaigns": None}}}
        query = str(ops["query"])
        self.assertEqual(query.count("{"), query.count("}"))
        kind = "yayin" if "$sort" in query else "oyun" if "game(name:$g0)" in query else "ayrinti"
        self.queries.append(kind)
        if self.fail == kind:
            raise ProviderError("ağ")
        if kind == "yayin":
            after = ops["variables"]["after"]  # type: ignore[index]
            return {"data": {"streams": {"edges": [self._edge("11" if after else "10"), self._edge("13")], "pageInfo": {"hasNextPage": not after}}}}
        if kind == "oyun":
            self.assertEqual(ops["variables"], {"g0": "Az İzlenen"})
            return {"data": {"g0": {"streams": {"edges": [self._edge("12")]}}}}
        shown = {c for ch, camps in self.on_channel.items() if f'"{ch}"' in query for c in camps}
        return {"data": {"c0": {"viewerDropCampaigns": [self._raw(c) for c in sorted(shown)]}, "c1": None}}

    async def test_campaigns_come_from_streams_and_keep_inventory_progress(self) -> None:
        found = {c.id: c for c in await self.prov.fetch_campaigns()}
        self.assertEqual(sorted(found), ["c1", "c2", "c3"])
        self.assertEqual((found["c1"].rewards[0].current_minutes, found["c2"].rewards[0].current_minutes), (42, 5))
        self.assertTrue(all(c.status == CampaignStatus.ACTIVE and c.is_general and c.is_account_linked for c in found.values()))

    async def test_scan_is_reused_until_due_and_ended_campaigns_drop_out(self) -> None:
        await self.prov.fetch_campaigns()
        self.queries.clear()
        self.assertEqual(len(await self.prov.fetch_campaigns()), 3)
        self.assertEqual(self.queries, [])
        self.prov._scan_details_due = 0.0
        await self.prov.fetch_campaigns()
        self.assertEqual(self.queries, ["ayrinti"])
        self.prov._found_raw["c2"]["endAt"] = NOW.isoformat()
        self.assertEqual(sorted(c.id for c in await self.prov.fetch_campaigns()), ["c1", "c3"])

    async def test_partial_failure_keeps_what_was_found(self) -> None:
        self.fail = "oyun"
        self.assertEqual(sorted(c.id for c in await self.prov.fetch_campaigns()), ["c1", "c2"])
        self.assertLess(self.prov._scan.due - time.monotonic(), 301)
        self.prov._scan = _DropScan()
        self.fail, self.config.priority_games = "yayin", []
        with self.assertRaises(ProviderError):
            await self.prov.fetch_campaigns()


class StartupTests(unittest.TestCase):
    def test_panel_opens_before_the_first_scan_ends(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))
            cancelled: list[bool] = []

            async def slow_startup() -> None:
                try:
                    await asyncio.sleep(30)
                except asyncio.CancelledError:
                    cancelled.append(True)
                    raise

            engine.startup = slow_startup  # type: ignore[method-assign]
            began = time.monotonic()
            with TestClient(create_app(engine)) as client:
                self.assertEqual(client.get("/api/health").status_code, 200)
            self.assertLess(time.monotonic() - began, 10)
            self.assertEqual(cancelled, [True])


if __name__ == "__main__":
    unittest.main()
