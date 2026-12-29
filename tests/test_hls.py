from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from dropminer import hls
from dropminer.engine import MinerEngine
from dropminer.env_config import load_runtime_env
from dropminer.models import AppConfig, DataMode, KickWatchMode, LiveChannel
from dropminer.storage import LocalStore

BASE = "https://cdn.test/live/master.m3u8"
MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aac",URI="audio.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=3192000,CODECS="avc1.640028,mp4a.40.2",RESOLUTION=1280x720
720p/list.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=230000,CODECS="avc1.4D400C,mp4a.40.2",RESOLUTION=284x160,VIDEO="160p30"
160p/list.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=8384000,RESOLUTION=1920x1080
1080p/list.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=160000,CODECS="mp4a.40.2",VIDEO="audio_only"
audio/list.m3u8
"""


def _playlist(first: int, count: int, *extra: str) -> str:
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:4", f"#EXT-X-MEDIA-SEQUENCE:{first}", *extra]
    for number in range(first, first + count):
        lines += ["#EXTINF:4.000,", f"seg{number}.ts?token=x"]
    return "\n".join(lines)


async def _wait_until(check: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("beklenen durum oluşmadı")
        await asyncio.sleep(0.005)


class FakeStream:
    """Ağ yerine geçen yayın sunucusu; her liste isteğinde yayın bir parça ilerler."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.first = 100
        self.count = 6
        self.extra: tuple[str, ...] = ()
        self.status: dict[str, int] = {}  # adres parçası -> HTTP kodu
        self.resolved = 0

    async def resolve(self) -> str:
        self.resolved += 1
        return BASE

    async def fetch(self, url: str) -> httpx.Response:
        self.requests.append(url)
        code = next((c for part, c in self.status.items() if part in url), 200)
        if code != 200:
            return httpx.Response(code)
        if url == BASE:
            return httpx.Response(200, text=MASTER)
        if ".m3u8" in url:
            self.first += 1
            return httpx.Response(200, text=_playlist(self.first - 1, self.count, *self.extra))
        return httpx.Response(200, content=b"video")

    def segments(self) -> list[int]:
        return [int(u.split("/seg")[1].split(".")[0]) for u in self.requests if "/seg" in u]


