from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..desktop import build_helper_cmd, has_webengine, subprocess_kwargs
from ..models import (
    CampaignStatus,
    DropCampaign,
    DropReward,
    LiveChannel,
    PlatformAccount,
    iso_now,
)
from .base import AuthRequiredError, PlatformProvider, ProviderError


def _normalize_page(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if "://" in text:
        u = urlparse(text)
        parts = [p for p in u.path.split("/") if p]
        if not parts:
            return ""
        if parts[0].lower() in ("gaming", "watch", "live") and len(parts) > 1:
            return parts[1]
        return parts[0]
    return text.lstrip("@").strip("/")


def _page_live_url(page: str) -> str:
    return f"https://www.facebook.com/{page}/live/"


class FacebookGamingProvider(PlatformProvider):
    """
    Facebook Gaming (facebook.com/gaming / fb.gg) takip listesi sağlayıcısı.
    Not: Meta bağımsız Facebook Gaming Drops / Level Up API'lerini kaldırmıştır ve
    düz HTTP (headless) isteklerine HTTP 400 döndürür. Bu nedenle masaüstünde
    kullanıcının kendi `c_user`/`xs` çerezleriyle normal `PyQt6-WebEngine` sessiz
    (medya parçaları engellenmiş) tarayıcı işçisini kullanır.
    """

    name = "facebook"
    display_name = "Facebook Gaming"
    accent_color = "#1877F2"
    supports_public_campaigns = True
    capabilities = ["browser_lite", "watchlist", "browser_login", "token_login"]
    tier = "watchlist"
    tagline = "Facebook Gaming (fb.gg) — takip listesi; masaüstünde sessiz PyQt6-WebEngine ile izler."

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_channel: LiveChannel | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._cookie_file: Path | None = None
        self._last_err: str | None = None

    def get_login_spec(self) -> dict[str, Any]:
        return {
            "supports_browser": True,
            "fields": [
                {"name": "c_user", "label": "c_user", "placeholder": "facebook.com c_user çerezi"},
                {"name": "xs", "label": "xs", "placeholder": "facebook.com xs çerezi"},
                {"name": "cookie_header", "label": "Cookie Başlığı (isteğe bağlı)", "placeholder": "c_user=...; xs=..."},
            ],
            "steps": [
                "Tarayıcı Penceresiyle Giriş Yap ile Facebook hesabınıza giriş yapın (veya eklenti / cookies.txt ile aktarın).",
                "Ayarlar'dan takip etmek istediğiniz sayfa/kanal adlarını ekleyin (örn. FacebookGaming veya fb.gg/sayfa).",
                "Not: Meta merkezi Facebook Gaming Drops API'sini kaldırdığı ve düz HTTP'ye 400 döndürdüğü için izleme masaüstünde PyQt6-WebEngine ile yapılır.",
            ],
            "cookie_domains": ["facebook.com", "fb.gg"],
            "login_url": "https://www.facebook.com/gaming/",
        }

    def _cookie_map(self) -> dict[str, str]:
        out: dict[str, str] = {}
        cookies = self.session_data.get("cookies")
        if isinstance(cookies, list):
            for c in cookies:
                if isinstance(c, dict) and c.get("name"):
                    out[str(c["name"])] = str(c.get("value") or "")
        hdr = str(self.session_data.get("cookie_header") or "")
        for part in hdr.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k.strip():
                    out[k.strip()] = v.strip()
        for k in ("c_user", "xs"):
            if self.session_data.get(k):
                out[k] = str(self.session_data[k]).strip()
        return out

    def get_watch_mode_label(self) -> str:
        return "Tarayıcı Lite (Sessiz)" if has_webengine() else "Yalnızca Masaüstü (WebEngine gerekli)"

    def get_watch_interval_seconds(self) -> int:
        return 40

    def has_saved_credentials(self) -> bool:
        cm = self._cookie_map()
        return bool(cm.get("c_user") and cm.get("xs"))

    async def validate_session(self) -> PlatformAccount:
        cm = self._cookie_map()
        if not (cm.get("c_user") and cm.get("xs")):
            self.account = PlatformAccount(
                platform=self.name,
                authenticated=False,
                error="Facebook için c_user ve xs çerezleri gereklidir." if cm else None,
            )
            return self.account
        uid = cm["c_user"]
        self.account = PlatformAccount(
            platform=self.name,
            authenticated=True,
            user_id=uid,
            username=f"FB:{uid}",
            display_name=f"Facebook ({uid})",
            last_verified_at=iso_now(),
        )
        return self.account

    async def login_with_credentials(self, payload: dict[str, Any]) -> PlatformAccount:
        backup = dict(self.session_data)
        fresh: dict[str, Any] = {}
        if payload.get("c_user"):
            fresh["c_user"] = str(payload["c_user"]).strip()
        if payload.get("xs"):
            fresh["xs"] = str(payload["xs"]).strip()
        if payload.get("cookie_header"):
            fresh["cookie_header"] = str(payload["cookie_header"]).strip()
        if isinstance(payload.get("cookies"), list) and payload["cookies"]:
            fresh["cookies"] = payload["cookies"]
        self.session_data = fresh
        acc = await self.validate_session()
        if not acc.authenticated:
            self.session_data = backup
            self.persist_session()
            raise AuthRequiredError(acc.error or "Facebook c_user/xs çerezleri bulunamadı.")
        self.persist_session()
        self.log("INFO", f"Facebook Gaming oturum çerezleri kaydedildi ({acc.username}).")
        return acc

    async def fetch_campaigns(self) -> list[DropCampaign]:
        pages = list(
            dict.fromkeys(_normalize_page(p) for p in getattr(self.config, "facebook_watch_channels", []) if _normalize_page(p))
        )
        campaigns: list[DropCampaign] = []
        for page in pages[:15]:
            # Meta merkezi canlı/drops API sunmadığı için takip listesi öğesi olarak gösterilir
            campaigns.append(
                DropCampaign(
                    id=f"fb-{page.lower()}",
                    platform=self.name,
                    name=f"{page} — Facebook Gaming (Takip Listesi)",
                    game_name=page,
                    status=CampaignStatus.ACTIVE if has_webengine() else CampaignStatus.UPCOMING,
                    is_account_linked=True,
                    account_link_url=_page_live_url(page),
                    is_general=False,
                    allowed_channel_logins=[page],
                    rewards=[
                        DropReward(
                            id=f"fbr-{page.lower()}",
                            campaign_id=f"fb-{page.lower()}",
                            platform=self.name,
                            name="Takip listesi yayını (Meta drops API kapalı)",
                            required_minutes=60,
                        )
                    ],
                )
            )
        return campaigns

    async def find_live_channels(self, campaign: DropCampaign) -> list[LiveChannel]:
        out: list[LiveChannel] = []
        for page in campaign.allowed_channel_logins:
            out.append(
                LiveChannel(
                    platform=self.name,
                    id=page,
                    login=page,
                    display_name=page,
                    game_name=page,
                    is_live=True,
                    drops_enabled=False,
                    url=_page_live_url(page),
                )
            )
        return out

    async def resolve_channel(self, login: str) -> LiveChannel | None:
        page = _normalize_page(login)
        if not page:
            return None
        return LiveChannel(
            platform=self.name,
            id=page,
            login=page,
            display_name=page,
            game_name=page,
            is_live=True,
            drops_enabled=False,
            url=_page_live_url(page),
        )

    async def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            with contextlib.suppress(json.JSONDecodeError):
                msg = json.loads(text)
                if msg.get("event") == "stats":
                    delta = int(msg.get("blocked_delta") or 0)
                    if delta > 0:
                        self.blocked_media_requests += delta
                        self.bandwidth.record_blocked_media(self.name, delta)
                elif msg.get("event") == "error":
                    self._last_err = str(msg.get("message") or "Tarayıcı hatası")

    async def start_watch(self, channel: LiveChannel, campaign: DropCampaign | None) -> bool:
        await self.stop_watch()
        if not has_webengine():
            raise ProviderError(
                "Facebook Gaming düz HTTP (headless) isteklerine HTTP 400 döndürür ve "
                "PyQt6-WebEngine (masaüstü ekranı) gerektirir."
            )
        cm = self._cookie_map()
        cookies = self.session_data.get("cookies")
        if not isinstance(cookies, list) or not cookies:
            cookies = [{"name": k, "value": v, "domain": ".facebook.com", "path": "/"} for k, v in cm.items()]

        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        try:
            json.dump({"cookies": cookies, "url": channel.url or _page_live_url(channel.login)}, tmp)
            tmp.close()
            self._cookie_file = Path(tmp.name)
        except Exception:
            tmp.close()
            raise

        self._last_err = None
        self.blocked_media_requests = 0
        extra = [
            "--config-file",
            str(self._cookie_file),
            "--media-mode",
            self.config.kick_browser_media_mode.value,
            "--enforce-mute",
            "--hide-player",
            "--cookie-origin",
            "https://www.facebook.com/",
            "--default-domain",
            ".facebook.com",
            "--window-title",
            "streamdropminer — Facebook Gaming",
        ]
        if self.data_dir is not None:
            extra.extend(["--profile-dir", str(self.data_dir / "browser_profile" / "facebook")])
        cmd = build_helper_cmd("kick_worker", extra)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **subprocess_kwargs(),
        )
        self._reader_task = asyncio.create_task(self._read_stdout())
        self._current_channel = channel
        return True

    async def tick_watch(self) -> tuple[bool, str | None]:
        if self._current_channel is None:
            return False, "Aktif Facebook Gaming kanalı yok."
        if self._proc is None or self._proc.returncode is not None:
            return False, self._last_err or "Facebook Gaming tarayıcı işçisi kapandı."
        return True, None

    async def stop_watch(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task
            self._reader_task = None
        proc = self._proc
        self._proc = None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
        if self._cookie_file is not None:
            with contextlib.suppress(OSError):
                self._cookie_file.unlink(missing_ok=True)
            self._cookie_file = None
        self._current_channel = None
        self.blocked_media_requests = 0

    async def refresh_progress(self, campaigns: list[DropCampaign], channel: LiveChannel | None = None) -> tuple[bool, dict[str, int]]:
        return True, {}

    async def claim_reward(self, campaign: DropCampaign, reward: DropReward) -> tuple[bool, str]:
        return False, "Meta merkezi Facebook Gaming Drops API'sini kapatmıştır; varsa ödülleri ilgili oyunun sayfasından kontrol edin."
