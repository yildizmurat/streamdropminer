"""Kullanıcı adı isteyen proxy'leri tarayıcıya açan küçük yerel aktarıcı.

Chromium, proxy adresinde kullanıcı adı ve parola kabul etmez. Aktarıcı bu cihazda şifresiz bir SOCKS5 kapısı
açar ve gelen her bağlantıyı asıl proxy üzerinden kurar. Yalnızca giriş penceresi açıkken çalışır.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import struct
from urllib.parse import unquote, urlsplit

_TIMEOUT = 20.0
_CHUNK = 64 * 1024

Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]


class RelayError(OSError):
    """Asıl proxy bağlantıyı kurmadı."""


def _socks_address(host: str) -> bytes:
    with contextlib.suppress(ValueError):
        address = ipaddress.ip_address(host)
        return (b"\x01" if address.version == 4 else b"\x04") + address.packed
    name = host.encode("idna")
    return b"\x03" + bytes([len(name)]) + name


async def _read_socks_address(reader: asyncio.StreamReader) -> str:
    kind = (await reader.readexactly(1))[0]
    if kind == 3:
        return (await reader.readexactly((await reader.readexactly(1))[0])).decode("ascii")
    if kind in (1, 4):
        return str(ipaddress.ip_address(await reader.readexactly(4 if kind == 1 else 16)))
    raise RelayError("bilinmeyen adres türü")


async def _socks_connect(streams: Streams, user: str, password: str, host: str, port: int) -> None:
    reader, writer = streams
    writer.write(b"\x05\x02\x00\x02" if user else b"\x05\x01\x00")
    method = (await reader.readexactly(2))[1]
    if method == 2 and user:
        name, secret = user.encode(), password.encode()
        writer.write(b"\x01" + bytes([len(name)]) + name + bytes([len(secret)]) + secret)
        if (await reader.readexactly(2))[1] != 0:
            raise RelayError("proxy kullanıcı adını ya da parolayı kabul etmedi")
    elif method != 0:
        raise RelayError("proxy oturum açma yöntemini kabul etmedi")
    writer.write(b"\x05\x01\x00" + _socks_address(host) + struct.pack(">H", port))
    if (await reader.readexactly(3))[1] != 0:
        raise RelayError("proxy hedefe bağlanamadı")
    await _read_socks_address(reader)
    await reader.readexactly(2)


async def _http_connect(streams: Streams, user: str, password: str, host: str, port: int) -> None:
    reader, writer = streams
    target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
    if user:
        lines.append("Proxy-Authorization: Basic " + base64.b64encode(f"{user}:{password}".encode()).decode())
    writer.write("\r\n".join([*lines, "", ""]).encode())
    status = (await reader.readuntil(b"\r\n\r\n")).split(b" ", 2)
    if len(status) < 2 or status[1] != b"200":
        raise RelayError("proxy bağlantıyı reddetti")


class ProxyRelay:
    def __init__(self, proxy_url: str) -> None:
        self._proxy = urlsplit(proxy_url)
        self._server: asyncio.Server | None = None
        self._open: set[asyncio.Task[None]] = set()

    async def start(self) -> str:
        """Kapıyı açar ve tarayıcıya verilecek adresi döndürür."""
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        return f"socks5://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for task in self._open:
            task.cancel()
        await asyncio.gather(*self._open, return_exceptions=True)

    async def _dial(self, host: str, port: int) -> Streams:
        proxy = self._proxy
        socks = proxy.scheme.lower().startswith("socks")
        secure = proxy.scheme.lower() == "https"
        streams = await asyncio.open_connection(proxy.hostname, proxy.port or (1080 if socks else 443 if secure else 80), ssl=secure or None)
        try:
            greet = _socks_connect if socks else _http_connect
            await greet(streams, unquote(proxy.username or ""), unquote(proxy.password or ""), host, port)
        except BaseException:
            streams[1].close()
            raise
        return streams

    async def _greet(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> Streams | None:
        await reader.readexactly((await reader.readexactly(2))[1])
        writer.write(b"\x05\x00")
        command = (await reader.readexactly(3))[1]
        host = await _read_socks_address(reader)
        port = struct.unpack(">H", await reader.readexactly(2))[0]
        try:
            if command != 1:
                raise RelayError("yalnızca TCP desteklenir")
            upstream = await self._dial(host, port)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            writer.write(b"\x05\x01\x00\x01" + bytes(6))
            return None
        writer.write(b"\x05\x00\x00\x01" + bytes(6))
        return upstream

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._open.add(task)
        upstream: Streams | None = None
        try:
            if upstream := await asyncio.wait_for(self._greet(reader, writer), _TIMEOUT):
                await asyncio.gather(self._pipe(reader, upstream[1]), self._pipe(upstream[0], writer))
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.CancelledError):
            pass
        finally:
            self._open.discard(task)
            writer.close()
            if upstream:
                upstream[1].close()

    @staticmethod
    async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while data := await reader.read(_CHUNK):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