class PlaylistTests(unittest.TestCase):
    def test_lowest_variant_ignores_order_and_audio_only(self) -> None:
        variant = hls.lowest_variant(MASTER, BASE)
        self.assertEqual((variant.url, variant.label), ("https://cdn.test/live/160p/list.m3u8", "160p"))

    def test_media_playlist_has_no_variants(self) -> None:
        self.assertIsNone(hls.lowest_variant(_playlist(1, 3), BASE))

    def test_parse_media(self) -> None:
        media = hls.parse_media(_playlist(7, 2, '#EXT-X-MAP:URI="init.mp4"') + "\n#EXT-X-ENDLIST", BASE)
        self.assertEqual([(s.number, s.seconds) for s in media.segments], [(7, 4.0), (8, 4.0)])
        self.assertEqual(media.segments[0].url, "https://cdn.test/live/seg7.ts?token=x")
        self.assertEqual((media.init_url, media.ended), ("https://cdn.test/live/init.mp4", True))

    def test_poll_is_faster_than_a_short_window(self) -> None:
        self.assertEqual(hls.parse_media(_playlist(1, 2), BASE).poll_seconds, 4.0)
        self.assertEqual(hls.parse_media(_playlist(1, 15), BASE).poll_seconds, 10.0)
        self.assertEqual(hls.parse_media("#EXTM3U", BASE).poll_seconds, 1.5)


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        for target in (
            patch.object(hls.MediaPlaylist, "poll_seconds", 0.01),
            patch.object(hls, "_RETRY_SECONDS", (0.01,)),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.stream = FakeStream()
        self.errors: list[str] = []

    def _play(self) -> hls.HlsPlayer:
        player = hls.HlsPlayer(self.stream.fetch, self.stream.resolve, self.errors.append)
        self.addCleanup(player.stop)
        return player

    async def test_downloads_each_segment_once_from_the_live_edge(self) -> None:
        player = self._play()
        await _wait_until(lambda: player.segments >= 8)
        seen = self.stream.segments()
        self.assertEqual(seen[:6], [103, 104, 105, 106, 107, 108])
        self.assertEqual(len(seen), len(set(seen)))
        self.assertTrue(player.healthy)
        self.assertEqual(player.quality, "160p")
        self.assertTrue(all("/160p/" in u for u in self.stream.requests[1:]))

    async def test_init_segment_is_fetched_once(self) -> None:
        self.stream.extra = ('#EXT-X-MAP:URI="init.mp4"',)
        player = self._play()
        await _wait_until(lambda: player.segments >= 5)
        self.assertEqual(sum("init.mp4" in u for u in self.stream.requests), 1)

    async def test_expired_address_is_renewed_quietly(self) -> None:
        player = self._play()
        await _wait_until(lambda: player.segments >= 3)
        self.stream.status = {"160p/list": 403}
        await _wait_until(lambda: self.stream.resolved >= 2)
        self.stream.status = {}
        before = player.segments
        await _wait_until(lambda: player.segments > before and player.healthy)

    async def test_failure_is_reported_once_and_recovers(self) -> None:
        self.stream.status = {"master": 404}
        player = self._play()
        await _wait_until(lambda: self.stream.resolved >= 4)
        self.assertFalse(player.healthy)
        self.assertEqual(self.errors, ["Yayın sunucusu HTTP 404 döndürdü."])
        self.stream.status = {}
        await _wait_until(lambda: player.healthy)
        self.assertEqual(player.error, "")

    async def test_missing_segments_do_not_count_as_watching(self) -> None:
        self.stream.status = {"/seg": 404}
        with patch.object(hls, "_STALL_SECONDS", 0.05):
            player = self._play()
            await _wait_until(lambda: self.errors)
        self.assertFalse(player.healthy)
        self.assertEqual(player.segments, 0)

    async def test_stop_ends_downloads(self) -> None:
        player = self._play()
        await _wait_until(lambda: player.segments >= 3)
        player.stop()
        await asyncio.sleep(0.02)
        count = len(self.stream.requests)
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.stream.requests), count)


class EngineCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = MinerEngine(store=LocalStore(Path(tmp.name)))

    def provider(self, key: str):
        return self.engine._runtimes[key].provider


