"""Panelin içindeki giriş penceresi: gerçek bir tarayıcı, sahte bir giriş sayfası ve panelin WebSocket'i."""

from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dropminer import web_login
from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv
from dropminer.models import PlatformAccount
from dropminer.storage import LocalStore
from dropminer.web.server import create_app
from dropminer.web_login import WebLogin, find_browser

SECRET = "gizli-oturum-degeri"
PAGE = """<!doctype html><meta charset=utf-8><style>body{margin:0}input,button,a{position:absolute;left:0;width:300px;height:40px;font-size:20px}</style>
<form method=post action=/login><input name=user style="top:0"><input name=pass type=password style="top:60px"><button style="top:120px">Giriş</button></form>
<a href="/popup" target=_blank rel=opener style="top:200px;display:block">Google ile giriş</a>"""


class _Site(BaseHTTPRequestHandler):
    posted: list[str] = []

    def _reply(self, body: str, cookie: str = "") -> None:
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        if cookie:
            self.send_header("set-cookie", cookie)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self) -> None:  # noqa: N802
        self._reply("<title>p</title><script>alert('merhaba')</script><button style='position:absolute;left:0;top:0;width:300px;height:60px' onclick='window.close()'>Kapat</button>" if self.path == "/popup" else PAGE)

    def do_POST(self) -> None:  # noqa: N802
        self.posted.append(self.rfile.read(int(self.headers["content-length"])).decode())
        self._reply("tamam", f"session_token={SECRET}; HttpOnly; Path=/")

    def log_message(self, *args: Any) -> None:
        pass


class WebLoginCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.store = LocalStore(Path(folder.name))
        self.engine = MinerEngine(store=self.store)
        self.profile = self.store.data_dir / "login_profile"
        self.payloads: list[dict[str, Any]] = []

        async def login(platform: str, payload: dict[str, Any]) -> PlatformAccount:
            self.payloads.append(payload)
            return PlatformAccount(platform="kick", authenticated=True, username="deneme_hesabi")

        self.engine.login_with_token = login  # type: ignore[method-assign]

    def _logs(self) -> str:
        return "\n".join(entry["message"] for entry in self.engine.get_logs(200))


class AccessTests(WebLoginCase):
    def _closed(self, client: TestClient, path: str, **headers: str) -> int:
        with self.assertRaises(WebSocketDisconnect) as caught, client.websocket_connect(path, headers=headers) as ws:
            ws.receive_json()
        return caught.exception.code

    def test_window_needs_the_panel_password(self) -> None:
        client = TestClient(create_app(self.engine, RuntimeEnv(web_password="uzun-bir-sifre")), base_url="https://a-b.trycloudflare.com")
        self.assertEqual(self._closed(client, "/ws/login/kick", **{"cf-ray": "1", "host": "a-b.trycloudflare.com", "origin": "https://a-b.trycloudflare.com"}), 4401)
        self.assertIsNone(self.engine.web_login.current)

    def test_other_sites_cannot_open_the_window(self) -> None:
        client = TestClient(create_app(self.engine, RuntimeEnv()), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5))
        self._closed(client, "/ws/login/kick", origin="https://kotu.example")
        self.assertIsNone(self.engine.web_login.current)

    def test_missing_browser_and_code_login_are_explained(self) -> None:
        client = TestClient(create_app(self.engine, RuntimeEnv()), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5))
        with patch.object(web_login, "find_browser", return_value=None):
            for platform, text in (("kick", "Chromium"), ("twitch", "kodla"), ("yok", "")):
                with client.websocket_connect(f"/ws/login/{platform}") as ws:
                    reply = ws.receive_json()
                self.assertEqual(reply["state"], "error")
                self.assertIn(text, reply["message"])
            self.assertFalse(self.engine.get_state_snapshot()["web_login_available"])


