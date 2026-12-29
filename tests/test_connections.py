"""Hesap başına proxy ve VPN: yönlendirme, WireGuard ayarı, wireproxy süreci ve kullanıcı adı isteyen proxy aktarıcısı."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import stat
import sys
import tempfile
import unittest
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from dropminer import account_features, vpn
from dropminer.engine import MinerEngine
from dropminer.env_config import RuntimeEnv
from dropminer.providers.base import ProviderError, proxy_problem
from dropminer.proxy_relay import ProxyRelay
from dropminer.storage import LocalStore
from dropminer.vpn import clean_wireguard
from dropminer.web.server import create_app
from dropminer.web_login import LoginBrowser, find_browser

PRIVATE, PUBLIC = base64.b64encode(b"g" * 32).decode(), base64.b64encode(b"p" * 32).decode()
WIREGUARD = f"""# örnek
[Interface]
PrivateKey = {PRIVATE}
Address = 10.2.0.2/32, fd00::2/128
DNS = 10.2.0.1, ornek.yerel
PostUp = rm -rf /
Table = off

[Peer]
PublicKey={PUBLIC}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = vpn.example.com:51820
PersistentKeepalive = 25
"""
# Gerçek wireproxy'nin yerine geçer: ayarı dosyadan okur, verilen adreste şifresiz bir SOCKS5 kapısı açar
FAKE_WIREPROXY = """
import asyncio, sys
text = open(sys.argv[sys.argv.index("--config") + 1], encoding="utf-8").read()
if "[Socks5]" not in text or "bozuk.example.com" in text:
    sys.exit(3)
host, port = text.split("BindAddress = ")[1].split()[0].rsplit(":", 1)
async def serve(reader, writer):
    try:
        await reader.readexactly((await reader.readexactly(2))[1])
        writer.write(b"\\x05\\x00")
        kind = (await reader.readexactly(4))[3]
        await reader.readexactly((await reader.readexactly(1))[0] if kind == 3 else 4)
        await reader.readexactly(2)
        writer.write(b"\\x05\\x00\\x00\\x01" + bytes(6))
        await reader.readuntil(b"\\r\\n\\r\\n")
        body = b"ip=203.0.113.9\\nloc=NL\\n"
        writer.write(b"HTTP/1.1 200 OK\\r\\nconnection: close\\r\\ncontent-length: %d\\r\\n\\r\\n" % len(body) + body)
        await writer.drain()
    except asyncio.IncompleteReadError:
        pass
    writer.close()
async def main():
    async with await asyncio.start_server(serve, host, int(port)) as server:
        await server.serve_forever()
asyncio.run(main())
"""

Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


class ConnectionCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.engine = MinerEngine(store=LocalStore(self.dir))
        self.addAsyncCleanup(self._close)

    async def _close(self) -> None:
        await self.engine.vpn.close()
        for rt in self.engine._runtimes.values():
            await rt.provider.close()

    async def _serve(self, handler: Handler) -> int:
        async def run(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            with contextlib.suppress(OSError, asyncio.IncompleteReadError):
                await handler(reader, writer)
                await writer.drain()
            writer.close()

        server = await asyncio.start_server(run, "127.0.0.1", 0)
        self.addCleanup(server.close)
        return int(server.sockets[0].getsockname()[1])

    async def _http_proxy(self, ip: str, seen: list[str]) -> int:
        """Kendisine gelen her isteği yanıtlayan proxy; yanıt, isteğin bu proxy'den geçtiğini gösterir."""

        async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            seen.append((await reader.readuntil(b"\r\n\r\n")).decode())
            body = f"fl=1\nip={ip}\nloc=DE\n".encode()
            writer.write(b"HTTP/1.1 200 OK\r\nconnection: close\r\ncontent-length: %d\r\n\r\n" % len(body) + body)

        return await self._serve(answer)

    def _logs(self) -> str:
        return "\n".join(entry["message"] for entry in self.engine.get_logs(200))


