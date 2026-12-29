from __future__ import annotations

import threading
from typing import Any

from .models import PlatformBandwidth


class BandwidthTracker:
    """Platform bazında gerçek gönderilen/alınan bayt ve tasarruf hesabını tutar."""

    def __init__(self, initial: dict[str, dict[str, Any]] | None = None) -> None:
        self._lock = threading.Lock()
        self._platforms: dict[str, PlatformBandwidth] = {}
        if initial:
            for name, raw in initial.items():
                try:
                    self._platforms[name] = PlatformBandwidth.model_validate(raw)
                except Exception:
                    self._platforms[name] = PlatformBandwidth()

    def _ensure(self, platform: str) -> PlatformBandwidth:
        if platform not in self._platforms:
            self._platforms[platform] = PlatformBandwidth()
        return self._platforms[platform]

    def record_http(
        self,
        platform: str,
        *,
        method: str = "GET",
        bytes_sent: int = 0,
        bytes_received: int = 0,
    ) -> None:
        with self._lock:
            stat = self._ensure(platform)
            stat.bytes_sent += max(0, int(bytes_sent))
            stat.bytes_received += max(0, int(bytes_received))
            stat.requests_count += 1
            if method.upper() == "HEAD":
                stat.head_requests_count += 1

    def record_ws(self, platform: str, *, bytes_sent: int = 0, bytes_received: int = 0) -> None:
        with self._lock:
            stat = self._ensure(platform)
            stat.bytes_sent += max(0, int(bytes_sent))
            stat.bytes_received += max(0, int(bytes_received))
            stat.ws_messages_count += 1

    def record_watch_seconds(self, platform: str, seconds: int) -> None:
        if seconds <= 0:
            return
        with self._lock:
            stat = self._ensure(platform)
            stat.watch_seconds += int(seconds)

    def record_blocked_media(self, platform: str, count: int = 1) -> None:
        if count <= 0:
            return
        with self._lock:
            stat = self._ensure(platform)
            stat.blocked_media_requests += int(count)

    def reset(self) -> None:
        with self._lock:
            self._platforms.clear()

    def export_raw(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: v.model_dump() for k, v in self._platforms.items()}

    def snapshot(self, reference_bitrate_mbps: float = 6.0) -> dict[str, Any]:
        bytes_per_second_ref = (reference_bitrate_mbps * 1_000_000) / 8.0
        with self._lock:
            per_platform: dict[str, Any] = {}
            total_sent = 0
            total_recv = 0
            total_watch_sec = 0
            total_reqs = 0
            total_head = 0
            total_ws = 0
            total_blocked = 0

            for name, stat in self._platforms.items():
                used = stat.total_bytes
                expected = int(stat.watch_seconds * bytes_per_second_ref)
                saved = max(0, expected - used)
                ratio = round((saved / expected) * 100.0, 2) if expected > 0 else 0.0
                per_platform[name] = {
                    **stat.model_dump(),
                    "total_bytes": used,
                    "estimated_normal_bytes": expected,
                    "saved_bytes": saved,
                    "saved_percent": ratio,
                }
                total_sent += stat.bytes_sent
                total_recv += stat.bytes_received
                total_watch_sec += stat.watch_seconds
                total_reqs += stat.requests_count
                total_head += stat.head_requests_count
                total_ws += stat.ws_messages_count
                total_blocked += stat.blocked_media_requests

            total_used = total_sent + total_recv
            total_expected = int(total_watch_sec * bytes_per_second_ref)
            total_saved = max(0, total_expected - total_used)
            total_ratio = round((total_saved / total_expected) * 100.0, 2) if total_expected > 0 else 0.0

            return {
                "reference_bitrate_mbps": reference_bitrate_mbps,
                "total": {
                    "bytes_sent": total_sent,
                    "bytes_received": total_recv,
                    "total_bytes": total_used,
                    "requests_count": total_reqs,
                    "head_requests_count": total_head,
                    "ws_messages_count": total_ws,
                    "watch_seconds": total_watch_sec,
                    "blocked_media_requests": total_blocked,
                    "estimated_normal_bytes": total_expected,
                    "saved_bytes": total_saved,
                    "saved_percent": total_ratio,
                },
                "platforms": per_platform,
            }