class DataModeSettingTests(EngineCase):
    async def test_default_downloads_no_video(self) -> None:
        self.assertFalse(any(rt.provider.lowest_quality() for rt in self.engine._runtimes.values()))

    async def test_platform_choice_beats_the_general_one(self) -> None:
        self.engine.add_account("twitch")
        self.engine.update_config({"data_mode": "lowest", "platform_data_modes": {"twitch": "zero"}})
        self.assertTrue(self.provider("kick").lowest_quality())
        self.assertFalse(self.provider("twitch").lowest_quality())
        self.assertFalse(self.provider("twitch:2").lowest_quality())

    async def test_choices_are_merged_and_cleared_one_by_one(self) -> None:
        self.engine.update_config({"platform_data_modes": {"twitch": "lowest"}})
        cfg = self.engine.update_config({"platform_data_modes": {"kick": "lowest"}})
        self.assertEqual(cfg.platform_data_modes, {"twitch": DataMode.LOWEST, "kick": DataMode.LOWEST})
        cfg = self.engine.update_config({"platform_data_modes": {"twitch": ""}})
        self.assertEqual(cfg.platform_data_modes, {"kick": DataMode.LOWEST})
        with self.assertRaises(ValueError):
            self.engine.update_config({"platform_data_modes": {"kick": "4k"}})

    async def test_platforms_without_a_video_address_keep_signalling(self) -> None:
        self.engine.update_config({"data_mode": "lowest"})
        silent = {name for name, rt in self.engine._runtimes.items() if not rt.provider.lowest_quality()}
        self.assertEqual(silent, {"youtube", "douyu", "facebook"})

    async def test_running_watch_label_follows_the_setting(self) -> None:
        self.assertIn("Sıfır Video", self.provider("twitch").get_watch_mode_label())
        self.engine.update_config({"platform_data_modes": {"twitch": "lowest"}})
        self.assertIn("En Düşük Kalite", self.engine.get_state_snapshot()["platforms"]["twitch"]["watch_mode"])

    def test_old_browser_lite_choice_is_kept(self) -> None:
        old = {"kick_watch_mode": "browser_lite", "kick_browser_media_mode": "allow_lowest"}
        self.assertTrue(AppConfig.model_validate(old).lowest_quality("kick"))
        self.assertFalse(AppConfig.model_validate({**old, "kick_watch_mode": "ws_hls"}).lowest_quality("kick"))

    def test_env_settings(self) -> None:
        env = {"SDM_DATA_MODE": "lowest", "SDM_PLATFORM_DATA_MODES": "twitch=zero, kick=lowest, soop=hatalı"}
        with patch.dict("os.environ", env):
            over = load_runtime_env(load_file=False).config_overrides
        self.assertEqual((over["data_mode"], over["platform_data_modes"]), ("lowest", {"twitch": "zero", "kick": "lowest"}))


