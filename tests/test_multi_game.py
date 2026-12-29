"""Birden çok oyun: sırayla izleme, ikinci kanal ve iki yayının gerçekten sayılıp sayılmadığının ölçümü."""

from __future__ import annotations

import time
import unittest
from unittest.mock import AsyncMock, patch

from dropminer.models import AccountSettings, DropCampaign, KickWatchMode, LiveChannel
from dropminer.providers.base import ProviderEvent
from tests.test_features import FeatureCase
from tests.test_realtime import _campaign, _channel, _reward


class MultiGameCase(FeatureCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.channels = [_channel("rust1", "Rust"), _channel("chess1", "Chess"), _channel("dota1", "Dota")]
        self.campaigns = self.rt.campaigns = self._campaigns()
        self.stopped = 0

        async def find(camp: DropCampaign, *_: object) -> list[LiveChannel]:
            return [c for c in self.channels if camp.can_watch_on(c)]

        async def start_side(channel: LiveChannel, _camp: DropCampaign | None = None) -> bool:
            self.side.append(channel.login)
            return True

        async def stop_side() -> None:
            self.stopped += 1

        self.prov.find_live_channels = find  # type: ignore[method-assign]
        self.prov.start_side_watch = start_side  # type: ignore[method-assign]
        self.prov.stop_side_watch = stop_side  # type: ignore[method-assign]

    def _campaigns(self, **minutes: int) -> list[DropCampaign]:
        rows = []
        for game in ("Rust", "Chess", "Dota"):
            reward = _reward(f"r-{game}", 120)
            reward.current_minutes = minutes.get(game, 0)
            rows.append(_campaign(f"c-{game}", game, reward))
        return rows

    def _watch(self, index: int = 0) -> None:
        self.engine._begin_session(self.rt, self.channels[index], self.rt.campaigns[index], manual=False, status_message="")

    def _logs(self) -> str:
        return " ".join(e["message"] for e in self.engine.get_logs())


class TurnTests(MultiGameCase):
    async def _review(self) -> float | None:
        session = self.rt.status.watch_session
        assert session is not None
        return await self.engine._review_session(self.rt, session, time.monotonic())

    async def test_each_game_gets_its_turn_and_nothing_pulls_the_first_one_back(self) -> None:
        self.engine.update_config({"multi_game": "turns", "multi_game_minutes": 30, "priority_games": ["Rust", "Chess", "Dota"]})
        seen = []
        for _ in range(4):
            self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
            seen.append(self.rt.status.watch_session.game_name)
            self.assertIsNone(await self._review())  # süresi dolmadan geçilmez
            for channel in self.channels:
                self.rt.tracked_channels[channel.login] = channel
            await self.engine._switch_if_better(self.rt)
            await self.engine._poll_higher_priority(self.rt)
            self.assertIsNotNone(self.rt.status.watch_session, seen)
            self.rt.turn_due = 0.0
            self.assertEqual(await self._review(), 0.0)
        self.assertEqual(seen, ["Rust", "Chess", "Dota", "Rust"])

    async def test_hand_made_order_does_not_block_the_turns(self) -> None:
        self.engine.update_config({"multi_game": "turns"})
        self.engine._store_account_settings("twitch", AccountSettings(campaign_order=["c-Rust"]))
        self.rt.turns = {"rust": 5.0}
        self.assertEqual([c.id for c in self.engine._watch_order(self.rt)][-1], "c-Rust")
        self.engine.update_config({"multi_game": "off"})
        self.assertEqual(self.engine._watch_order(self.rt)[0].id, "c-Rust")

    async def test_stays_when_leaving_would_cost_the_drop(self) -> None:
        self.engine.update_config({"multi_game": "turns", "multi_game_minutes": 30})
        for minutes, hours, leaves in ((112, 24, False), (0, 2.25, False), (0, 24, True)):  # bitmek üzere, yetişmez, zamanı var
            reward = _reward("r-Rust", 120)
            reward.current_minutes = minutes
            self.rt.campaigns[0] = _campaign("c-Rust", "Rust", reward, hours=hours)
            self.rt.turn_game = None
            self._watch()
            await self._review()
            self.rt.turn_due = 0.0
            self.assertEqual(await self._review(), 0.0 if leaves else None, (minutes, hours))

    async def test_stays_when_nobody_else_is_live(self) -> None:
        self.engine.update_config({"multi_game": "turns"})
        self.channels = self.channels[:1]
        self._watch()
        await self._review()
        self.rt.turn_due = 0.0
        self.assertIsNone(await self._review())
        self.assertGreater(self.rt.turn_due, time.monotonic())
        self.assertEqual(self.engine._multi_game_state(self.rt), "turns")

    async def test_a_picked_campaign_is_never_left(self) -> None:
        self.engine.update_config({"multi_game": "turns"})
        self.engine._begin_session(self.rt, self.channels[0], self.rt.campaigns[0], manual=True, status_message="")
        await self._review()
        self.rt.turn_due = 0.0
        self.assertIsNone(await self._review())


class TwoChannelTests(MultiGameCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.engine.update_config({"multi_game": "two"})
        self._watch()
        await self.engine._sync_side_watch(self.rt)

    async def _measure(self, minutes: float, **gained: int) -> None:
        """Ölçüm süresi dolmuş ve platform bu dakikaları yazmış gibi yapar."""
        self.campaigns = self._campaigns(**gained)
        self.rt.side_base_mono = time.monotonic() - minutes * 60
        self.rt.side_check_due = 0.0
        await self.engine._sync_side_watch(self.rt)

    async def test_opens_another_game_and_keeps_it_while_both_progress(self) -> None:
        self.assertEqual((self.side, self.rt.status.side_campaign_id), (["chess1"], "c-Chess"))
        self.assertEqual(self.engine._multi_game_state(self.rt), "trying")
        await self._measure(20, Rust=19, Chess=20)
        self.assertEqual(self.engine._multi_game_state(self.rt), "two")
        self.assertEqual(self.engine.get_live_progress()["twitch"]["side"]["reward"]["current_minutes"], 20)
        self.assertEqual((self.side, self.stopped), (["chess1"], 0))

    async def test_one_counted_stream_is_noticed_and_games_take_turns(self) -> None:
        await self._measure(20, Rust=11, Chess=9)
        self.assertIsNotNone(self.rt.status.side_channel)  # tek ölçümle karar verilmez
        await self._measure(20, Rust=21, Chess=19)
        self.assertIsNone(self.rt.status.side_channel)
        self.assertEqual(self.engine._multi_game_state(self.rt), "one_stream")
        self.assertIn("iki yayını birden saymadı (20 dakikada Rust: 10 dk, Chess: 10 dk)", self._logs())
        self.rt.side_due = 0.0
        await self.engine._sync_side_watch(self.rt)
        self.assertEqual(self.side, ["chess1"])  # bir hafta yeniden denenmez
        self.assertIn("twitch", self.store.load_json("one_stream.json", {}))
        self.engine.update_config({"multi_game": "off"})
        self.engine.update_config({"multi_game": "two"})  # kullanıcı yeniden seçince baştan denenir
        await self.engine._sync_side_watch(self.rt)
        self.assertEqual(self.side, ["chess1", "chess1"])

    async def test_main_channel_is_protected_when_the_time_goes_to_the_other_game(self) -> None:
        self.engine._reset_progress_stall_tracker(self.rt, self.rt.campaigns[0].rewards[0])
        self.rt.last_progress_changed_mono -= 13 * 60
        self.campaigns = self._campaigns(Chess=12)
        self.assertIsNone(await self.engine._review_session(self.rt, self.rt.status.watch_session, time.monotonic()))
        self.assertIsNotNone(self.rt.status.watch_session)
        self.assertIsNone(self.rt.status.side_channel)
        self.assertNotIn("rust1", self.rt.skipped_channels)

    async def test_a_broken_main_channel_is_still_replaced(self) -> None:
        self.engine._reset_progress_stall_tracker(self.rt, self.rt.campaigns[0].rewards[0])
        self.rt.last_progress_changed_mono -= 13 * 60
        self.assertEqual(await self.engine._review_session(self.rt, self.rt.status.watch_session, time.monotonic()), 0.0)
        self.assertIn("rust1", self.rt.skipped_channels)
        self.assertNotIn("twitch", self.engine.one_stream)

    async def test_minutes_of_the_second_game_stay_out_of_the_first(self) -> None:
        self.rt.campaigns.append(_campaign("c-Rust2", "Rust", _reward("r-Rust2", 120)))
        self.engine._on_provider_event(self.rt, ProviderEvent("drop_progress", {"reward_id": "r-Chess", "minutes": 7}))
        session = self.rt.status.watch_session
        self.assertEqual((session.active_reward_id, session.campaign_id), ("r-Rust", "c-Rust"))
        self.assertEqual(self.rt.campaigns[1].rewards[0].current_minutes, 7)
        self.assertEqual(self.rt.campaigns[-1].rewards[0].extra_minutes, 0)
        self.engine._on_provider_event(self.rt, ProviderEvent("drop_progress", {"reward_id": "r-Rust", "minutes": 4}))
        self.assertEqual(self.rt.campaigns[-1].rewards[0].extra_minutes, 4)

    async def test_second_channel_follows_what_happens(self) -> None:
        self.rt.tracked_channels["chess1"] = off = _channel("chess1", "Chess")
        off.is_live = False
        self.rt.side_due = 0.0
        self.rt.not_live.clear()
        self.rt.skipped_channels["chess1"] = time.monotonic() + 60
        await self.engine._sync_side_watch(self.rt)
        self.assertEqual((self.side, self.rt.status.side_campaign_id), (["chess1", "dota1"], "c-Dota"))
        self._watch(2)  # ana kanal ikinci oyuna geçti
        await self.engine._sync_side_watch(self.rt)
        self.assertNotEqual(self.rt.status.side_campaign_id, "c-Dota")
        self.engine.update_config({"multi_game": "off"})
        await self.engine._sync_side_watch(self.rt)
        self.assertIsNone(self.rt.status.side_channel)


class KickTwinTests(FeatureCase):
    platform = "kick"

    async def test_second_channel_uses_the_same_account_on_its_own_connection(self) -> None:
        from dropminer.providers.kick import KickProvider

        for name in ("start_side_watch", "tick_side_watch", "stop_side_watch"):
            delattr(self.prov, name)  # gerçek kod denenir
        self.prov.session_data["session_token"] = "x"
        channel = _channel("ikinci", "Chess")
        with patch.object(KickProvider, "_fetch_channel_v2", AsyncMock(return_value=channel)), patch.object(
            KickProvider, "_connect_ws", AsyncMock(return_value=True)
        ), patch.object(KickProvider, "tick_watch", AsyncMock(return_value=(True, None))):
            self.assertTrue(await self.prov.start_side_watch(channel, _campaign("c", "Chess")))
            twin = self.prov._twin
            self.assertIs(twin.session_data, self.prov.session_data)
            self.assertIs(twin.account, self.prov.account)
            self.assertEqual((twin.name, twin._current_channel.login), ("kick", "ikinci"))
            self.assertIsNone(self.prov._current_channel)
            self.assertEqual(await self.prov.tick_side_watch(), (True, None))
        await self.prov.stop_side_watch()
        self.assertIsNone(self.prov._twin)

    async def test_no_second_browser(self) -> None:
        self.assertTrue(self.prov.can_watch_two())
        self.engine.config.kick_watch_mode = KickWatchMode.BROWSER_LITE
        self.engine.config.multi_game = "two"
        self.assertFalse(self.prov.can_watch_two())
        self.assertTrue(self.engine._takes_turns(self.rt))


if __name__ == "__main__":
    unittest.main()
