"""
Kick için isteğe bağlı düşük kotalı gömülü tarayıcı işçisi (`browser_lite`).
Sessiz ve gizli bir PyQt6-WebEngine sayfasında yayını açar; `block_segments`
modunda ağır video/ses medya parçalarını (.ts, .m4s, .mp4 vb.) engelleyerek
API, .m3u8 ve WebSocket izleme sinyallerinin çalışmasına izin verir.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QByteArray, QTimer, QUrl
from PyQt6.QtNetwork import QNetworkCookie
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PyQt6.QtWebEngineWidgets import QWebEngineView

BLOCKED_EXTENSIONS = (
    ".ts",
    ".m4s",
    ".mp4",
    ".m4v",
    ".m4a",
    ".aac",
    ".mp3",
    ".webm",
    ".flv",
    ".ogg",
    ".wav",
    ".gif",
)

LOWEST_QUALITY_JS = """
(() => {
  try {
    const v = document.querySelector('video');
    if (v) { v.muted = true; v.volume = 0; v.style.opacity = '0'; }
    // En düşük kalite tercihini Kick yerel depolamasına yaz
    localStorage.setItem('player_quality', '160p');
  } catch (e) {}
})();
"""


class LowBandwidthInterceptor(QWebEngineUrlRequestInterceptor):
    def __init__(self, media_mode: str) -> None:
        super().__init__()
        self.media_mode = media_mode
        self._lock = threading.Lock()
        self._blocked_delta = 0

    def _inc(self) -> None:
        with self._lock:
            self._blocked_delta += 1

    def pop_delta(self) -> int:
        with self._lock:
            val = self._blocked_delta
            self._blocked_delta = 0
            return val

    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        if self.media_mode != "block_segments":
            return
        url_str = info.requestUrl().toString().lower()
        path = url_str.split("?", 1)[0]
        # Oynatma listeleri (.m3u8) ve API/WS isteklerine dokunma
        if path.endswith(".m3u8") or path.endswith(".mpd"):
            return
        if path.endswith(BLOCKED_EXTENSIONS):
            info.block(True)
            self._inc()
            return
        rtype = info.resourceType()
        if rtype == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMedia:
            info.block(True)
            self._inc()


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-file", required=True)
    parser.add_argument("--media-mode", default="block_segments", choices=["block_segments", "allow_lowest"])
    args = parser.parse_args()

    cfg_path = Path(args.config_file)
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        emit({"event": "error", "message": f"Yapılandırma okunamadı: {exc}"})
        return 1
    finally:
        try:
            cfg_path.unlink(missing_ok=True)
        except OSError:
            pass

    target_url = str(cfg.get("url") or "").strip()
    cookies = cfg.get("cookies") or []
    if not target_url:
        emit({"event": "error", "message": "Hedef kanal URL'si boş."})
        return 1

    app = QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpUserAgent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
    )
    interceptor = LowBandwidthInterceptor(args.media_mode)
    profile.setUrlRequestInterceptor(interceptor)

    settings = profile.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.AutoLoadImages, False)

    store = profile.cookieStore()
    for c in cookies:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        qc = QNetworkCookie(
            QByteArray(str(c["name"]).encode("utf-8")),
            QByteArray(str(c.get("value") or "").encode("utf-8")),
        )
        qc.setDomain(str(c.get("domain") or ".kick.com"))
        qc.setPath(str(c.get("path") or "/"))
        qc.setSecure(True)
        store.setCookie(qc, QUrl("https://kick.com/"))

    page = QWebEnginePage(profile)
    page.setAudioMuted(True)
    view = QWebEngineView()
    view.setPage(page)
    view.resize(640, 360)

    def _on_load(_ok: bool) -> None:
        page.setAudioMuted(True)
        page.runJavaScript(LOWEST_QUALITY_JS)
        emit({"event": "loaded", "url": target_url})

    view.loadFinished.connect(_on_load)
    view.setUrl(QUrl(target_url))

    def _flush_stats() -> None:
        delta = interceptor.pop_delta()
        if delta > 0:
            emit({"event": "stats", "blocked_delta": delta})

    timer = QTimer()
    timer.timeout.connect(_flush_stats)
    timer.start(8000)

    emit({"event": "started", "url": target_url, "media_mode": args.media_mode})
    rc = app.exec()
    view.deleteLater()
    page.deleteLater()
    del view, page, profile
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
