"""
Kullanıcının kendi hesabıyla normal bir Chromium (PyQt6-WebEngine) penceresinde
desteklenen platformlara giriş yapmasını sağlar; 2FA, CAPTCHA veya Cloudflare
doğrulaması çıkarsa kullanıcı kendisi tamamlar.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "0")

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView

from . import use_helper_proxy

TWITCH_ANDROID_CLIENT_ID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"
TOKEN_RE = re.compile(r"[#&]access_token=([A-Za-z0-9_\-]+)", re.IGNORECASE)

PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "twitch": {
        "title": "Twitch ile Giriş Yap",
        "url": (
            f"https://www.twitch.tv/login?client_id={TWITCH_ANDROID_CLIENT_ID}"
            f"&redirect_params=client_id%3D{TWITCH_ANDROID_CLIENT_ID}"
            "%26redirect_uri%3Dhttps%253A%252F%252Fwww.twitch.tv%252F%26response_type%3Dtoken"
        ),
        "domains": ("twitch.tv",),
        "hint": "Twitch hesabınızla giriş yapın. Giriş tamamlanınca token otomatik alınır.",
    },
    "kick": {
        "title": "Kick ile Giriş Yap",
        "url": "https://kick.com",
        "domains": ("kick.com",),
        "hint": "Sağ üstten Kick hesabınızla giriş yapın. Giriş bitince çerezler otomatik yakalanır.",
    },
    "chzzk": {
        "title": "CHZZK (Naver) ile Giriş Yap",
        "url": "https://chzzk.naver.com",
        "domains": ("naver.com", "chzzk.naver.com"),
        "hint": "Naver hesabınızla giriş yapın. NID_AUT ve NID_SES çerezleri otomatik alınır.",
    },
    "steam": {
        "title": "Steam ile Giriş Yap",
        "url": "https://steamcommunity.com/login/home/",
        "domains": ("steamcommunity.com", "login.steampowered.com"),
        "hint": "Steam hesabınızla (varsa Steam Guard ile) giriş yapın.",
    },
    "soop": {
        "title": "SOOP ile Giriş Yap",
        "url": "https://www.sooplive.com",
        "domains": ("sooplive.com", "sooplive.co.kr"),
        "hint": "SOOP hesabınızla giriş yapın; tamamlanınca 'Oturumu Şimdi Yakala'ya tıklayın.",
    },
    "youtube": {
        "title": "YouTube ile Giriş Yap",
        "url": "https://www.youtube.com/account_sharing",
        "domains": ("youtube.com",),
        "hint": "Google/YouTube hesabınızla giriş yapın (Google gömülü tarayıcıyı engellerse Chrome/Firefox eklentisini kullanın).",
    },
    "vkvideo": {
        "title": "VK Video Live ile Giriş Yap",
        "url": "https://live.vkvideo.ru/",
        "domains": ("live.vkvideo.ru", "vkvideo.ru"),
        "hint": "VK Video Live hesabınızla giriş yapın; ardından 'Oturumu Şimdi Yakala'ya tıklayın.",
    },
    "bilibili": {
        "title": "Bilibili ile Giriş Yap",
        "url": "https://passport.bilibili.com/login",
        "domains": ("bilibili.com", "live.bilibili.com"),
        "hint": "Bilibili hesabınızla giriş yapın. SESSDATA çerezi otomatik alınır.",
    },
    "douyu": {
        "title": "Douyu ile Giriş Yap",
        "url": "https://www.douyu.com/",
        "domains": ("douyu.com",),
        "hint": "Douyu hesabınızla giriş yapın. acf_auth çerezi otomatik alınır.",
    },
    "facebook": {
        "title": "Facebook Gaming ile Giriş Yap",
        "url": "https://www.facebook.com/gaming/",
        "domains": ("facebook.com", "fb.gg"),
        "hint": "Facebook hesabınızla giriş yapın. c_user ve xs çerezleri otomatik yakalanır.",
    },
}


class LoginWindow(QMainWindow):
    def __init__(self, platform: str) -> None:
        super().__init__()
        self.platform = platform.lower()
        self.spec = PLATFORM_SPECS[self.platform]
        self.result_payload: dict[str, Any] = {"ok": False, "error": "Pencere kullanıcı tarafından kapatıldı."}
        self._cookies: dict[str, dict[str, str]] = {}
        self._twitch_token: str | None = None
        self._twitch_device_id: str | None = None
        self._finished = False

        self.setWindowTitle(f"{self.spec['title']} — streamdropminer")
        self.resize(1060, 760)

        root = QWidget(self)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QWidget(root)
        bar.setStyleSheet("background:#121722; color:#E5E7EB; border-bottom:1px solid #1E2636;")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(14, 10, 14, 10)

        self.info_label = QLabel(self.spec["hint"], bar)
        self.info_label.setStyleSheet("font-size:13px;")
        bar_layout.addWidget(self.info_label, 1)

        capture_btn = QPushButton("Oturumu Şimdi Yakala", bar)
        capture_btn.setStyleSheet(
            "background:#2563EB; color:white; border:none; border-radius:6px; padding:6px 12px; font-weight:600;"
        )
        capture_btn.clicked.connect(lambda: self._try_emit(manual=True))
        bar_layout.addWidget(capture_btn)

        cancel_btn = QPushButton("İptal", bar)
        cancel_btn.setStyleSheet(
            "background:#1F2937; color:#D1D5DB; border:1px solid #374151; border-radius:6px; padding:6px 12px;"
        )
        cancel_btn.clicked.connect(self.close)
        bar_layout.addWidget(cancel_btn)

        layout.addWidget(bar)

        self.profile = QWebEngineProfile(self)
        self.profile.setHttpUserAgent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        )
        self.profile.cookieStore().cookieAdded.connect(self._on_cookie_added)

        self.page = QWebEnginePage(self.profile, self)
        self.view = QWebEngineView(root)
        self.view.setPage(self.page)
        self.view.urlChanged.connect(self._on_url_changed)
        layout.addWidget(self.view, 1)

        self.setCentralWidget(root)
        self.view.setUrl(QUrl(self.spec["url"]))

    def _finish_ok(self, credentials: dict[str, Any]) -> None:
        if self._finished:
            return
        self._finished = True
        self.result_payload = {"ok": True, "credentials": credentials}
        self.info_label.setText("Giriş yakalandı! Pencere kapatılıyor...")
        QTimer.singleShot(250, self.close)

    def _cookie_map(self) -> dict[str, str]:
        return {c["name"]: c["value"] for c in self._cookies.values() if c.get("name")}

    def _on_url_changed(self, url: QUrl) -> None:
        if self._finished:
            return
        if self.platform == "twitch":
            m = TOKEN_RE.search(url.toString())
            if m:
                self._twitch_token = m.group(1)
                QTimer.singleShot(400, lambda: self._try_emit(manual=False))

    def _on_cookie_added(self, cookie: Any) -> None:
        if self._finished:
            return
        domain = str(cookie.domain()).lower().lstrip(".")
        name = bytes(cookie.name()).decode("utf-8", errors="ignore")
        value = bytes(cookie.value()).decode("utf-8", errors="ignore")
        if not name or not any(domain == d or domain.endswith(f".{d}") for d in self.spec["domains"]):
            return
        if domain == "login.steampowered.com" and name != "steamRefresh_steam":
            return  # bu sitenin aynı adlı çerezleri steamcommunity.com'unkileri ezmesin

        self._cookies[f"{domain}:{name}"] = {
            "name": name,
            "value": value,
            "domain": str(cookie.domain()).lower(),
            "path": str(cookie.path() or "/"),
        }
        if self.platform == "twitch" and name == "unique_id" and value:
            self._twitch_device_id = value
        elif self.platform == "kick" and name == "session_token" and value:
            self.info_label.setText("Kick oturumu algılandı, çerezler alınıyor...")
            QTimer.singleShot(1500, lambda: self._try_emit(manual=False))
        elif self.platform == "chzzk" and name in ("NID_AUT", "NID_SES"):
            cm = self._cookie_map()
            if cm.get("NID_AUT") and cm.get("NID_SES"):
                self.info_label.setText("CHZZK oturumu algılandı...")
                QTimer.singleShot(1000, lambda: self._try_emit(manual=False))
        elif self.platform == "steam" and name == "steamLoginSecure" and value:
            self.info_label.setText("Steam oturumu algılandı...")
            QTimer.singleShot(1200, lambda: self._try_emit(manual=False))
        elif self.platform == "soop" and name.lower() in ("authticket", "pdboxticket") and value:
            QTimer.singleShot(1500, lambda: self._try_emit(manual=False))
        elif self.platform == "youtube" and name in ("SAPISID", "__Secure-3PAPISID") and value:
            QTimer.singleShot(1800, lambda: self._try_emit(manual=False))
        elif self.platform == "bilibili" and name == "SESSDATA" and value:
            QTimer.singleShot(1200, lambda: self._try_emit(manual=False))
        elif self.platform == "douyu" and name == "acf_auth" and value:
            QTimer.singleShot(1200, lambda: self._try_emit(manual=False))
        elif self.platform == "facebook" and name in ("c_user", "xs"):
            cm = self._cookie_map()
            if cm.get("c_user") and cm.get("xs"):
                QTimer.singleShot(1500, lambda: self._try_emit(manual=False))

    def _try_emit(self, *, manual: bool) -> None:
        if self._finished:
            return
        clist = list(self._cookies.values())
        cmap = self._cookie_map()
        hdr = "; ".join(f"{c['name']}={c['value']}" for c in clist if c.get("name"))

        if self.platform == "twitch":
            if self._twitch_token:
                creds: dict[str, Any] = {"access_token": self._twitch_token}
                if self._twitch_device_id:
                    creds["device_id"] = self._twitch_device_id
                self._finish_ok(creds)
                return
            if cmap.get("auth-token"):
                # Çerezdeki oturum web istemcisine aittir ve kampanya sorgularında reddedilir.
                # Giriş yapılmışken bu adres programın kullanabileceği oturumu verir.
                self.info_label.setText("Twitch girişi algılandı, oturum hazırlanıyor. İzin sorulursa onaylayın.")
                self.view.setUrl(QUrl(self.spec["url"]))
                return
        elif self.platform == "kick":
            if cmap.get("session_token"):
                self._finish_ok({"session_token": cmap["session_token"], "cookies": clist})
                return
        elif self.platform == "chzzk":
            if cmap.get("NID_AUT") and cmap.get("NID_SES"):
                self._finish_ok({"nid_aut": cmap["NID_AUT"], "nid_ses": cmap["NID_SES"], "cookies": clist})
                return
        elif self.platform == "steam":
            if cmap.get("steamLoginSecure"):
                self._finish_ok(
                    {
                        "steam_login_secure": cmap["steamLoginSecure"],
                        "sessionid": cmap.get("sessionid", ""),
                        "steamRefresh_steam": cmap.get("steamRefresh_steam", ""),
                    }
                )
                return
        elif self.platform == "soop":
            if any(k.lower() in ("authticket", "pdboxticket") for k in cmap) or (manual and clist):
                self._finish_ok({"cookie_header": hdr, "cookies": clist})
                return
        elif self.platform == "youtube":
            if any(k in cmap for k in ("SAPISID", "SID", "__Secure-3PAPISID")) or (manual and clist):
                self._finish_ok({"cookie_header": hdr, "cookies": clist})
                return
        elif self.platform == "vkvideo":
            if (manual and clist):
                self._finish_ok({"cookie_header": hdr, "cookies": clist})
                return
        elif self.platform == "bilibili":
            if cmap.get("SESSDATA") or (manual and clist):
                self._finish_ok({"sessdata": cmap.get("SESSDATA", ""), "bili_jct": cmap.get("bili_jct", ""), "cookie_header": hdr, "cookies": clist})
                return
        elif self.platform == "douyu":
            if cmap.get("acf_auth") or cmap.get("acf_uid") or (manual and clist):
                self._finish_ok({"cookie_header": hdr, "cookies": clist})
                return
        elif self.platform == "facebook":
            if (cmap.get("c_user") and cmap.get("xs")) or (manual and clist):
                self._finish_ok({"c_user": cmap.get("c_user", ""), "xs": cmap.get("xs", ""), "cookie_header": hdr, "cookies": clist})
                return

        if manual:
            self.info_label.setText("Henüz gerekli oturum çerezi/token bulunamadı. Önce girişi tamamlayın.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=list(PLATFORM_SPECS.keys()))
    args = parser.parse_args()

    # Kendi seçeneklerimiz Qt'ye gitmez: Qt de "--platform" seçeneğini tanır ve "twitch" adlı ekran eklentisini arar
    app = QApplication(sys.argv[:1])
    use_helper_proxy()
    win = LoginWindow(args.platform)
    win.show()
    app.exec()
    print(json.dumps(win.result_payload, ensure_ascii=False), flush=True)
    return 0 if win.result_payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