class AccountRouteTests(ConnectionCase):
    async def test_each_account_has_its_own_way_out(self) -> None:
        self.engine.add_account("twitch")
        self.engine.config.proxy_url = "http://genel.test:1"
        first, second = [], []
        ports = await self._http_proxy("198.51.100.1", first), await self._http_proxy("198.51.100.2", second)
        await self.engine.set_account_connection("twitch", "proxy", f"http://ali:gizli-parola@127.0.0.1:{ports[0]}")
        await self.engine.set_account_connection("twitch:2", "proxy", f"http://127.0.0.1:{ports[1]}")
        await self.engine.set_account_connection("steam", "direct")
        with patch.object(account_features, "IP_CHECK_URL", "http://ip.test/trace"):
            found = [await self.engine.check_account_ip(key) for key in ("twitch", "twitch:2")]
        self.assertEqual(found, [{"ip": "198.51.100.1", "country": "DE"}, {"ip": "198.51.100.2", "country": "DE"}])
        self.assertIn("proxy-authorization: basic", first[0].lower())
        self.assertNotIn("proxy-authorization", second[0].lower())
        routes = {key: self.engine.account_config(key).proxy_url for key in ("kick", "steam")}
        self.assertEqual(routes, {"kick": "http://genel.test:1", "steam": ""})
        self.assertNotIn("gizli-parola", self._logs() + json.dumps(self.engine.get_debug_dump(), default=str))
        again = MinerEngine(store=LocalStore(self.dir))
        self.assertTrue(again.account_config("twitch").proxy_url.endswith(str(ports[0])))

    async def test_broken_proxy_does_not_fall_back_to_the_real_address(self) -> None:
        direct: list[str] = []
        port = await self._http_proxy("192.0.2.1", direct)  # asıl IP ile gidilseydi istek buraya düşerdi
        await self.engine.set_account_connection("kick", "proxy", "http://127.0.0.1:9")
        with patch.object(account_features, "IP_CHECK_URL", f"http://127.0.0.1:{port}/trace"):
            with self.assertRaisesRegex(ProviderError, "internete çıkılamadı"):
                await self.engine.check_account_ip("kick")
        self.assertEqual(direct, [])

    async def test_refused_proxy_password_is_named(self) -> None:
        for answer in (b"407 Proxy Authentication Required", b"401 Unauthorized"):  # tinyproxy 401 yanıtlıyor

            async def refuse(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, line: bytes = answer) -> None:
                await reader.readuntil(b"\r\n\r\n")
                writer.write(b"HTTP/1.1 " + line + b"\r\nconnection: close\r\ncontent-length: 0\r\n\r\n")

            await self.engine.set_account_connection("kick", "proxy", f"http://ali:yanlis@127.0.0.1:{await self._serve(refuse)}")
            with patch.object(account_features, "IP_CHECK_URL", "https://ip.test/trace"):
                with self.assertRaisesRegex(ProviderError, "kullanıcı adını ya da parolayı kabul etmedi") as caught:
                    await self.engine.check_account_ip("kick")
            self.assertNotIn("yanlis", str(caught.exception))

    async def test_open_connections_move_only_when_the_route_changes(self) -> None:
        moved: list[str] = []

        async def move(rt: Any) -> None:
            moved.append(rt.provider.name)

        self.engine._move_connections = move  # type: ignore[method-assign]
        await self.engine.set_account_connection("twitch", "proxy", "http://a.test:1")
        await self.engine.set_account_connection("twitch", "proxy", "http://a.test:1")
        self.assertEqual(moved, ["twitch"])
        self.engine._started, self.engine._loop = True, asyncio.get_running_loop()
        self.engine.update_config({"proxy_url": "http://b.test:1"})
        await asyncio.sleep(0)
        self.assertNotIn("twitch", moved[1:])  # kendi proxy'si olan hesap genel ayardan etkilenmez
        self.assertIn("kick", moved)

    async def test_bad_choices_are_refused(self) -> None:
        for kind, address, text in (("proxy", "", "proxy adresini yazın"), ("proxy", "127.0.0.1:80", "ile başlamalı"), ("olmayan", "", "")):
            with self.assertRaisesRegex((ProviderError, ValueError), text):
                await self.engine.set_account_connection("twitch", kind, address)
        self.assertEqual(self.engine.account_settings("twitch").connection, "")
        self.engine.update_account_settings("twitch", {"connection": "direct", "mode": "points"})
        self.assertEqual((self.engine.account_settings("twitch").connection, self.engine.account_settings("twitch").mode), ("", "points"))

    async def test_endpoints(self) -> None:
        client = TestClient(create_app(self.engine, RuntimeEnv()), base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5))
        url = "/api/accounts/kick/connection"
        refused = client.put(url, json={"connection": "proxy", "proxy_url": "socks://x"})
        self.assertEqual((refused.status_code, "ile başlamalı" in str(refused.json()["detail"])), (422, True))
        reply = client.put(url, json={"connection": "proxy", "proxy_url": "http://127.0.0.1:9"}).json()
        self.assertEqual(reply["settings"]["connection"], "proxy")
        self.assertIn("internete çıkılamadı", client.post("/api/accounts/kick/ip").json()["detail"])
        self.assertEqual(client.put("/api/accounts/yok/connection", json={"connection": ""}).status_code, 404)
        with patch.object(vpn, "find_wireproxy", return_value=None):
            self.assertIn("wireproxy", client.put(url, json={"connection": "vpn", "wireguard": WIREGUARD}).json()["detail"])
        self.assertEqual(client.get("/api/state").json()["vpn"]["saved"], [])


