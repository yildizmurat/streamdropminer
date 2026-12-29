"""En düşük kalitede HLS izleme.

Yayının parçalarını gerçek bir oynatıcı gibi sırayla indirir; görüntü çözülmez, saklanmaz ve gösterilmez.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

_ATTRIBUTE_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
_START_SEGMENTS = 3  # oynatıcılar gibi canlı ucun biraz gerisinden başlanır
_STALL_SECONDS = 30.0
_MAX_POLL_SECONDS = 10.0
_RETRY_SECONDS = (1.0, 5.0, 15.0, 30.0, 60.0)


class HlsError(Exception):
    """Yayın listesi veya parçaları alınamadı."""


@dataclass(frozen=True)
class Variant:
    url: str
    bandwidth: int
    height: int

    @property
    def label(self) -> str:
        return f"{self.height}p" if self.height else f"{round(self.bandwidth / 1000)} kbps"


@dataclass(frozen=True)
class Segment:
    number: int
    url: str
    seconds: float


@dataclass(frozen=True)
class MediaPlaylist:
    segments: list[Segment]
    init_url: str | None
    target_seconds: float
    ended: bool

    @property
    def poll_seconds(self) -> float:
        """Hiçbir parça kaçmayacak kadar sık, gereksiz liste isteği yapmayacak kadar seyrek."""
        window = sum(s.seconds for s in self.segments)
        return max(1.5, min(max(self.target_seconds, window / 3), window / 2, _MAX_POLL_SECONDS))


def lowest_variant(text: str, base_url: str) -> Variant | None:
    """Ana listedeki en düşük kaliteli görüntü. Sıraya güvenilmez: kimi platform en yükseği sona koyar."""
    found: list[Variant] = []
    info: dict[str, str] | None = None
    for line in map(str.strip, text.splitlines()):
        if line.startswith("#EXT-X-STREAM-INF:"):
            info = {key: value.strip('"') for key, value in _ATTRIBUTE_RE.findall(line)}
        elif line and not line.startswith("#") and info is not None:
            height = info.get("RESOLUTION", "").lower().partition("x")[2]
            bandwidth = info.get("BANDWIDTH", "")
            found.append(Variant(
                urljoin(base_url, line), int(bandwidth) if bandwidth.isdigit() else 0, int(height) if height.isdigit() else 0
            ))
            info = None
    video = [v for v in found if v.height] or found  # yalnızca ses taşıyan akış, görüntü varken seçilmez
    return min(video, key=lambda v: (v.bandwidth or float("inf"), v.height), default=None)


def parse_media(text: str, base_url: str) -> MediaPlaylist:
    number, seconds, target, ended = 0, 0.0, 6.0, False
    init_url: str | None = None
    segments: list[Segment] = []
    for line in map(str.strip, text.splitlines()):
        name, _, value = line.partition(":")
        if name == "#EXT-X-MEDIA-SEQUENCE" and value.isdigit():
            number = int(value)
        elif name == "#EXT-X-TARGETDURATION":
            with contextlib.suppress(ValueError):
                target = float(value)
        elif name == "#EXTINF":
            with contextlib.suppress(ValueError):
                seconds = float(value.partition(",")[0])
        elif name == "#EXT-X-MAP":
            uri = dict(_ATTRIBUTE_RE.findall(value)).get("URI", "").strip('"')
            init_url = urljoin(base_url, uri) if uri else None
        elif name == "#EXT-X-ENDLIST":
            ended = True
        elif line and not line.startswith("#"):
            segments.append(Segment(number + len(segments), urljoin(base_url, line), seconds or target))
            seconds = 0.0
    return MediaPlaylist(segments, init_url, target, ended)


class HlsPlayer:
    """Tek bir yayını arka planda izler. `healthy` ise parçalar düzenli geliyordur."""

    def __init__(
        self,
        fetch: Callable[[str], Awaitable[httpx.Response]],
        resolve: Callable[[], Awaitable[str | None]],
        on_error: Callable[[str], None] = lambda _message: None,
    ) -> None:
        self._fetch = fetch
        self._resolve = resolve
        self._on_error = on_error
        self.quality = ""
        self.error = ""
        self.segments = 0
        self._last_segment_at = 0.0
        self._task = asyncio.create_task(self._run(), name="hls-player")

    @property
    def healthy(self) -> bool:
        return self.segments > 0 and not self.error and time.monotonic() - self._last_segment_at < _STALL_SECONDS

    def stop(self) -> None:
        self._task.cancel()

    async def _run(self) -> None:
        failures = 0
        while True:
            before = self.segments
            try:
                await self._play()
            except Exception as exc:  # izleme sinyali sürer; video alınamaması programı durdurmaz
                failures = 0 if self.segments > before else failures + 1
                if failures:  # sorunsuz oynarken bitmiş bir adres için önce sessizce yenisi alınır
                    self._report(str(exc) or type(exc).__name__)
                wait = float(getattr(exc, "retry_after", 0) or 0)
                await asyncio.sleep(max(wait, _RETRY_SECONDS[min(failures, len(_RETRY_SECONDS) - 1)]))

    def _report(self, message: str) -> None:
        if not self.error:
            self._on_error(message)
        self.error = message

    async def _get(self, url: str) -> httpx.Response:
        response = await self._fetch(url)
        if response.status_code >= 400:
            raise HlsError(f"Yayın sunucusu HTTP {response.status_code} döndürdü.")
        return response

    async def _play(self) -> None:
        url = await self._resolve()
        if not url:
            raise HlsError("Yayının oynatma adresi alınamadı.")
        text = (await self._get(url)).text
        if (variant := lowest_variant(text, url)) is not None:
            url, self.quality = variant.url, variant.label
            text = (await self._get(url)).text
        played: int | None = None
        init_url: str | None = None
        changed_at = time.monotonic()
        while True:
            playlist = parse_media(text, url)
            fresh = [s for s in playlist.segments if played is None or s.number > played]
            if played is None:
                fresh = fresh[-_START_SEGMENTS:]
            elif playlist.segments and playlist.segments[-1].number < played:
                raise HlsError("Yayın yeniden başladı.")
            if fresh and playlist.init_url and playlist.init_url != init_url:
                await self._get(playlist.init_url)
                init_url = playlist.init_url
            for segment in fresh:
                played = segment.number
                if (await self._fetch(segment.url)).status_code >= 400:
                    continue  # tek parça listeden düşmüş olabilir; hepsi alınamıyorsa aşağıdaki süre dolar
                self.segments += 1
                self._last_segment_at = changed_at = time.monotonic()
                self.error = ""
            if playlist.ended:
                raise HlsError("Yayın sona erdi.")
            if time.monotonic() - changed_at > _STALL_SECONDS:
                raise HlsError("Yayından yeni parça gelmiyor.")
            await asyncio.sleep(playlist.poll_seconds)
            text = (await self._get(url)).text