@unittest.skipUnless(find_browser(), "bu bilgisayarda Chromium tabanlı tarayıcı yok")
class BrowserTests(WebLoginCase):
    def setUp(self) -> None:
        super().setUp()
        _Site.posted = []
        site = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        provider = self.engine._runtimes["kick"].provider
        spec = {**provider.get_login_spec(), "login_url": f"http://127.0.0.1:{site.server_port}/"}
        provider.get_login_spec = lambda: spec  # type: ignore[method-assign]
        self._patch(patch.dict(web_login.PLATFORM_DOMAINS, {"kick": ("127.0.0.1",)}))
        self._patch(patch.object(web_login, "_SETTLE_SECONDS", 0.1))
        self._patch(patch.object(web_login, "_POLL_SECONDS", 0.2))

    def _patch(self, patcher: Any) -> None:
        patcher.start()
        self.addCleanup(patcher.stop)

    @contextlib.contextmanager
    def _window(self, client: TestClient) -> Any:
        """Pencereyi açar; gelen iletiler ayrı iş parçacığında okunur ki gelmeyen bir ileti testi kilitlemesin."""
        with client.websocket_connect("/ws/login/kick") as ws:
            inbox: queue.Queue[Any] = queue.Queue()

            def read() -> None:
                with contextlib.suppress(Exception):
                    while (message := ws.receive())["type"] != "websocket.close":
                        inbox.put(message.get("bytes") or json.loads(message["text"]))

            threading.Thread(target=read, daemon=True).start()
            ws.inbox = inbox
            yield ws

    def _until(self, ws: Any, check: Any, seconds: float = 60) -> Any:
        """İstenen ileti gelene kadar görüntü ve durumları okur."""
        deadline = time.monotonic() + seconds
        seen: list[Any] = []
        while (left := deadline - time.monotonic()) > 0:
            try:
                value = ws.inbox.get(timeout=left)
            except queue.Empty:
                break
            if isinstance(value, bytes):
                self.assertEqual(value[:2], b"\xff\xd8")
                self.frames += 1
            else:
                seen.append(value)
            if check(value):
                return value
        raise AssertionError(f"beklenen ileti gelmedi: {seen}")

    def _wait(self, check: Any, again: Any = lambda: None, seconds: float = 30) -> None:
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline)
            again()
            time.sleep(0.3)

    def _click(self, ws: Any, x: float, y: float) -> None:
        for kind in ("move", "down", "up"):
            ws.send_json({"t": "mouse", "k": kind, "x": x / 500, "y": y / 500, "n": 1})

    def test_sign_in_inside_the_panel(self) -> None:
        self.frames = 0
        with TestClient(create_app(self.engine, RuntimeEnv()), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5)) as client:
            with self._window(client) as ws:
                ws.send_json({"t": "size", "w": 500, "h": 500, "s": 1})
                self._until(ws, lambda v: isinstance(v, dict) and v.get("state") == "ready" and v["host"] == "127.0.0.1")
                self.assertTrue(self.engine._runtimes["kick"].login_task_active)
                field = lambda kind: self._until(ws, lambda v: isinstance(v, dict) and v.get("type") == "field" and v["kind"] == kind)  # noqa: E731
                browser = self.engine.web_login.current.browser
                self._wait(lambda: self.frames or not ws.inbox.empty())
                self._click(ws, 50, 20)
                field("text")
                self._click(ws, 50, 220)  # yeni pencere açılır, içindeki uyarı kapatılır, kapanınca eskisine dönülür
                self._wait(lambda: len(browser._pages) == 2)
                self._wait(lambda: len(browser._pages) == 1, lambda: self._click(ws, 50, 30))
                self._click(ws, 50, 20)
                field("text")
                ws.send_json({"t": "text", "v": "silinecek"})
                ws.send_json({"t": "clear"})
                for bad in ({"t": "mouse", "k": "yok", "x": 0, "y": 0}, {"t": "mouse", "k": "down"}, {"t": "key", "k": "F12"}, {"t": "text"}, {}):
                    ws.send_json(bad)
                for char in "ay":
                    ws.send_json({"t": "text", "v": char})
                ws.send_json({"t": "text", "v": "şe@ornek"})
                ws.send_json({"t": "text", "v": "x"})
                ws.send_json({"t": "key", "k": "Backspace"})
                ws.send_json({"t": "key", "k": "Tab"})
                field("password")
                ws.send_json({"t": "text", "v": "Şifre 1"})
                ws.send_json({"t": "key", "k": "Enter"})
                done = self._until(ws, lambda v: isinstance(v, dict) and v.get("state") in ("done", "error"))
            self.assertEqual((done["state"], done["message"]), ("done", "deneme_hesabi"))
            self.assertEqual(_Site.posted, ["user=ay%C5%9Fe%40ornek&pass=%C5%9Eifre+1"])
            self.assertEqual(self.payloads[0]["token"], SECRET)
            self.assertGreater(self.frames, 1)
            self._wait(lambda: not self.profile.exists(), seconds=45)
            self.assertFalse(self.engine._runtimes["kick"].login_task_active)
        for secret in (SECRET, "Şifre", "şe@ornek"):
            self.assertNotIn(secret, self._logs())

    def test_window_survives_a_short_disconnect_and_can_be_closed(self) -> None:
        self.frames = 0
        with TestClient(create_app(self.engine, RuntimeEnv()), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5)) as client:
            with self._window(client) as ws:
                self._until(ws, lambda v: isinstance(v, bytes))
            first = self.engine.web_login.current
            with self._window(client) as ws:
                self._until(ws, lambda v: isinstance(v, bytes))
                self.assertIs(self.engine.web_login.current, first)
                process = first.browser._processes[-1]
                ws.send_json({"t": "close"})
                self._wait(first.finished.is_set, seconds=45)
            self.assertIsNotNone(process.returncode)
            self.assertFalse(self.profile.exists())

    def test_unused_window_closes_itself(self) -> None:
        async def run() -> WebLogin:
            with patch.object(web_login, "_IDLE_SECONDS", 0.5):
                login = await self.engine.web_login.open("kick")
                await asyncio.wait_for(login.finished.wait(), 40)
            return login

        login = asyncio.run(run())
        self.assertEqual(login.state, "error")
        self.assertIn("kullanılmadığı", login.message)
        self.assertFalse(self.profile.exists())


if __name__ == "__main__":
    unittest.main()