class WireguardTests(unittest.TestCase):
    def test_only_known_and_checked_lines_are_kept(self) -> None:
        clean = clean_wireguard(WIREGUARD.replace("\n", "\r\n"))
        self.assertEqual(clean.splitlines()[:4], ["[Interface]", f"PrivateKey = {PRIVATE}", "Address = 10.2.0.2/32, fd00::2/128", "DNS = 10.2.0.1"])
        self.assertIn(f"[Peer]\nPublicKey = {PUBLIC}\n", clean)
        self.assertNotRegex(clean, "PostUp|rm -rf|Table|örnek|ornek")
        self.assertEqual(clean_wireguard(clean), clean)

    def test_bad_files_are_explained(self) -> None:
        cases = {
            "client\ndev tun\nremote vpn.example.com 1194": "benzemiyor",
            WIREGUARD.replace(PRIVATE, "kisa"): "PrivateKey",
            WIREGUARD.replace("vpn.example.com:51820", "vpn.example.com 51820"): "Endpoint",
            WIREGUARD.replace("10.2.0.2/32", "10.2.0.999"): "Address",
            WIREGUARD + "[Socks5]\nBindAddress = 0.0.0.0:1080\n": "bilinmeyen bölüm",
            WIREGUARD + "Komut = x\n": "desteklenmiyor",
            WIREGUARD.split("[Peer]")[0]: "eksik",
            WIREGUARD + "[Interface]\n": "eksik",
        }
        for text, message in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ProviderError, message) as caught:
                clean_wireguard(text)
            self.assertNotIn(PRIVATE, str(caught.exception))


