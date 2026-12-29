"""Bulunup düzeltilen hataların bir daha çıkmaması için testler — ağ erişimi gerektirmez."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dropminer.bandwidth import BandwidthTracker
from dropminer.cookies_io import cookies_to_login_payload, parse_netscape_cookies
from dropminer.desktop import HELPER_PROXY_ENV, open_helper
from dropminer.engine import MinerEngine, parse_queue_target, select_candidate_campaigns
from dropminer.env_config import RuntimeEnv
from dropminer.models import AppConfig, LiveChannel, PlatformAccount, QueueItem
from dropminer.notifications import Notifier
from dropminer.providers.base import AuthRequiredError, PlatformProvider, ProviderError, RateLimitedError, proxy_problem
from dropminer.providers.registry import PLATFORMS
from dropminer.providers.steam import SteamProvider
from dropminer.providers.twitch import _StreamView
from dropminer.storage import LocalStore
from dropminer.web.server import create_app
from tests.test_features import FeatureCase
from tests.test_realtime import _campaign, _channel, _reward

STEAM_ID = "76561198000000001"


def _http(prov: PlatformProvider, handler: Callable[[httpx.Request], httpx.Response]) -> PlatformProvider:
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)
    return prov


def _make(name: str, handler: Callable[[httpx.Request], httpx.Response], session: dict[str, Any] | None = None, **config: Any) -> Any:
    cfg = AppConfig(**config)
    prov = PLATFORMS[name](
        config_getter=lambda: cfg, bandwidth=BandwidthTracker(), log_fn=lambda *_: None,
        save_session_fn=lambda *_: None, initial_session=session or {},
    )
    return _http(prov, handler)


def _status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _req: httpx.Response(code, json={})


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def _config(self, **data: Any) -> tuple[AppConfig, LocalStore]:
        (self.dir / "config.json").write_text(json.dumps(data), encoding="utf-8")
        store = LocalStore(self.dir)
        return store.load_config(), store

    def test_one_bad_setting_does_not_reset_the_others(self) -> None:
        config, store = self._config(priority_games=["Rust"], timezone="Mars/Olympus", stall_rotate_minutes="çok", language="de")
        self.assertEqual((config.priority_games, config.language, config.timezone), (["Rust"], "de", ""))
        self.assertTrue(any("timezone" in p for p in store.problems))
        self.assertTrue((self.dir / "config.bozuk.json").exists())  # eski dosya kaybolmaz

    def test_unreadable_queue_rows_do_not_drop_the_rest(self) -> None:
        good = QueueItem(platform="kick", channel="a", label="a", url="").model_dump(mode="json")
        (self.dir / "queue.json").write_text(json.dumps([{"platform": 5}, good, "x"]), encoding="utf-8")
        store = LocalStore(self.dir)
        store.queue_path = self.dir / "queue.json"
        self.assertEqual([q.channel for q in store.load_queue()], ["a"])

    def test_bad_env_override_is_reported_and_skipped(self) -> None:
        env = RuntimeEnv(data_dir=self.dir, config_overrides={"timezone": "Yok/Yer", "language": "fr"})
        engine = MinerEngine(store=LocalStore(self.dir), runtime_env=env)
        self.assertEqual((engine.config.language, engine.config.timezone), ("fr", ""))
        self.assertTrue(any("timezone" in e["message"] for e in engine.get_logs(50)))


class SelectionTests(FeatureCase):
    def test_manual_order_beats_the_game_list(self) -> None:
        camps = [_campaign("a", "Rust"), _campaign("b", "Dota")]
        config = AppConfig(priority_games=["Rust"])
        self.assertEqual([c.id for c in select_candidate_campaigns(camps, config, order=["b"])], ["b", "a"])

    def test_watch_list_channels_are_not_filtered_by_game(self) -> None:
        camp = _campaign("w", "Kanal adı")
        config = AppConfig(priority_games=["Rust"], only_listed_games=True)
        self.assertEqual(select_candidate_campaigns([camp], config), [])
        self.assertEqual(select_candidate_campaigns([camp.model_copy(update={"from_watchlist": True})], config)[0].id, "w")

    async def test_pinned_campaign_comes_first_and_survives_restart(self) -> None:
        self.rt.campaigns = [_campaign("a", "A", hours=2), _campaign("b", "B", hours=9)]
        self.engine._set_pin(self.rt, "b")
        self.assertEqual([c.id for c in self.engine._watch_order(self.rt)], ["b", "a"])
        again = MinerEngine(store=self.store)
        self.assertEqual(again._runtimes["twitch"].status.manual_campaign_id, "b")

    async def test_finished_pin_is_dropped(self) -> None:
        self.rt.campaigns = [_campaign("a", "A", _reward("r", 60, 60)), _campaign("b", "B")]
        self.engine._set_pin(self.rt, "a")
        self.engine._drop_stale_pin(self.rt)
        self.assertIsNone(self.rt.status.manual_campaign_id)
        self.assertEqual(self.store.load_json("pins.json", {}), {})

    async def test_new_owner_does_not_inherit_the_old_account(self) -> None:
        self.engine._note_owner(self.rt, PlatformAccount(platform="twitch", authenticated=True, user_id="1"))
        self.engine.claimed_ids["twitch"] = {"x": "2026-12-01"}
        self.engine._note_owner(self.rt, PlatformAccount(platform="twitch", authenticated=True, user_id="1"))
        self.assertIn("twitch", self.engine.claimed_ids)
        self.engine._note_owner(self.rt, PlatformAccount(platform="twitch", authenticated=True, user_id="2"))
        self.assertNotIn("twitch", self.engine.claimed_ids)


class QueueTests(FeatureCase):
    def _add(self, platform: str = "twitch", channel: str = "kuyruk", **extra: Any) -> QueueItem:
        item = QueueItem(platform=platform, channel=channel, label=channel, url="", **extra)
        self.engine.queue.append(item)
        return item

    async def test_queue_resumes_when_its_channel_goes_live(self) -> None:
        item = self._add(status="retry", retry_after_ts=time.time() - 1)
        self.engine.queue_running = self.rt.status.queue_active = self.rt.status.running = True
        self.rt.campaigns = [_campaign("a", "A")]
        self.engine._begin_session(self.rt, _channel("drop", "A"), self.rt.campaigns[0], manual=False, status_message="")
        await self.engine._return_to_queue(self.rt)
        self.assertIsNotNone(self.rt.status.watch_session)  # hâlâ çevrimdışı: drop izlemesi sürer
        self.assertEqual(item.status, "retry")
        item.retry_after_ts = 0
        self.live = [_channel("kuyruk", "A")]
        await self.engine._return_to_queue(self.rt)
        self.assertIsNone(self.rt.status.watch_session)

    async def test_starting_one_queue_does_not_stop_the_other(self) -> None:
        self.engine.queue_running = self.rt.status.queue_active = True
        await self.engine.start_queue("kick")
        self.assertTrue(self.engine.queue_running)

    async def test_interrupted_queue_item_returns_to_the_queue(self) -> None:
        item = self._add(status="live")
        session = self.engine._begin_session(self.rt, _channel("kuyruk", "A"), None, manual=False, status_message="")
        (session or self.rt.status.watch_session).queue_item_id = item.id
        await self.engine._end_session(self.rt)
        self.assertEqual(item.status, "queued")


class TurnTests(FeatureCase):
    platform = "soop"

    async def test_channels_take_turns_when_progress_is_unknown(self) -> None:
        self.rt.campaigns = [_campaign("a", "A", hours=2), _campaign("b", "B", hours=9)]
        self.engine._begin_session(self.rt, _channel("x", "A"), self.rt.campaigns[0], manual=False, status_message="")
        session = self.rt.status.watch_session
        self.engine._count_watched(self.rt, session, 59 * 60)
        self.assertIsNone(await self.engine._take_turns(self.rt, session, self.rt.campaigns[0]))
        self.engine._count_watched(self.rt, session, 60)
        self.assertEqual(self.rt.campaigns[0].watched_minutes, 60)
        self.assertEqual(await self.engine._take_turns(self.rt, session, self.rt.campaigns[0]), 0.0)
        self.assertEqual([c.id for c in self.engine._candidates(self.rt)], ["b", "a"])


class NotifierTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_slow_channel_does_not_delay_the_others(self) -> None:
        order: list[str] = []

        async def handler(req: httpx.Request) -> httpx.Response:
            if "discord" in req.url.host:
                await asyncio.sleep(0.2)
            order.append(req.url.host)
            return httpx.Response(500 if "discord" in req.url.host else 200, json={"ok": True})

        real = httpx.AsyncClient
        with patch("httpx.AsyncClient", lambda **_: real(transport=httpx.MockTransport(handler))):
            ok, error = await Notifier().notify(
                event="test", title="t", message="m", webhook_url="https://discord.com/api/webhooks/1/x", json_webhook_url="https://hook.example/x"
            )
        self.assertEqual(order, ["hook.example", "discord.com"])
        self.assertFalse(ok)
        self.assertIn("500", error or "")


class PanelGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = MinerEngine(store=LocalStore(Path(tmp.name)))
        self.client = TestClient(create_app(self.engine), base_url="http://127.0.0.1:8765")

    def test_other_sites_cannot_use_a_panel_without_password(self) -> None:
        self.assertEqual(self.client.get("/api/state").status_code, 200)
        for host in ("192.168.1.20:8765", "raspberrypi:8765", "pi.local:8765", "[::1]:8765"):
            self.assertEqual(self.client.get("/api/state", headers={"Host": host}).status_code, 200, host)
        self.assertEqual(self.client.get("/api/state", headers={"Host": "evil.example"}).status_code, 403)
        for origin, code in (("https://evil.example", 403), ("null", 403), ("http://127.0.0.1:8765", 200), ("chrome-extension://abc", 200)):
            self.assertEqual(self.client.post("/api/logs/clear", headers={"Origin": origin}).status_code, code, origin)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws/events", headers={"Origin": "https://evil.example"}):
                pass
        self.assertEqual(self.client.get("/").headers["X-Frame-Options"], "DENY")

    def test_invalid_setting_is_explained(self) -> None:
        for body in ({"timezone": "Mars/Olympus"}, {"proxy_url": "127.0.0.1:8080"}):
            res = self.client.put("/api/config", json=body)
            self.assertEqual(res.status_code, 422, body)
            self.assertIsInstance(res.json()["detail"], str)
        self.assertEqual(self.engine.config.proxy_url, "")

    def test_socks_proxy_needs_its_packages(self) -> None:
        self.assertIsNone(proxy_problem("http://127.0.0.1:8080"))
        with patch("dropminer.providers.base.find_spec", return_value=None):
            res = self.client.put("/api/config", json={"proxy_url": "socks5://127.0.0.1:1080"})
        self.assertEqual(res.status_code, 422)
        self.assertIn("pip install", res.json()["detail"])


class HelperTests(unittest.IsolatedAsyncioTestCase):
    async def test_helper_window_gets_the_proxy_out_of_sight(self) -> None:
        calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

        async def spawn(*args: Any, **kwargs: Any) -> None:
            calls.append((args, kwargs))

        with patch("asyncio.create_subprocess_exec", spawn):
            await open_helper("login", ["--platform", "kick"], proxy_url="http://u:gizli@p:1")
        args, kwargs = calls[0]
        self.assertNotIn("gizli", " ".join(map(str, args)))  # komut satırını bilgisayardaki herkes görebilir
        self.assertEqual(kwargs["env"][HELPER_PROXY_ENV], "http://u:gizli@p:1")
        self.assertNotIn(HELPER_PROXY_ENV, os.environ)

    def test_queue_accepts_old_soop_address(self) -> None:
        self.assertEqual(parse_queue_target("https://play.sooplive.co.kr/abc/123")[:2], ("soop", "abc"))


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_trouble_is_not_mistaken_for_signing_out(self) -> None:
        for name, session in (("vkvideo", {"cookie_header": "auth=x"}), ("bilibili", {"sessdata": "x", "cookie_header": "SESSDATA=x"})):
            with self.assertRaises(ProviderError, msg=name):
                await _make(name, _status(500), session).validate_session()
        self.assertFalse((await _make("vkvideo", _status(401), {"cookie_header": "auth=x"}).validate_session()).authenticated)

    async def test_failed_listing_is_not_an_empty_listing(self) -> None:
        for name in ("soop", "chzzk"):
            with self.assertRaises(ProviderError, msg=name):
                await _make(name, _status(500), {"nid_aut": "a", "nid_ses": "b"}).fetch_campaigns()

    async def test_soop_checks_that_the_channel_is_live(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            live = b"bid=acik" in req.content
            return httpx.Response(200, json={"CHANNEL": {"RESULT": 1, "BJNICK": "Açık", "BNO": "9"} if live else {"RESULT": 0}})

        prov = _make("soop", handler)
        self.assertIsNone(await prov.resolve_channel("kapali"))
        channel = await prov.resolve_channel("https://play.sooplive.com/acik")
        self.assertEqual((channel.login, channel.display_name, channel.stream_id), ("acik", "Açık", "9"))

    async def test_kick_searches_the_whole_streamer_list_and_right_game(self) -> None:
        asked: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            slug = req.url.path.rsplit("/", 1)[1]
            asked.append(slug)
            game = {"k1": 7, "k30": 5}.get(slug)
            live = {"id": 1, "is_live": True, "categories": [{"id": game, "name": "x"}]} if game else None
            return httpx.Response(200, json={"id": 1, "slug": slug, "livestream": live})

        prov = _make("kick", handler)
        camp = _campaign("c", "5", acl=tuple(f"k{i}" for i in range(40)))
        self.assertEqual(await prov.find_live_channels(camp), [])  # k1 yayında ama başka oyunda
        self.assertEqual([c.login for c in await prov.find_live_channels(camp)], ["k30"])
        self.assertEqual(len(asked), 48)

    async def test_twitch_progress_reports_an_ended_session(self) -> None:
        prov = _make("twitch", _status(401), {"access_token": "x"})
        with self.assertRaises(AuthRequiredError):
            await prov.refresh_progress([], _channel("a", "5"))
        limited = _make("twitch", lambda _r: httpx.Response(429, headers={"Retry-After": "60"}), {"access_token": "x"})
        with self.assertRaises(RateLimitedError):
            await limited.refresh_progress([], _channel("a", "5"))

    async def test_twitch_requests_every_new_piece_of_the_stream_once(self) -> None:
        heads: list[str] = []
        pieces = ["a", "b", "c"]

        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "HEAD":
                heads.append(req.url.path.strip("/"))
                return httpx.Response(200)
            return httpx.Response(200, text="#EXTM3U\n" + "\n".join(f"https://v.test/{p}" for p in pieces))

        prov = _make("twitch", handler, {"access_token": "x"})
        view = _StreamView(_channel("k", "5"), "https://v.test/list.m3u8", time.monotonic(), last_spade_at=time.monotonic())
        self.assertEqual(await prov._tick_view(view), (True, None))
        pieces[:] = ["b", "c", "d", "e"]
        self.assertEqual(await prov._tick_view(view), (True, None))
        self.assertEqual(heads, ["a", "b", "c", "d", "e"])

    async def test_twitch_follows_are_read_page_by_page(self) -> None:
        prov = _make("twitch", _status(200))
        pages: list[str | None] = []

        async def gql(op: dict[str, Any]) -> dict[str, Any]:
            cursor = op["variables"].get("cursor")
            pages.append(cursor)
            first = 0 if cursor is None else 100
            edges = [{"cursor": str(i), "node": {"login": f"f{i}"}} for i in range(first, first + 100)]
            return {"data": {"user": {"follows": {"edges": edges, "pageInfo": {"hasNextPage": True}}}}}

        async def info(logins: list[str], limit: int = 60) -> list[LiveChannel]:
            return [_channel(x, "5") for x in logins[:limit]]

        prov._gql_request, prov._bulk_stream_info = gql, info
        self.assertEqual(len(await prov.followed_live()), 200)
        self.assertEqual(pages, [None, "99"])


class SteamSessionTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _cookie(expires_in: float) -> str:
        claims = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + expires_in}).encode()).decode().rstrip("=")
        return f"{STEAM_ID}%7C%7Ceyx.{claims}.imza"

    def _prov(self, expires_in: float, *, refresh: bool = True, code: int = 200) -> SteamProvider:
        self.sent: list[tuple[str, str]] = []
        fresh = self._cookie(86400)

        def handler(req: httpx.Request) -> httpx.Response:
            self.sent.append((req.url.host, req.headers.get("cookie", "")))
            if req.url.host == "login.steampowered.com":
                if code != 200:
                    return httpx.Response(code)
                return httpx.Response(302, headers={"location": "https://steamcommunity.com/login/settoken?nonce=x"})
            if req.url.path == "/login/settoken":
                return httpx.Response(200, headers={"set-cookie": f"steamLoginSecure={fresh}; path=/; secure; HttpOnly"})
            return httpx.Response(200, json={})

        session = {"steamLoginSecure": self._cookie(expires_in), "sessionid": "s"}
        if refresh:
            session["steamRefresh_steam"] = "yenileme"
        return _make("steam", handler, session)

    async def test_session_is_renewed_before_it_ends(self) -> None:
        prov = self._prov(600)
        self.assertTrue((await prov.validate_session()).authenticated)
        self.assertGreater(prov._session_expiry() or 0, time.time() + 80000)
        # Yenileme çerezi yalnızca Steam'in giriş sunucusuna gider
        self.assertEqual([host for host, cookie in self.sent if "yenileme" in cookie], ["login.steampowered.com"])
        self.assertNotIn("yenileme", prov._cookie_header())

    async def test_fresh_session_is_left_alone(self) -> None:
        self.assertTrue((await self._prov(80000).validate_session()).authenticated)
        self.assertEqual(self.sent, [])

    async def test_expired_session_is_reported(self) -> None:
        for prov in (self._prov(-5, refresh=False), self._prov(-5, code=500)):
            account = await prov.validate_session()
            self.assertFalse(account.authenticated)
            self.assertIn("süresi doldu", account.error or "")
            prov.account.authenticated = True
            with self.assertRaises(AuthRequiredError):
                await prov.fetch_campaigns()

    def test_imported_cookies_keep_the_right_session_id(self) -> None:
        text = "\n".join(
            f"{domain}\tFALSE\t/\tTRUE\t0\t{name}\t{value}"
            for domain, name, value in (
                ("steamcommunity.com", "steamLoginSecure", "a"), ("steamcommunity.com", "sessionid", "dogru"),
                ("login.steampowered.com", "sessionid", "yanlis"), ("login.steampowered.com", "steamRefresh_steam", "r"),
                ("notsteamcommunity.com", "sessionid", "sahte"),
            )
        )
        payload = cookies_to_login_payload("steam", parse_netscape_cookies(text, "steam"))
        self.assertEqual(payload, {"steam_login_secure": "a", "sessionid": "dogru", "steamRefresh_steam": "r"})


if __name__ == "__main__":
    unittest.main()
