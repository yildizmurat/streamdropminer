"""Uzaktan erişim: tünelin yönetimi, panel şifresi, deneme sınırı ve tünelden gelen isteklerin denetimi."""

from __future__ import annotations

import asyncio
import json
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv
from dropminer.models import AppConfig
from dropminer.remote_access import RemoteAccess, _plain_dns_has
from dropminer.storage import LocalStore
from dropminer.web.auth import AttemptLimiter, PanelAuth
from dropminer.web.server import create_app

PASSWORD = "uzun-bir-sifre"
TOKEN = "eyJ" + "a" * 60
ADDRESS = "https://ornek-dort-kelime-adres.trycloudflare.com"
CF = {"cf-ray": "1-IST", "cf-connecting-ip": "203.0.113.7", "x-forwarded-proto": "https"}

# cloudflared 2026.12.2'nin gerçek çıktısındaki satırlar
FAKE = r'''
import json, os, sys, time
from pathlib import Path
here = Path(__file__).parent
with open(here / "runs.jsonl", "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "token": os.environ.get("TUNNEL_TOKEN", ""), "pid": os.getpid()}) + "\n")
def say(line): print("2026-12-27T22:00:08Z " + line, file=sys.stderr, flush=True)
mode = (here / "mode").read_text()
if mode == "crash":
    print("failed to request quick Tunnel: no such host", file=sys.stderr, flush=True); sys.exit(1)
if mode == "badtoken":
    say('ERR Register tunnel error from server side error="Failed to get tunnel" connIndex=0 event=0 ip=198.41.200.23'); time.sleep(60)
say("INF Requesting new quick Tunnel on trycloudflare.com...")
if "--url" in sys.argv: say("INF |  %s                                     |")
say("INF Registered tunnel connection connIndex=0 connection=x event=0 ip=1.1.1.1 location=ist03 protocol=quic")
if "--url" not in sys.argv:
    rules = {"ingress": [{"hostname": "baska.example.com", "service": "http://localhost:9999"}, {"hostname": "drops.example.com", "service": "http://localhost:" + mode}, {"service": "http_status:404"}]}
    say("INF Updated to new configuration config=" + json.dumps(json.dumps(rules)) + " version=3")
if mode == "drop":
    while not (here / "cut").exists(): time.sleep(0.02)
    say("INF Retrying connection in up to 4s connIndex=0 event=0 ip=1.1.1.1")
    while not (here / "back").exists(): time.sleep(0.02)
    say("INF Registered tunnel connection connIndex=0 connection=y event=0 ip=1.1.1.1")
time.sleep(60)
''' % ADDRESS


def _panel(folder: Path, **env: object) -> tuple[MinerEngine, TestClient]:
    runtime = RuntimeEnv(data_dir=folder, **env)
    engine = MinerEngine(store=LocalStore(folder), runtime_env=runtime)
    return engine, TestClient(create_app(engine, runtime))


class PanelPasswordTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.engine, self.client = _panel(self.folder)

    def _set(self, password: str = PASSWORD, current: str = "", **kwargs: object) -> httpx.Response:
        return self.client.post("/api/panel-auth/password", json={"password": password, "current": current}, **kwargs)

    def _login(self, password: str, ip: str = "203.0.113.7") -> httpx.Response:
        return self.client.post("/api/panel-auth/login", json={"password": password}, headers={**CF, "cf-connecting-ip": ip})

    def test_remote_requests_are_refused_until_a_password_exists(self) -> None:
        self.assertEqual(self.client.get("/api/state").status_code, 200)
        self.assertEqual(self.client.get("/api/state", headers=CF).status_code, 401)
        self.assertEqual(self._set(headers=CF).status_code, 401)  # uzaktan gelen ilk şifreyi belirleyemez
        self.assertEqual(self._login("").status_code, 401)
        status = self.client.get("/api/panel-auth/status", headers=CF).json()
        self.assertEqual((status["enabled"], status["authenticated"], status["password"], status["remote"]), (True, False, False, True))
        with self.client.websocket_connect("/ws/events", headers=CF) as ws, self.assertRaises(WebSocketDisconnect) as closed:
            ws.receive_json()
        self.assertEqual(closed.exception.code, 4401)

    def test_password_is_asked_remotely_but_not_on_this_computer(self) -> None:
        self.assertEqual(self._set("kisa").status_code, 422)
        self.assertEqual(self._set().status_code, 200)
        self.assertNotIn(PASSWORD, (self.folder / ".panel_password").read_text(encoding="utf-8"))
        self.assertEqual(self.client.get("/api/state").status_code, 200)
        self.assertFalse(self.client.get("/api/panel-auth/status").json()["enabled"])
        self.assertEqual(self.client.get("/api/state", headers=CF).status_code, 401)
        login = self._login(PASSWORD)
        self.assertEqual(login.status_code, 200)
        self.assertIn("httponly", login.headers["set-cookie"].lower())
        self.assertEqual(self.client.get("/api/state", headers={**CF, "Cookie": f"sdm_session={login.json()['token']}"}).status_code, 200)
        # Yeniden başlatınca da geçerli
        engine, client = _panel(self.folder)
        self.assertEqual(client.get("/api/state", headers={**CF, "X-API-Key": PASSWORD}).status_code, 200)
        self.assertEqual(client.get("/api/state", headers={**CF, "Authorization": f"Bearer {login.json()['token']}"}).status_code, 200)
        self.assertTrue(engine.remote.snapshot()["ready"])

    def test_change_needs_the_current_password_and_ends_other_sessions(self) -> None:
        self._set()
        token = self._login(PASSWORD).json()["token"]
        self.client.cookies.clear()
        session = {**CF, "Authorization": f"Bearer {token}"}
        self.assertEqual(self._set("baska-bir-sifre", "yanlis", headers=session).status_code, 401)
        with self.client.websocket_connect("/ws/events", headers=session) as ws:
            ws.receive_json()
            self.assertEqual(self._set("baska-bir-sifre", PASSWORD, headers=session).status_code, 200)
            with self.assertRaises(WebSocketDisconnect) as closed:
                for _ in range(20):
                    ws.receive_json()
            self.assertEqual(closed.exception.code, 4401)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/state", headers=session).status_code, 401)

    def test_env_password_wins_and_cannot_be_replaced(self) -> None:
        self._set()
        _, client = _panel(self.folder, web_password="env-sifresi")
        self.assertEqual(client.get("/api/state").status_code, 401)
        key = {"X-API-Key": "env-sifresi"}
        self.assertEqual(client.get("/api/state", headers=key).status_code, 200)
        res = client.post("/api/panel-auth/password", json={"password": "yepyeni-sifre", "current": "env-sifresi"}, headers=key)
        self.assertEqual(res.status_code, 422)
        self.assertEqual(client.get("/api/state", headers={"X-API-Key": PASSWORD}).status_code, 401)

    def test_stored_password_also_guards_a_panel_opened_to_the_network(self) -> None:
        self._set()
        _, client = _panel(self.folder, host="0.0.0.0")
        self.assertEqual(client.get("/api/state").status_code, 401)

    def test_guessing_is_limited(self) -> None:
        self._set()
        answers = [self._login(f"yanlis-{i}").status_code for i in range(AttemptLimiter.PER_CLIENT + 1)]
        self.assertEqual(answers, [401] * AttemptLimiter.PER_CLIENT + [429])
        self.assertEqual(self._login(PASSWORD).status_code, 429)  # doğru şifre de sonucu ele vermez
        self.assertEqual(self.client.get("/api/state", headers={**CF, "X-API-Key": PASSWORD}).status_code, 401)
        self.assertEqual(self._login(PASSWORD, ip="198.51.100.4").status_code, 200)
        self.assertTrue(any("hatalı şifre" in e["message"] for e in self.engine.get_logs()))

    def test_remote_flood_does_not_lock_out_the_home_network(self) -> None:
        self._set()
        _, client = _panel(self.folder, host="0.0.0.0")
        limiter = client.app.state.panel_auth.limiter
        for i in range(AttemptLimiter.TOTAL_REMOTE):
            limiter.fail(f"203.0.113.{i}", str(i), True)
        self.assertEqual(client.post("/api/panel-auth/login", json={"password": PASSWORD}, headers=CF).status_code, 429)
        self.assertEqual(client.post("/api/panel-auth/login", json={"password": PASSWORD}).status_code, 200)

    def test_repeating_one_stale_password_counts_once(self) -> None:
        self._set()
        for _ in range(20):
            self.assertEqual(self.client.get("/api/state", headers={**CF, "X-API-Key": "eski-sifre-1"}).status_code, 401)
        self.assertEqual(self.client.get("/api/state", headers={**CF, "X-API-Key": PASSWORD}).status_code, 200)

    def test_token_in_the_address_is_local_only(self) -> None:
        auth = PanelAuth("p" * 12, "s" * 40)
        with tempfile.TemporaryDirectory() as tmp:
            _, client = _panel(Path(tmp), web_password="p" * 12, session_secret="s" * 40)
            url = f"/api/state?token={auth.issue_token()}"
            self.assertEqual((client.get(url).status_code, client.get(url, headers=CF).status_code), (200, 401))

    def test_api_docs_stay_on_this_computer(self) -> None:
        for path in ("/docs", "/openapi.json"):
            self.assertEqual((self.client.get(path).status_code, self.client.get(path, headers=CF).status_code), (200, 404))
        self.assertIn("noindex", self.client.get("/", headers=CF).headers["x-robots-tag"])


class DnsTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_the_record_and_survives_errors(self) -> None:
        replies = [httpx.ConnectError("yok"), {"Status": 3}, {"Status": 0, "Answer": [{"data": "1.1.1.1"}]}]
        asked: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.params["name"])
            reply = replies[len(asked) - 1]
            if isinstance(reply, Exception):
                raise reply
            return httpx.Response(200, json=reply)

        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        with (
            patch("dropminer.remote_access.httpx.AsyncClient", lambda **_: client),
            patch("dropminer.remote_access._plain_dns_has", return_value=False),
            patch("dropminer.remote_access.asyncio.sleep", AsyncMock()),
        ):
            await RemoteAccess._wait_for_dns("a-b.trycloudflare.com")
        self.assertEqual(asked, ["a-b.trycloudflare.com"] * 3)


    async def test_plain_dns_is_used_when_the_network_blocks_dns_over_https(self) -> None:
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.side_effect = httpx.ConnectError("kapalı")
        with (
            patch("dropminer.remote_access.httpx.AsyncClient", return_value=client),
            patch("dropminer.remote_access._plain_dns_has", side_effect=[False, True]) as plain,
            patch("dropminer.remote_access.asyncio.sleep", AsyncMock()),
        ):
            await RemoteAccess._wait_for_dns("a-b.trycloudflare.com")
        self.assertEqual([call.args for call in plain.call_args_list], [("a-b.trycloudflare.com",)] * 2)

    def test_plain_dns_question(self) -> None:
        replies = {"var.trycloudflare.com": (0x8180, 1), "yok.trycloudflare.com": (0x8183, 0)}
        with socket.create_server(("127.0.0.1", 0)) as server:  # TCP: UDP yanıtlarını bazı ağlar değiştirir
            server.settimeout(5)

            def serve() -> None:
                for _ in replies:
                    connection, _ = server.accept()
                    stream = connection.makefile("rwb")
                    question = stream.read(struct.unpack(">H", stream.read(2))[0])
                    labels, at = [], 12
                    while size := question[at]:
                        labels.append(question[at + 1:at + 1 + size].decode())
                        at += size + 1
                    self.assertEqual(question[at + 1:], struct.pack(">2H", 1, 1))
                    flags, answers = replies[".".join(labels)]
                    reply = question[:2] + struct.pack(">5H", flags, 1, answers, 0, 0) + question[12:]
                    stream.write(struct.pack(">H", len(reply)) + reply)
                    stream.close()
                    connection.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            with patch("dropminer.remote_access._DNS_SERVER", server.getsockname()):
                self.assertTrue(_plain_dns_has("var.trycloudflare.com"))
                self.assertFalse(_plain_dns_has("yok.trycloudflare.com"))
            thread.join(5)


class TunnelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.fake = self.folder / "cloudflared.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.mode("ok")
        self.dns = AsyncMock()
        self.engine, self.client = _panel(self.folder)
        with socket.socket() as probe:  # testler çalışan programın portuna takılmasın
            probe.bind(("127.0.0.1", 0))
            self.engine.config.tunnel_port = probe.getsockname()[1]
        self.engine._started = True
        self.remote = self.engine.remote
        self.auth = self.client.app.state.panel_auth
        real = RemoteAccess._command

        def command(remote: RemoteAccess, binary: str, token: str) -> tuple[list[str], dict[str, str]]:
            args, env = real(remote, binary, token)
            return [sys.executable, str(self.fake), *args[1:]], env

        for target in (
            patch.object(RemoteAccess, "_command", command),
            patch("dropminer.remote_access.find_cloudflared", lambda: "cloudflared"),
            patch.object(RemoteAccess, "_wait_for_dns", self.dns),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.addAsyncCleanup(self.remote.close)

    def mode(self, value: str) -> None:
        (self.folder / "mode").write_text(value)

    def runs(self) -> list[dict]:
        path = self.folder / "runs.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    async def until(self, state: str, text: str = "") -> None:
        for _ in range(400):
            if self.remote.state == state and text in self.remote.error:
                return
            await asyncio.sleep(0.025)
        self.fail(f"beklenen {state!r}, olan {self.remote.state!r}: {self.remote.error}")

    async def test_never_opens_without_a_password(self) -> None:
        self.engine.update_config({"remote_access": True})
        await self.until("error", "şifre")
        self.assertEqual(self.runs(), [])
        self.auth.set_password(PASSWORD)
        self.remote.sync()  # şifre belirlenince kendiliğinden açılır
        await self.until("connected")

    async def test_quick_tunnel_gate_asks_for_the_password(self) -> None:
        self.auth.set_password(PASSWORD)
        self.engine.telegram.announce_panel = announced = Mock()
        self.engine.update_config({"remote_access": True})
        await self.until("connected")
        self.assertEqual(self.engine.get_state_snapshot()["remote"]["url"], ADDRESS)
        announced.assert_called_once_with()
        self.dns.assert_awaited_once_with(ADDRESS.removeprefix("https://"))
        argv = self.runs()[0]["argv"]
        gate = argv[argv.index("--url") + 1]
        self.assertEqual(gate, f"http://127.0.0.1:{self.remote.port}")
        async with httpx.AsyncClient(base_url=gate, trust_env=False) as web:
            self.assertEqual((await web.get("/")).status_code, 200)
            self.assertEqual((await web.get("/api/state")).status_code, 401)  # Cloudflare başlığı olmasa da uzaktır
            login = await web.post("/api/panel-auth/login", json={"password": PASSWORD}, headers=CF)
            self.assertIn("secure", login.headers["set-cookie"].lower())
            state = await web.get("/api/state", headers={"Authorization": f"Bearer {login.json()['token']}"})
            self.assertEqual(state.status_code, 200)
        self.engine.update_config({"remote_access": False})
        self.assertEqual(self.remote.snapshot()["url"], "")
        await asyncio.gather(self.remote._task, return_exceptions=True)
        with self.assertRaises(httpx.TransportError):
            async with httpx.AsyncClient(trust_env=False) as web:
                await web.get(gate)

    async def test_address_is_shown_only_after_it_resolves(self) -> None:
        self.auth.set_password(PASSWORD)
        ready = asyncio.Event()

        async def wait(_host: str) -> None:
            await ready.wait()

        self.dns.side_effect = wait
        self.engine.update_config({"remote_access": True})
        for _ in range(200):
            if self.dns.call_count:
                break
            await asyncio.sleep(0.02)
        snap = self.remote.snapshot()
        self.assertEqual((snap["state"], snap["url"]), ("starting", ""))
        ready.set()
        await self.until("connected")

    async def test_named_tunnel_finds_its_address_and_hides_the_token(self) -> None:
        self.auth.set_password(PASSWORD)
        with patch.object(RemoteAccess, "_gate") as gate:
            gate.return_value.__aenter__ = AsyncMock(return_value=8766)
            gate.return_value.__aexit__ = AsyncMock(return_value=False)
            self.mode("8766")
            self.engine.update_config({"remote_access": True, "tunnel_token": f"cloudflared.exe service install {TOKEN}"})
            await self.until("connected")
            self.assertEqual(self.remote.url, "https://drops.example.com")
            self.assertEqual(self.runs()[0]["token"], TOKEN)
            self.assertNotIn(TOKEN, " ".join(self.runs()[0]["argv"]))
            dump = json.dumps(self.engine.get_debug_dump(), ensure_ascii=False)
            self.assertNotIn(TOKEN, dump)
            self.assertNotIn("drops.example.com", dump)
            self.mode("8765")
            self.remote.sync(restart=True)
            await self.until("error", "http://localhost:8766")

    async def test_bad_token_is_explained(self) -> None:
        self.auth.set_password(PASSWORD)
        self.mode("badtoken")
        self.engine.update_config({"remote_access": True, "tunnel_token": TOKEN})
        await self.until("error", "belirteci geçersiz")

    async def test_crash_is_retried_and_dropped_link_is_shown(self) -> None:
        self.auth.set_password(PASSWORD)
        self.mode("crash")
        waits: list[float] = []
        sleep = asyncio.sleep

        async def fast(seconds: float) -> None:
            if seconds >= 5:
                waits.append(seconds)
                self.mode("crash" if len(waits) < 2 else "drop")
                seconds = 0
            await sleep(seconds)

        with patch("dropminer.remote_access.asyncio.sleep", fast):
            self.engine.update_config({"remote_access": True})
            await self.until("connected")
            self.assertEqual(waits, [10.0, 20.0])
            self.assertTrue(any("no such host" in e["message"] for e in self.engine.get_logs()))
            (self.folder / "cut").touch()
            await self.until("starting")
            (self.folder / "back").touch()
            await self.until("connected")

    async def test_busy_port(self) -> None:
        self.auth.set_password(PASSWORD)
        port = self.engine.config.tunnel_port
        with socket.socket() as other:
            other.bind(("127.0.0.1", port))
            other.listen()
            self.engine.update_config({"remote_access": True})
            await self.until("connected")  # hızlı tünelin adresi porta bağlı değildir, boş bir port seçilir
            self.assertNotEqual(self.remote.port, port)
            self.engine.update_config({"tunnel_token": TOKEN})
            await self.until("error", str(port))

    @unittest.skipUnless(sys.platform == "win32", "iş nesnesi yalnızca Windows'ta var")
    def test_tunnel_dies_with_the_program(self) -> None:
        parent = (
            "import subprocess, sys, time\n"
            "from dropminer.remote_access import _KillWithParent\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; print(1, flush=True); time.sleep(60)'], stdout=subprocess.PIPE)\n"
            "child.stdout.readline(); jobs = _KillWithParent(); jobs.add(child.pid)\n"
            "print(child.pid, flush=True); time.sleep(60)\n"
        )
        with subprocess.Popen([sys.executable, "-c", parent], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).parent.parent) as process:
            pid = int(process.stdout.readline())
            alive = lambda: str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout  # noqa: E731
            self.assertTrue(alive())
            process.kill()  # kapanış kodu çalışmaz
        for _ in range(20):
            if not alive():
                return
            time.sleep(0.1)
        self.fail("alt süreç açık kaldı")

    async def test_missing_program_is_reported(self) -> None:
        self.auth.set_password(PASSWORD)
        with patch("dropminer.remote_access.find_cloudflared", lambda: None):
            self.engine.update_config({"remote_access": True})
            await self.until("error", "bulunamadı")
            self.assertFalse(self.remote.snapshot()["installed"])

    def test_token_must_look_like_one(self) -> None:
        self.assertEqual(AppConfig(tunnel_token=f"  {TOKEN} ").tunnel_token, TOKEN)
        with self.assertRaises(ValidationError):
            AppConfig(tunnel_token="gizli-ama-yanlis")
        res = self.client.put("/api/config", json={"tunnel_token": "gizli-ama-yanlis"})
        self.assertEqual(res.status_code, 422)
        self.assertNotIn("gizli-ama-yanlis", res.text)


if __name__ == "__main__":
    unittest.main()
