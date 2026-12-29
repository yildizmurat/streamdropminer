"""Hesap başına VPN: her WireGuard ayarı için ayrı bir `wireproxy` süreci.

`wireproxy` sistemin ağ ayarlarına dokunmaz ve yönetici yetkisi istemez; VPN'i bu cihazda yerel bir SOCKS5
adresi olarak sunar. Böylece yalnızca seçilen hesabın trafiği VPN'den geçer, cihazdaki diğer programlar etkilenmez.
VPN kapalıysa yerel adres yanıt vermez: hesap hiçbir zaman kendiliğinden asıl IP adresine dönmez.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import ipaddress
import os
import re
import shutil
import socket
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .desktop import subprocess_kwargs
from .providers.base import ProviderError
from .remote_access import _KillWithParent

if TYPE_CHECKING:
    from .engine import MinerEngine

_HOST = "127.0.0.1"
_READY_SECONDS = 10.0
_STABLE_SECONDS = 60.0
_MAX_BACKOFF = 300.0
_IGNORED = {"listenport", "table", "preup", "postup", "predown", "postdown", "saveconfig", "fwmark"}  # wireproxy'de karşılığı yok
_ENDPOINT = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+):\d{1,5}")


def find_wireproxy() -> str | None:
    if custom := os.getenv("SDM_WIREPROXY", "").strip():
        return custom if Path(custom).is_file() else None
    name = "wireproxy.exe" if sys.platform == "win32" else "wireproxy"
    folders = [Path(sys.executable).parent, Path("/usr/local/bin"), Path("/opt/homebrew/bin")]
    return shutil.which("wireproxy") or next((str(folder / name) for folder in folders if (folder / name).is_file()), None)


def _key(value: str) -> str:
    try:
        good = len(base64.b64decode(value, validate=True)) == 32
    except (binascii.Error, ValueError):
        good = False
    if not good:
        raise ValueError("anahtar geçersiz")
    return value


def _networks(value: str) -> str:
    return ", ".join(str(ipaddress.ip_interface(part.strip())) for part in value.split(",") if part.strip())


def _addresses(value: str) -> str:
    """DNS satırında adreslerin yanında arama alanı da bulunabilir; yalnızca adresler alınır."""
    found = []
    for part in value.split(","):
        with contextlib.suppress(ValueError):
            found.append(str(ipaddress.ip_address(part.strip())))
    return ", ".join(found)


def _endpoint(value: str) -> str:
    if not _ENDPOINT.fullmatch(value):
        raise ValueError("sunucu adresi geçersiz")
    return value


def _whole(value: str) -> str:
    return "0" if value.lower() == "off" else str(int(value))


_FIELDS = {
    "interface": {"privatekey": ("PrivateKey", _key), "address": ("Address", _networks), "dns": ("DNS", _addresses), "mtu": ("MTU", _whole)},
    "peer": {
        "publickey": ("PublicKey", _key), "presharedkey": ("PresharedKey", _key), "endpoint": ("Endpoint", _endpoint),
        "allowedips": ("AllowedIPs", _networks), "persistentkeepalive": ("PersistentKeepalive", _whole),
    },
}
_NEEDED = {"interface": {"PrivateKey", "Address"}, "peer": {"PublicKey", "Endpoint"}}


def clean_wireguard(text: str) -> str:
    """WireGuard ayarını doğrular ve yalnızca bilinen satırlarını, denetlenmiş değerleriyle geri verir."""
    sections: list[tuple[str, dict[str, str]]] = []
    for raw in text.splitlines():
        line = raw.partition("#")[0].partition(";")[0].strip()
        if not line:
            continue
        if line.startswith("["):
            name = line.strip("[] ").lower()
            if name not in _FIELDS:
                raise ProviderError(f"WireGuard ayarında bilinmeyen bölüm var: {line[:40]}")
            sections.append((name, {}))
            continue
        field, _, value = (part.strip() for part in line.partition("="))
        if not sections or not value:
            raise ProviderError("Bu metin bir WireGuard ayarına benzemiyor. VPN hizmetinizin verdiği .conf dosyasının tamamını yapıştırın.")
        name, values = sections[-1]
        if field.lower() in _IGNORED:
            continue
        if field.lower() not in _FIELDS[name]:
            raise ProviderError(f"WireGuard ayarındaki '{field[:40]}' satırı desteklenmiyor.")
        label, check = _FIELDS[name][field.lower()]
        try:
            cleaned = check(value)
        except ValueError as exc:
            raise ProviderError(f"WireGuard ayarındaki '{label}' değeri geçersiz.") from exc
        if cleaned:
            values[label] = f"{values[label]}, {cleaned}" if label in values and label in ("Address", "DNS", "AllowedIPs") else cleaned
    names = [name for name, _ in sections]
    if names.count("interface") != 1 or "peer" not in names or any(_NEEDED[name] - values.keys() for name, values in sections):
        raise ProviderError("WireGuard ayarı eksik: PrivateKey, Address, PublicKey ve Endpoint satırları gerekir.")
    sections.sort(key=lambda section: section[0] != "interface")
    return "\n".join(f"[{name.title()}]\n" + "".join(f"{key} = {value}\n" for key, value in values.items()) for name, values in sections)


class _Tunnel:
    def __init__(self, port: int) -> None:
        self.port = port
        self.state = "starting"  # starting | ready | error
        self.error = ""
        self.task: asyncio.Task[None] | None = None


class VpnTunnels:
    CACHE_SECONDS = 15.0

    def __init__(self, engine: MinerEngine) -> None:
        self.engine = engine
        self.folder = engine.store.data_dir / "vpn"
        self._tunnels: dict[str, _Tunnel] = {}
        self._jobs = _KillWithParent()
        self._binary: tuple[float, str | None] = (0.0, None)

    @property
    def binary(self) -> str | None:
        now = time.monotonic()
        if not self._binary[0] or now - self._binary[0] > self.CACHE_SECONDS:
            self._binary = (now, find_wireproxy())
        return self._binary[1]

    def _file(self, key: str) -> Path:
        return self.folder / f"{key.replace(':', '-')}.conf"

    def has_config(self, key: str) -> bool:
        return self._file(key).is_file()

    def _write(self, path: Path, text: str) -> None:
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        path.unlink(missing_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            file.write(text)

    def save_config(self, key: str, text: str) -> None:
        self._write(self._file(key), clean_wireguard(text))

    def remove_config(self, key: str) -> None:
        self._file(key).unlink(missing_ok=True)

    def proxy_for(self, key: str) -> str:
        """Hesabın VPN'inin yerel adresi. Tünel kurulmamışsa da adres verilir; bağlantı o zaman başarısız olur."""
        tunnel = self._tunnels.get(key)
        return f"socks5h://{_HOST}:{tunnel.port if tunnel else 9}"

    def snapshot(self) -> dict[str, dict[str, str]]:
        return {key: {"state": tunnel.state, "error": tunnel.error} for key, tunnel in list(self._tunnels.items())}

    async def sync(self, *, restart: str = "") -> None:
        """Açık olması gereken tünelleri ayarlardan okur; `restart` ayarı değişen hesaptır."""
        wanted = {
            key for key, settings in self.engine.config.account_settings.items()
            if settings.connection == "vpn" and key in self.engine._runtimes and self.has_config(key)
        }
        for key in [key for key in self._tunnels if key not in wanted or key == restart]:
            await self._stop(self._tunnels.pop(key))
        for key in wanted - self._tunnels.keys():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind((_HOST, 0))
                tunnel = _Tunnel(probe.getsockname()[1])
            self._tunnels[key] = tunnel
            tunnel.task = asyncio.create_task(self._keep(key, tunnel), name=f"vpn-{key}")

    async def wait_ready(self, key: str) -> None:
        tunnel = self._tunnels.get(key)
        deadline = time.monotonic() + _READY_SECONDS
        while tunnel and tunnel.state == "starting" and time.monotonic() < deadline:
            await asyncio.sleep(0.1)

    async def close(self) -> None:
        tunnels, self._tunnels = list(self._tunnels.values()), {}
        await asyncio.gather(*(self._stop(tunnel) for tunnel in tunnels))
        self._jobs.close()

    @staticmethod
    async def _stop(tunnel: _Tunnel) -> None:
        if tunnel.task is not None:
            tunnel.task.cancel()
            await asyncio.gather(tunnel.task, return_exceptions=True)

    def _set(self, key: str, tunnel: _Tunnel, state: str, error: str = "") -> None:
        if (state, error) != (tunnel.state, tunnel.error):
            tunnel.state, tunnel.error = state, error
            if error:
                self.engine.log("WARNING", key, f"VPN bağlantısı kurulamadı: {error}")
            elif state == "ready":
                self.engine.log("INFO", key, "Hesap VPN üzerinden bağlanıyor.")
            self.engine._schedule_state_broadcast()

    async def _keep(self, key: str, tunnel: _Tunnel) -> None:
        delay = 5.0
        while True:
            started = time.monotonic()
            try:
                reason = await self._run_once(key, tunnel)
            except OSError as exc:
                reason = str(exc)
            delay = 5.0 if time.monotonic() - started > _STABLE_SECONDS else min(_MAX_BACKOFF, delay * 2)
            self._set(key, tunnel, "error", reason)
            await asyncio.sleep(delay)

    async def _run_once(self, key: str, tunnel: _Tunnel) -> str:
        binary = self.binary
        if binary is None:
            return "bu cihazda wireproxy kurulu değil."
        # wireproxy ayarı dosyadan ister; dosya yalnızca bu kullanıcıya açıktır ve süreç kapanınca silinir
        running = self._file(key).with_suffix(".run")
        self._write(running, f"{self._file(key).read_text(encoding='utf-8')}\n[Socks5]\nBindAddress = {_HOST}:{tunnel.port}\n")
        env = {name: value for name, value in os.environ.items() if not name.startswith("SDM_")}
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                binary, "--silent", "--config", str(running), env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **subprocess_kwargs(),
            )
            with contextlib.suppress(Exception):
                self._jobs.add(process.pid)
            for _ in range(100):
                if process.returncode is not None:
                    break
                with contextlib.suppress(OSError):
                    _, writer = await asyncio.open_connection(_HOST, tunnel.port)
                    writer.close()
                    self._set(key, tunnel, "ready")
                    break
                await asyncio.sleep(0.1)
            await process.wait()
            return f"wireproxy kapandı (kod {process.returncode}). WireGuard ayarını kontrol edin."
        finally:
            if process is not None and process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), 3)
                except asyncio.TimeoutError:
                    process.kill()
            running.unlink(missing_ok=True)