class VpnTests(ConnectionCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        script = self.dir / "sahte.py"
        script.write_text(FAKE_WIREPROXY, encoding="utf-8")
        start = asyncio.create_subprocess_exec
        self.processes: list[asyncio.subprocess.Process] = []

        async def fake(_binary: str, *args: str, **options: Any) -> asyncio.subprocess.Process:
            process = await start(sys.executable, str(script), *args, **options)
            self.processes.append(process)
            return process

        for item in (
            patch.object(vpn.asyncio, "create_subprocess_exec", fake),
            patch.object(vpn, "find_wireproxy", return_value="wireproxy"),
        ):
            item.start()
            self.addCleanup(item.stop)

    async def test_tunnel_lives_as_long_as_it_is_chosen(self) -> None:
        with patch.object(account_features, "proxy_problem", return_value=None):
            with self.assertRaisesRegex(ProviderError, "WireGuard ayarını"):
                await self.engine.set_account_connection("kick", "vpn")
            await self.engine.set_account_connection("kick", "vpn", wireguard=WIREGUARD)
        await self.engine.vpn.wait_ready("kick")
        shown = self.engine.get_state_snapshot()["vpn"]
        self.assertEqual((shown["saved"], shown["accounts"]["kick"]["state"]), (["kick"], "ready"))
        self.assertRegex(self.engine.account_config("kick").proxy_url, r"^socks5h://127\.0\.0\.1:\d{4,5}$")
        self.assertEqual(self.engine.account_config("twitch").proxy_url, "")
        saved = self.dir / "vpn" / "kick.conf"
        if sys.platform != "win32":
            self.assertEqual((stat.S_IMODE(saved.stat().st_mode), stat.S_IMODE(saved.parent.stat().st_mode)), (0o600, 0o700))
        self.assertNotIn(PRIVATE, json.dumps(self.engine.get_state_snapshot(), default=str) + self._logs())
        await self.engine.set_account_connection("kick", "direct")
        self.assertIsNotNone(self.processes[0].returncode)
        self.assertEqual([p.name for p in saved.parent.iterdir()], ["kick.conf"])  # çalışırken kullanılan dosya silindi
        self.assertEqual(self.engine.account_config("kick").proxy_url, "")

    async def test_removed_account_leaves_nothing_behind(self) -> None:
        self.engine.add_account("twitch")
        with patch.object(account_features, "proxy_problem", return_value=None):
            await self.engine.set_account_connection("twitch:2", "vpn", wireguard=WIREGUARD)
        await self.engine.vpn.wait_ready("twitch:2")
        await self.engine.remove_account("twitch:2")
        self.assertEqual((list((self.dir / "vpn").iterdir()), self.engine.vpn.snapshot()), ([], {}))
        self.assertIsNotNone(self.processes[0].returncode)

    async def test_failed_tunnel_blocks_the_account(self) -> None:
        with patch.object(account_features, "proxy_problem", return_value=None):
            await self.engine.set_account_connection("kick", "vpn", wireguard=WIREGUARD.replace("vpn.example", "bozuk.example"))
        await self.engine.vpn.wait_ready("kick")
        self.assertEqual(self.engine.vpn.snapshot()["kick"]["state"], "error")
        self.assertIn("kod 3", self._logs())
        self.assertTrue(self.engine.account_config("kick").proxy_url.startswith("socks5h://127.0.0.1:"))
        await self.engine.vpn.close()
        self.assertEqual(self.engine.account_config("kick").proxy_url, "socks5h://127.0.0.1:9")

    @unittest.skipIf(proxy_problem("socks5://"), "SOCKS paketleri kurulu değil")
    async def test_requests_go_through_the_tunnel_or_nowhere(self) -> None:
        await self.engine.set_account_connection("kick", "vpn", wireguard=WIREGUARD)
        with patch.object(account_features, "IP_CHECK_URL", "http://ip.test/trace"):
            self.assertEqual(await self.engine.check_account_ip("kick"), {"ip": "203.0.113.9", "country": "NL"})
            self.processes[0].kill()
            await self.processes[0].wait()
            with self.assertRaisesRegex(ProviderError, "internete çıkılamadı"):
                await self.engine.check_account_ip("kick")


class RelayTests(ConnectionCase):
    USER, PASSWORD = "ali@ornek", "p:a/r@ola"
    ADDRESS = "ali%40ornek:p%3Aa%2Fr%40ola"

    async def _upstream(self, kind: str, port: int, asked: list[str]) -> int:
        """Kullanıcı adı isteyen proxy: `asked` listesine istenen hedefi yazar ve bağlantıyı `port`a kurar."""

        async def join(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            far_reader, far_writer = await asyncio.open_connection("127.0.0.1", port)

            async def copy(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
                with contextlib.suppress(OSError):
                    while data := await src.read(65536):
                        dst.write(data)
                        await dst.drain()
                    dst.write_eof()

            await asyncio.gather(copy(reader, far_writer), copy(far_reader, writer))
            far_writer.close()

        async def http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            if base64.b64encode(f"{self.USER}:{self.PASSWORD}".encode()).decode() not in head:
                writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
                return
            asked.append(head.split()[1])
            writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
            await join(reader, writer)

        async def socks(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readexactly((await reader.readexactly(2))[1])
            writer.write(b"\x05\x02")
            name = await reader.readexactly((await reader.readexactly(2))[1])
            secret = await reader.readexactly((await reader.readexactly(1))[0])
            if (name.decode(), secret.decode()) != (self.USER, self.PASSWORD):
                writer.write(b"\x01\x01")
                return
            writer.write(b"\x01\x00")
            size = (await reader.readexactly(5))[4]
            asked.append(f"{(await reader.readexactly(size)).decode()}:{int.from_bytes(await reader.readexactly(2), 'big')}")
            writer.write(b"\x05\x00\x00\x01" + bytes(6))
            await join(reader, writer)

        return await self._serve({"http": http, "socks5": socks}[kind])

    @staticmethod
    async def _ask(relay: str, host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, int]:
        """Tarayıcı gibi davranır: şifresiz SOCKS5 ile hedefi ister, yanıt kodunu döndürür."""
        reader, writer = await asyncio.open_connection("127.0.0.1", int(relay.rsplit(":", 1)[1]))
        writer.write(b"\x05\x01\x00")
        await reader.readexactly(2)
        writer.write(b"\x05\x01\x00\x03" + bytes([len(host)]) + host.encode() + port.to_bytes(2, "big"))
        return reader, writer, (await reader.readexactly(10))[1]

    async def test_password_is_added_on_the_way(self) -> None:
        async def shout(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write((await reader.read()).upper())

        site = await self._serve(shout)
        for kind in ("http", "socks5"):
            with self.subTest(kind=kind):
                asked: list[str] = []
                port = await self._upstream(kind, site, asked)
                relay = ProxyRelay(f"{kind}://{self.ADDRESS}@127.0.0.1:{port}")
                reader, writer, code = await self._ask(await relay.start(), "giris.test", 443)
                self.assertEqual((code, asked), (0, ["giris.test:443"]))
                writer.write(b"merhaba" * 50_000)
                writer.write_eof()
                self.assertEqual(await asyncio.wait_for(reader.read(), 10), b"MERHABA" * 50_000)
                writer.close()
                await relay.close()

    async def test_refused_password_closes_the_connection(self) -> None:
        for kind in ("http", "socks5"):
            with self.subTest(kind=kind):
                relay = ProxyRelay(f"{kind}://yanlis:parola@127.0.0.1:{await self._upstream(kind, 9, [])}")
                reader, writer, code = await self._ask(await relay.start(), "giris.test", 443)
                self.assertEqual((code, await reader.read()), (1, b""))
                writer.close()
                await relay.close()

    @unittest.skipUnless(find_browser(), "bu bilgisayarda Chromium tabanlı tarayıcı yok")
    async def test_login_window_uses_a_proxy_with_a_password(self) -> None:
        async def page(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.readuntil(b"\r\n\r\n")
            body = b"<title>vekilden geldi</title>"
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/html\r\nconnection: close\r\ncontent-length: %d\r\n\r\n" % len(body) + body)

        asked: list[str] = []
        port = await self._upstream("http", await self._serve(page), asked)
        binary = find_browser()
        assert binary is not None
        browser = LoginBrowser(binary, self.dir / "login_profile", f"http://{self.ADDRESS}@127.0.0.1:{port}")
        try:
            await browser.start("http://giris.test/")
            title = ""
            for _ in range(100):
                with contextlib.suppress(ProviderError):
                    reply = await browser._page("Runtime.evaluate", {"expression": "document.title"})
                    title = reply["result"].get("value", "")
                if title == "vekilden geldi":
                    break
                await asyncio.sleep(0.1)
        finally:
            await browser.close()
        self.assertEqual(title, "vekilden geldi")
        self.assertIn("giris.test:80", asked)


if __name__ == "__main__":
    unittest.main()
