"""429, doğrulama (challenge) ve geçici hata dayanıklılığı testleri — ağ erişimi gerektirmez."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from dropminer import engine as engine_mod
from dropminer.bandwidth import BandwidthTracker
from dropminer.engine import MinerEngine
from dropminer.models import AppConfig, LiveChannel, PlatformAccount, PlatformState, QueueItem
from dropminer.providers import AuthRequiredError, ChallengeRequiredError, ProviderError, RateLimitedError
from dropminer.providers.base import backoff_seconds, looks_like_challenge, parse_retry_after
from dropminer.providers.kick import KickProvider
from dropminer.storage import LocalStore
from dropminer.web.server import create_app

CHALLENGE_HTML = "<html><title>Just a moment...</title></html>"


def _provider(handler: Callable[[httpx.Request], httpx.Response]) -> KickProvider:
    prov = KickProvider(
        config_getter=AppConfig,
        bandwidth=BandwidthTracker(),
        log_fn=lambda *_: None,
        save_session_fn=lambda *_: None,
    )
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return prov


async def _wait_until(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    async def _poll() -> None:
        while not cond():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(_poll(), timeout)


class HttpGuardTests(unittest.IsolatedAsyncioTestCase):
    def test_retry_after_and_backoff(self) -> None:
        now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(parse_retry_after("120"), 120.0)
        self.assertEqual(parse_retry_after("Tue, 22 Dec 2026 12:01:30 GMT", now=now), 90.0)
        self.assertEqual(parse_retry_after("Tue, 22 Dec 2026 11:00:00 GMT", now=now), 0.0)
        for bad in (None, "", "soon", "-5", "²"):
            self.assertIsNone(parse_retry_after(bad, now=now) or None)
        self.assertEqual([backoff_seconds(n, 30, 900) for n in (1, 2, 3, 6, 5000)], [30, 60, 120, 900, 900])

    def test_challenge_header_detection(self) -> None:
        self.assertTrue(looks_like_challenge(403, "text/html", "", {"cf-mitigated": "challenge"}))
        self.assertFalse(looks_like_challenge(200, "text/html", "", {"cf-mitigated": "challenge"}))
        self.assertFalse(looks_like_challenge(403, "application/json", '{"error":"forbidden"}', {}))

    async def test_429_stops_requests_to_that_host_only(self) -> None:
        hits: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            hits.append(req.url.host)
            return httpx.Response(429, headers={"Retry-After": "120"}) if req.url.host == "a.test" else httpx.Response(200)

        prov = _provider(handler)
        with self.assertRaises(RateLimitedError) as ctx:
            await prov.http_request("GET", "https://a.test/1")
        self.assertAlmostEqual(ctx.exception.retry_after, 120, delta=1)
        with self.assertRaises(RateLimitedError):
            await prov.http_request("GET", "https://a.test/2")
        await prov.http_request("GET", "https://b.test/1")
        self.assertEqual(hits, ["a.test", "b.test"])

    async def test_parallel_429s_count_once_and_success_resets(self) -> None:
        status = 429

        async def handler(_: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.01)
            return httpx.Response(status)

        prov = _provider(handler)  # type: ignore[arg-type]
        results = await asyncio.gather(
            *[prov.http_request("GET", f"https://a.test/{i}") for i in range(10)], return_exceptions=True
        )
        self.assertTrue(all(isinstance(r, RateLimitedError) for r in results))
        self.assertEqual(prov._host_cooldowns["a.test"][1], 1)

        prov._host_cooldowns["a.test"] = (0.0, 1)  # süre doldu, ikinci ihlal
        with self.assertRaises(RateLimitedError) as ctx:
            await prov.http_request("GET", "https://a.test/x")
        self.assertAlmostEqual(ctx.exception.retry_after, 60, delta=1)

        prov._host_cooldowns["a.test"] = (0.0, 2)
        status = 200
        await prov.http_request("GET", "https://a.test/x")
        self.assertNotIn("a.test", prov._host_cooldowns)

    async def test_challenge_blocks_until_cleared(self) -> None:
        hits = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal hits
            hits += 1
            return httpx.Response(403, html=CHALLENGE_HTML)

        prov = _provider(handler)
        for _ in range(3):
            with self.assertRaises(ChallengeRequiredError):
                await prov.http_request("GET", "https://kick.test/")
        self.assertEqual(hits, 1)
        prov.clear_challenge()
        with self.assertRaises(ChallengeRequiredError):
            await prov.http_request("GET", "https://kick.test/")
        self.assertEqual(hits, 2)
        self.assertEqual(prov.get_site_url(), "https://kick.com/")


class EngineRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = MinerEngine(store=LocalStore(Path(tmp.name)))
        self.rt = self.engine._runtimes["kick"]
        self.prov = self.rt.provider
        self.rt.status.account = PlatformAccount(platform="kick", authenticated=True, username="u")
        self.fetch_errors: list[Exception] = []
        self.fetch_count = 0
        self.session_valid = True
        self.notes: list[str] = []

        async def fetch() -> list:
            self.fetch_count += 1
            if self.fetch_errors:
                raise self.fetch_errors.pop(0)
            return []

        async def validate() -> PlatformAccount:
            return PlatformAccount(platform="kick", authenticated=self.session_valid, username="u")

        async def login(_: dict) -> PlatformAccount:
            self.session_valid = True
            return await validate()

        async def notify(*, title: str, **_: object) -> tuple[bool, None]:
            self.notes.append(title)
            return True, None

        async def followed() -> list:
            return []

        self.prov.followed_live = followed  # type: ignore[method-assign]
        self.prov.fetch_campaigns = fetch  # type: ignore[method-assign]
        self.prov.validate_session = validate  # type: ignore[method-assign]
        self.prov.login_with_credentials = login  # type: ignore[method-assign]
        self.engine._send_notification = notify  # type: ignore[method-assign]

    async def asyncTearDown(self) -> None:
        await self.engine.stop_all()

    async def _halt(self, exc: Exception) -> None:
        self.fetch_errors.append(exc)
        await self.engine.start_platform("kick")
        await _wait_until(lambda: not self.rt.status.running and bool(self.notes))

    async def test_challenge_pauses_notifies_once_and_user_resumes(self) -> None:
        self.engine.queue = [QueueItem(platform="kick", channel="c", status="live")]
        await self._halt(ChallengeRequiredError("doğrulama"))
        att = self.rt.status.attention
        assert att is not None
        self.assertEqual((att.kind, att.mining_paused, att.action_url), ("challenge", True, "https://kick.com/"))
        self.assertIsNotNone(att.retry_at)
        self.assertEqual(self.rt.status.state, PlatformState.AUTH_REQUIRED)
        self.assertEqual(self.engine.queue[0].status, "queued")

        # Sorun sürüyorsa tekrar duraklar ama ikinci bildirim gönderilmez
        self.fetch_errors.append(ChallengeRequiredError("doğrulama"))
        await self.engine.resume_platform("kick")
        await _wait_until(lambda: not self.rt.status.running)
        self.assertEqual(self.rt.challenge_strikes, 2)
        self.assertEqual(len(self.notes), 1)

        await self.engine.resume_platform("kick")
        await _wait_until(lambda: self.rt.status.state == PlatformState.WAITING)
        self.assertTrue(self.rt.status.running)
        self.assertIsNone(self.rt.status.attention)
        self.assertIsNone(self.rt.recheck_task)

    async def test_challenge_auto_recovers_after_cooldown(self) -> None:
        with patch.object(engine_mod, "_CHALLENGE_RECHECK_BASE", 0.02):
            await self._halt(ChallengeRequiredError("doğrulama"))
            await _wait_until(lambda: self.rt.status.state == PlatformState.WAITING)
        self.assertTrue(self.rt.status.running)

    async def test_stop_cancels_auto_recovery(self) -> None:
        with patch.object(engine_mod, "_CHALLENGE_RECHECK_BASE", 0.05):
            await self._halt(ChallengeRequiredError("doğrulama"))
            await self.engine.stop_platform("kick")
            count = self.fetch_count
            await asyncio.sleep(0.12)
        self.assertEqual(self.fetch_count, count)
        self.assertFalse(self.rt.status.running)
        assert self.rt.status.attention is not None
        self.assertFalse(self.rt.status.attention.mining_paused)

    async def test_expired_session_resumes_after_login(self) -> None:
        self.session_valid = False
        await self._halt(AuthRequiredError("süre doldu"))
        self.assertFalse(self.rt.status.account.authenticated)
        self.assertIsNone(self.rt.recheck_task)
        with self.assertRaises(AuthRequiredError):
            await self.engine.resume_platform("kick")
        await self.engine.login_with_token("kick", {"token": "x"})
        await _wait_until(lambda: self.rt.status.state == PlatformState.WAITING)
        self.assertTrue(self.rt.status.running)

    def _fake_login_window(self, stdout: bytes, on_open: Callable[[], None] = lambda: None) -> object:
        class _Proc:
            returncode = 0

            async def communicate(self) -> tuple[bytes, bytes]:
                on_open()
                await asyncio.sleep(0.05)
                return stdout, b""

        async def _spawn(*_: object, **__: object) -> _Proc:
            return _Proc()

        self.engine.browser_support_available = True
        return patch("asyncio.create_subprocess_exec", _spawn)

    async def test_verification_window_resumes_mining(self) -> None:
        await self._halt(ChallengeRequiredError("doğrulama"))
        with self._fake_login_window(b'log\n{"ok": true, "credentials": {"session_token": "x"}}\n'):  # type: ignore[attr-defined]
            await self.engine.launch_browser_login("kick")
        await _wait_until(lambda: self.rt.status.state == PlatformState.WAITING)
        self.assertTrue(self.rt.status.running)
        self.assertIsNone(self.rt.status.attention)
        self.assertIsNone(self.rt.recheck_task)

    async def test_closed_window_keeps_warning_and_blocks_auto_retry_meanwhile(self) -> None:
        counts: list[int] = []
        with (
            patch.object(engine_mod, "_CHALLENGE_RECHECK_BASE", 0.01),
            patch.object(engine_mod, "_LOGIN_WINDOW_POLL_SECONDS", 0.01),
        ):
            self.rt.login_task_active = True  # pencere açıkken otomatik deneme beklemeli
            await self._halt(ChallengeRequiredError("doğrulama"))
            await asyncio.sleep(0.05)
            counts.append(self.fetch_count)
            self.assertFalse(self.rt.status.running)
            self.rt.login_task_active = False
            await _wait_until(lambda: self.rt.status.state == PlatformState.WAITING)
        self.assertEqual(counts, [1])

        await self.engine.stop_platform("kick")
        self.notes.clear()
        await self._halt(ChallengeRequiredError("doğrulama"))
        with self._fake_login_window(b'{"ok": false, "error": "kapatildi"}\n'):  # type: ignore[attr-defined]
            with self.assertRaises(ProviderError):
                await self.engine.launch_browser_login("kick")
        assert self.rt.status.attention is not None
        self.assertEqual(self.rt.status.attention.kind, "challenge")
        self.assertEqual(self.rt.status.status_message, "Doğrulama gerekiyor")
        self.assertTrue(self.rt.resume_pending)

    async def test_transient_errors_do_not_kill_worker(self) -> None:
        self.fetch_errors = [httpx.ConnectError("ağ yok"), RateLimitedError("429", 1)]
        delays: list[float] = []
        kinds: list[str | None] = []

        async def fake_sleep(rt, seconds: float) -> None:
            delays.append(seconds)
            kinds.append(rt.status.attention.kind if rt.status.attention else None)
            if len(delays) >= 3:
                await rt.stop_event.wait()

        self.engine._sleep_interruptible = fake_sleep  # type: ignore[method-assign]
        await self.engine.start_platform("kick")
        await _wait_until(lambda: len(delays) == 3)
        self.assertEqual(delays, [30, 2, 90])
        self.assertEqual(kinds, ["connection", "rate_limit", None])
        self.assertTrue(self.rt.status.running)
        self.assertEqual(self.notes, [])

    async def test_swallowed_challenge_still_pauses(self) -> None:
        async def fetch() -> list:
            self.prov.pending_challenge = ChallengeRequiredError("yutuldu")
            return []

        self.prov.fetch_campaigns = fetch  # type: ignore[method-assign]
        await self.engine.start_platform("kick")
        await _wait_until(lambda: not self.rt.status.running)
        assert self.rt.status.attention is not None
        self.assertEqual(self.rt.status.attention.kind, "challenge")

    async def test_queue_survives_channel_lookup_errors(self) -> None:
        async def resolve(login: str) -> LiveChannel:
            if login == "bad":
                raise httpx.ReadTimeout("zaman aşımı")
            return LiveChannel(platform="kick", id="1", login=login, display_name=login)

        async def start(*_: object) -> bool:
            return True

        self.prov.resolve_channel = resolve  # type: ignore[method-assign]
        self.prov.start_watch = start  # type: ignore[method-assign]
        self.engine.queue = [QueueItem(platform="kick", channel="bad"), QueueItem(platform="kick", channel="good")]
        self.engine.queue_running = True
        self.rt.status.queue_active = True
        self.assertTrue(await self.engine._pick_and_start_watch(self.rt))
        self.assertEqual([q.status for q in self.engine.queue], ["retry", "live"])

    async def test_startup_retries_when_network_is_not_ready(self) -> None:
        self.engine.config.auto_start_mining = True
        self.engine.config.enabled_platforms = {n: n == "kick" for n in self.engine._runtimes}
        for name, rt in self.engine._runtimes.items():
            rt.status.enabled = name == "kick"
            if name != "kick":
                rt.provider.has_saved_credentials = lambda: False  # type: ignore[method-assign]
                rt.provider.supports_public_campaigns = False
        self.rt.status.account = PlatformAccount(platform="kick")
        self.prov.has_saved_credentials = lambda: True  # type: ignore[method-assign]
        real_validate = self.prov.validate_session
        calls = 0

        async def flaky() -> PlatformAccount:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("ağ hazır değil")
            return await real_validate()

        self.prov.validate_session = flaky  # type: ignore[method-assign]
        with patch.object(engine_mod, "_CONNECTION_RECHECK_BASE", 0.02):
            await self.engine.startup()
            await _wait_until(lambda: self.rt.status.running)
        await self.engine.shutdown()


class ResumeApiTests(unittest.TestCase):
    def test_resume_endpoint_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = MinerEngine(store=LocalStore(Path(tmp)))

            async def limited(*_: object, **__: object) -> None:
                raise RateLimitedError("429", 41.2)

            client = TestClient(create_app(engine))
            self.assertEqual(client.post("/api/miner/yok/resume").status_code, 404)
            self.assertEqual(client.post("/api/miner/kick/resume").status_code, 401)
            with patch.object(engine, "resume_platform", limited):
                res = client.post("/api/miner/kick/resume")
            self.assertEqual((res.status_code, res.headers["retry-after"]), (429, "42"))


if __name__ == "__main__":
    unittest.main()