class ProviderPlaybackTests(EngineCase):
    def setUp(self) -> None:
        super().setUp()
        target = patch.object(hls.MediaPlaylist, "poll_seconds", 0.01)
        target.start()
        self.addCleanup(target.stop)
        self.stream = FakeStream()
        self.heads = 0

    async def _http(self, method: str, url: str, **_: object) -> httpx.Response:
        if method == "HEAD":
            self.heads += 1
            return httpx.Response(200)
        return await self.stream.fetch(url)

    def _channel(self, platform: str, login: str = "yayinci") -> LiveChannel:
        return LiveChannel(platform=platform, id=login, login=login, display_name=login, stream_id="5", playback_url=BASE, is_live=True)

    async def _start_chzzk(self):
        prov = self.provider("chzzk")
        prov.http_request = self._http
        prov._fetch_live_detail = AsyncMock(return_value=(True, BASE, "yayinci"))
        self.assertTrue(await prov.start_watch(self._channel("chzzk"), None))
        self.addAsyncCleanup(prov.stop_watch)
        return prov

    async def test_zero_video_downloads_no_segment(self) -> None:
        prov = await self._start_chzzk()
        self.assertEqual(await prov.tick_watch(), (True, None))
        self.assertEqual((self.stream.segments(), prov.video_status()), ([], None))
        self.assertEqual(self.heads, 1)

    async def test_switching_modes_while_watching(self) -> None:
        prov = await self._start_chzzk()
        self.engine.update_config({"platform_data_modes": {"chzzk": "lowest"}})
        await prov.tick_watch()
        await _wait_until(lambda: prov.video_status()["playing"])
        heads = self.heads
        self.assertEqual(await prov.tick_watch(), (True, None))
        self.assertEqual(self.heads, heads)  # video akarken ayrıca yoklama yapılmaz
        self.assertEqual(prov.video_status(), {"playing": True, "quality": "160p", "error": ""})
        self.engine.update_config({"platform_data_modes": {"chzzk": "zero"}})
        await prov.tick_watch()
        self.assertIsNone(prov.video_status())
        self.assertGreater(self.heads, heads)

    async def test_signal_continues_when_video_fails(self) -> None:
        self.engine.update_config({"data_mode": "lowest"})
        prov = await self._start_chzzk()
        self.stream.status = {"/seg": 500}
        for _ in range(3):
            self.assertEqual(await prov.tick_watch(), (True, None))
            await asyncio.sleep(0.02)
        self.assertGreater(self.heads, 0)

    async def test_changing_channel_restarts_the_player(self) -> None:
        self.engine.update_config({"data_mode": "lowest"})
        prov = self.provider("vkvideo")
        prov.http_request = self._http
        prov.play_video(self._channel("vkvideo", "bir"))
        first = prov._player
        prov.play_video(self._channel("vkvideo", "bir"))
        self.assertIs(prov._player, first)
        prov.play_video(self._channel("vkvideo", "iki"))
        self.assertIsNot(prov._player, first)
        await prov.stop_watch()
        self.assertIsNone(prov._player)

    async def test_twitch_reports_minutes_and_skips_the_second_channel(self) -> None:
        self.engine.update_config({"data_mode": "lowest", "twitch_watch_mode": "hls_head_and_spade"})
        prov = self.provider("twitch")
        prov.http_request = self._http
        prov._video_source = AsyncMock(return_value=BASE)
        prov._fetch_variant_playlist = AsyncMock(return_value="https://cdn.test/live/x.m3u8")
        prov._send_spade_gql = AsyncMock()
        prov._sync_topics = AsyncMock()
        self.assertTrue(await prov.start_watch(self._channel("twitch"), None))
        self.addAsyncCleanup(prov.stop_watch)
        prov.play_video(self._channel("twitch"))
        await _wait_until(lambda: prov.video_status()["playing"])
        self.assertEqual(await prov.tick_watch(), (True, None))
        prov._send_spade_gql.assert_awaited_once()
        player = prov._player
        await prov.start_side_watch(self._channel("twitch", "ikinci"))
        await prov.tick_side_watch()
        self.assertIs(prov._player, player)

    async def test_browser_lite_downloads_video_itself(self) -> None:
        self.engine.update_config({"kick_watch_mode": KickWatchMode.BROWSER_LITE, "platform_data_modes": {"kick": "lowest"}})
        prov = self.provider("kick")
        prov.http_request = self._http
        prov._current_channel = self._channel("kick")
        prov._last_live_check_at = time.monotonic()
        prov._browser_proc = type("Proc", (), {"returncode": None})()
        self.assertEqual(await prov.tick_watch(), (True, None))
        await _wait_until(lambda: prov.video_status()["playing"])
        self.assertIn("HLS", prov.get_watch_mode_label())
        prov._browser_proc = None
        await prov.stop_watch()

    async def test_soop_resolves_the_lowest_preset(self) -> None:
        prov = self.provider("soop")
        presets = [{"name": "auto", "bps": "0"}, {"name": "original", "bps": "8000"}, {"name": "sd", "bps": "500"}, {"name": "hd", "bps": "2000"}]
        prov._player_api = AsyncMock(side_effect=[
            {"RESULT": 1, "VIEWPRESET": presets, "RMD": "https://rmd.test", "BNO": "42", "CDN": "gs_cdn"},
            {"AID": "anahtar"},
        ])
        prov.http_request = AsyncMock(return_value=httpx.Response(200, json={"view_url": "https://cdn.test/a.m3u8"}))
        self.assertEqual(await prov._video_source(self._channel("soop")), "https://cdn.test/a.m3u8?aid=anahtar")
        self.assertEqual(
            prov.http_request.await_args.kwargs["params"], {"return_type": "gs_cdn_pc_web", "broad_key": "42-common-sd-hls"}
        )


class ProviderPlaybackAfterBootTests(ProviderPlaybackTests):
    """Bilgisayar yeni açılmışken (monotonic küçükken) de aynı davranış beklenir."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        real, start = time.monotonic, time.monotonic()
        patcher = patch("time.monotonic", lambda: real() - start + 5)
        patcher.start()
        cls.addClassCleanup(patcher.stop)


if __name__ == "__main__":
    unittest.main()
