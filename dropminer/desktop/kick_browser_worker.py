"""
Kick için isteğe bağlı düşük kotalı gömülü tarayıcı işçisi (`browser_lite`).
Sessiz ve gizli (veya isteğe bağlı mini oynatıcı) bir PyQt6-WebEngine sayfasında
yayını açar; `block_segments` modunda ağır video/ses medya parçalarını
(.ts, .m4s, .mp4 vb.) engelleyerek API, .m3u8 ve WebSocket izleme sinyallerinin
çalışmasına izin verir.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QByteArray, QTimer, Qt, QUrl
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
    if (v) { v.muted = true; v.volume = 0; }
    localStorage.setItem('player_quality', '160p');
  } catch (e) {}
})();
"""

ENFORCE_MUTE_JS = """
(() => {
  try {
    document.querySelectorAll('video, audio').forEach((el) => {
      if (!el.muted) el.muted = true;
      if (el.volume !== 0) el.volume = 0;
    });
  } catch (e) {}
})();
"""

HIDE_PLAYER_JS = """
(() => {
  try {
    document.querySelectorAll('video').forEach((v) => {
      v.style.display = 'none';
      v.style.visibility = 'hidden';
      v.style.opacity = '0';
    });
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
    parser.add_argument("--enforce-mute", action="store_true")
    parser.add_argument("--hide-player", action="store_true")
    parser.add_argument("--mini-player", action="store_true")
    parser.add_argument("--profile-dir", default="")
    parser.add_argument("--cookie-origin", default="https://kick.com/")
    parser.add_argument("--default-domain", default=".kick.com")
    parser.add_argument("--window-title", default="streamdropminer — Tarayıcı Lite")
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
    if args.profile_dir:
        pdir = Path(args.profile_dir)
        pdir.mkdir(parents=True, exist_ok=True)
        profile = QWebEngineProfile("StreamDropMinerKickWorker")
        profile.setPersistentStoragePath(str(pdir / "storage"))
        profile.setCachePath(str(pdir / "cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    else:
        profile = QWebEngineProfile()

    profile.setHttpUserAgent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
    )
    interceptor = LowBandwidthInterceptor(args.media_mode)
    profile.setUrlRequestInterceptor(interceptor)

    settings = profile.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.AutoLoadImages, not args.hide_player and args.mini_player)

    store = profile.cookieStore()
    cookie_origin = QUrl(args.cookie_origin)
    for c in cookies:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        qc = QNetworkCookie(
            QByteArray(str(c["name"]).encode("utf-8")),
            QByteArray(str(c.get("value") or "").encode("utf-8")),
        )
        qc.setDomain(str(c.get("domain") or args.default_domain))
        qc.setPath(str(c.get("path") or "/"))
        qc.setSecure(True)
        store.setCookie(qc, cookie_origin)

    page = QWebEnginePage(profile)
    if args.enforce_mute:
        page.setAudioMuted(True)
    view = QWebEngineView()
    view.setPage(page)
    view.setWindowTitle(args.window_title)

    if args.hide_player:
        view.resize(640, 360)
        view.hide()
    elif args.mini_player:
        view.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        view.resize(400, 225)
        view.show()
    else:
        view.resize(854, 480)
        view.showMinimized()

    def _on_load(_ok: bool) -> None:
        if args.enforce_mute:
            page.setAudioMuted(True)
        page.runJavaScript(LOWEST_QUALITY_JS)
        if args.hide_player:
            page.runJavaScript(HIDE_PLAYER_JS)
        emit({"event": "loaded", "url": target_url})

    view.loadFinished.connect(_on_load)
    view.setUrl(QUrl(target_url))

    def _flush_stats() -> None:
        if args.enforce_mute:
            page.setAudioMuted(True)
            page.runJavaScript(ENFORCE_MUTE_JS)
        if args.hide_player:
            page.runJavaScript(HIDE_PLAYER_JS)
        delta = interceptor.pop_delta()
        if delta > 0:
            emit({"event": "stats", "blocked_delta": delta})

    timer = QTimer()
    timer.timeout.connect(_flush_stats)
    timer.start(4000)

    emit({"event": "started", "url": target_url, "media_mode": args.media_mode})
    rc = app.exec()
    view.deleteLater()
    page.deleteLater()
    del view, page, profile
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
