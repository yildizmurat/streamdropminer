from __future__ import annotations

import asyncio
import contextlib
import math
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import APP_NAME, __version__
from ..engine import MinerEngine
from ..env_config import RuntimeEnv
from ..providers import AuthRequiredError, ChallengeRequiredError, ProviderError, RateLimitedError
from .auth import (
    SESSION_COOKIE_NAME,
    TOKEN_TTL_SECONDS,
    WEB_APP_TTL_SECONDS,
    PanelAuth,
    TooManyAttempts,
    foreign_host,
    foreign_origin,
    is_remote,
)
from .oidc import FLOW_COOKIE, FLOW_SECONDS, OidcError, OidcLogin


def _resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "dropminer" / "web" / "static"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "static"


STATIC_DIR = _resolve_static_dir()

_PUBLIC_API_PATHS = {
    "/api/health",
    "/api/panel-auth/status",
    "/api/panel-auth/login",
    "/api/panel-auth/logout",
    "/api/panel-auth/telegram",
    "/api/panel-auth/oidc/login",
    "/api/panel-auth/oidc/callback",
}
_LOCAL_ONLY_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


class TokenLoginRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    token: str = ""
    cookie_header: str = ""
    device_id: str | None = None
    cookies: list[dict[str, Any]] | None = None


class PanelLoginRequest(BaseModel):
    password: str = ""


class WebAppLoginRequest(BaseModel):
    init_data: str = Field(max_length=8192)


class PanelPasswordRequest(BaseModel):
    password: str = Field(max_length=200)
    current: str = ""


class PinWatchRequest(BaseModel):
    campaign_id: str | None = None
    channel_login: str | None = None


class ClaimRequest(BaseModel):
    platform: str
    campaign_id: str
    reward_id: str


class QueueAddRequest(BaseModel):
    target: str
    platform: str = "kick"
    target_minutes: int = 0
    label: str = ""
    campaign_id: str | None = None
    avatar_url: str | None = None


class QueueAddCampaignRequest(BaseModel):
    platform: str
    campaign_id: str
    target_minutes: int = 0
    channel_login: str | None = None


class QueueUpdateRequest(BaseModel):
    target_minutes: int | None = None
    label: str | None = None


class QueueActionRequest(BaseModel):
    action: str


class QueueMoveRequest(BaseModel):
    direction: int


class QueueScopeRequest(BaseModel):
    platform: str | None = None


class CookiesImportTxtRequest(BaseModel):
    content: str = ""


class AccountAddRequest(BaseModel):
    platform: str


class SteamLibraryRequest(BaseModel):
    source: Literal["profile", "account", "local"]


class ConnectionRequest(BaseModel):
    connection: Literal["", "direct", "proxy", "vpn"]
    proxy_url: str = ""
    wireguard: str = Field(default="", max_length=20_000)  # .conf dosyasının içeriği; boşsa kayıtlı olan kullanılır


class UpNextRequest(BaseModel):
    action: Literal["move", "next", "reset"]
    campaign_id: str = ""
    direction: int = 1


class BrowserImportRequest(BaseModel):
    browser: str = "auto"


def _first_problem(exc: ValidationError) -> str:
    """Hata olduğu gibi yazılırsa girilen değer (belki bir belirteç) metne karışır; yalnızca açıklaması alınır."""
    return exc.errors()[0]["msg"].removeprefix("Value error, ")


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValidationError):
        return HTTPException(status_code=422, detail=_first_problem(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AuthRequiredError):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, ChallengeRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, RateLimitedError):
        return HTTPException(
            status_code=429, detail=str(exc), headers={"Retry-After": str(math.ceil(exc.retry_after))}
        )
    if isinstance(exc, ProviderError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def create_app(engine: MinerEngine | None = None, runtime_env: RuntimeEnv | None = None) -> FastAPI:
    env = runtime_env or (engine.runtime_env if engine is not None else RuntimeEnv())
    miner = engine or MinerEngine(runtime_env=env)
    panel_auth = PanelAuth(
        env.web_password, env.session_secret, miner.store.data_dir, oidc=env.oidc_enabled, exposed=env.is_remote_exposed
    )
    oidc = (
        OidcLogin(env.oidc_issuer, env.oidc_client_id, env.oidc_client_secret, env.oidc_allowed, env.public_url)
        if env.oidc_enabled
        else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if env.is_remote_exposed and not panel_auth.enabled:
            miner.log(
                "WARNING",
                "system",
                "UYARI: Sunucu yerel ağa açık (SDM_HOST="
                f"{env.host}) ancak şifresi yok! Panelde Ayarlar › Sistem bölümünden şifre belirleyin.",
            )
        if env.oidc_issuer and not env.oidc_enabled:
            miner.log("WARNING", "system", "OIDC girişi kapalı: SDM_OIDC_CLIENT_ID ve SDM_OIDC_ALLOWED da gerekli.")
        # Panel, oturum denetimi ve kampanya taraması bitmeden açılsın; masaüstü penceresi yalnızca birkaç saniye bekler
        starting = asyncio.create_task(miner.startup(), name="engine-startup")

        def _report(task: asyncio.Task[None]) -> None:
            if not task.cancelled() and (exc := task.exception()) is not None:
                miner.log("ERROR", "system", f"Başlangıç tamamlanamadı: {exc}")

        starting.add_done_callback(_report)
        try:
            yield
        finally:
            starting.cancel()
            await asyncio.wait([starting])
            await miner.shutdown()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)
    app.state.engine = miner
    app.state.panel_auth = panel_auth
    miner.remote.bind(app, panel_auth)

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next: Any):
        path = request.url.path
        remote = is_remote(request)
        if remote and path in _LOCAL_ONLY_PATHS:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        if not panel_auth.requires(request):  # şifresiz panel başka sitelere kapalı olmalı
            if foreign_host(request, env.public_url):
                message = (
                    "Panel bu alan adından açılamıyor. Bu ad size aitse .env dosyasına SDM_PUBLIC_URL olarak yazın "
                    "ya da panele şifre koyun."
                )
                return PlainTextResponse(message, 403) if path == "/" else JSONResponse({"detail": message}, 403)
            if request.method not in ("GET", "HEAD", "OPTIONS") and foreign_origin(request, env.public_url):
                return JSONResponse({"detail": "Başka bir siteden gelen istek reddedildi."}, 403)
        if request.method != "OPTIONS" and path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
            if not panel_auth.is_authorized(request):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Panel şifresi gerekiyor.", "panel_auth_required": True},
                )
        response = await call_next(request)
        if remote:
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["X-Frame-Options"] = "DENY"  # panel başka bir sayfanın içine gizlenip tıklatılamasın
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(chrome-extension|moz-extension|extension)://.*$|^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def revalidate_panel_files(request: Request, call_next: Any):
        """Güncellemeden sonra pencere eski panel dosyalarını kullanmasın; değişmeyen dosya 304 döner."""
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def pwa_manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> FileResponse:
        return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        return {
            "ok": True,
            "app": APP_NAME,
            "version": __version__,
            "auth_required": panel_auth.requires(request),
        }

    @app.get("/api/panel-auth/status")
    async def panel_auth_status(request: Request) -> dict[str, Any]:
        return {
            "enabled": panel_auth.requires(request),
            "authenticated": panel_auth.is_authorized(request),
            "password": panel_auth.has_password,
            "oidc": oidc is not None,
            "remote": is_remote(request),
        }

    def _set_session_cookie(response: Response, request: Request, ttl: int = TOKEN_TTL_SECONDS) -> str:
        token = panel_auth.issue_token(ttl)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=ttl,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            path="/",
        )
        return token

    @app.get("/api/panel-auth/oidc/login")
    async def oidc_login(request: Request) -> Response:
        if oidc is None:
            raise HTTPException(status_code=404, detail="OIDC girişi ayarlanmamış.")
        try:
            target, flow = await oidc.begin(str(request.base_url))
        except (OidcError, httpx.HTTPError, ValueError) as exc:
            return RedirectResponse(f"/?{urlencode({'login_error': str(exc) or 'Kimlik sağlayıcıya ulaşılamadı.'})}", 303)
        response = RedirectResponse(target, 303)
        response.set_cookie(
            FLOW_COOKIE, flow, max_age=FLOW_SECONDS, httponly=True, samesite="lax",
            secure=request.url.scheme == "https", path="/api/panel-auth/oidc",
        )
        return response

    @app.get("/api/panel-auth/oidc/callback")
    async def oidc_callback(request: Request, state: str = "", code: str = "", error: str = "") -> Response:
        if oidc is None:
            raise HTTPException(status_code=404, detail="OIDC girişi ayarlanmamış.")
        try:
            if error or not code:
                raise OidcError("Giriş iptal edildi ya da reddedildi.")
            user = await oidc.finish(str(request.base_url), request.cookies.get(FLOW_COOKIE, ""), state, code)
        except (OidcError, httpx.HTTPError, ValueError, KeyError) as exc:
            message = str(exc) if isinstance(exc, OidcError) else "Kimlik sağlayıcıyla giriş tamamlanamadı."
            miner.log("WARNING", "system", f"OIDC girişi başarısız: {message}")
            response: Response = RedirectResponse(f"/?{urlencode({'login_error': message})}", 303)
        else:
            miner.log("INFO", "system", f"Panele OIDC ile girildi: {user}")
            response = RedirectResponse("/", 303)
            _set_session_cookie(response, request)
        response.delete_cookie(FLOW_COOKIE, path="/api/panel-auth/oidc")
        return response

    @app.post("/api/panel-auth/login")
    async def panel_auth_login(req: PanelLoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if not panel_auth.requires(request):
            return {"ok": True, "token": ""}
        _check_password(req.password, request, "Hatalı panel şifresi.")
        return {"ok": True, "token": _set_session_cookie(response, request)}

    @app.post("/api/panel-auth/telegram")
    async def panel_auth_telegram(req: WebAppLoginRequest, request: Request, response: Response) -> dict[str, Any]:
        """Telegram mini uygulamasından giriş: şifre yerine Telegram'ın imzası sorulur, yalnızca botun sahibi girebilir."""
        if not panel_auth.requires(request):
            return {"ok": True}
        if not miner.telegram.web_app_owner(req.init_data):
            raise HTTPException(status_code=401, detail="Telegram girişi doğrulanamadı. Paneli bottaki düğmeden yeniden açın.")
        miner.log("INFO", "system", "Panel Telegram mini uygulamasından açıldı.")
        _set_session_cookie(response, request, WEB_APP_TTL_SECONDS)
        return {"ok": True}

    def _check_password(candidate: str, request: Request, wrong: str) -> None:
        try:
            correct, locked = panel_auth.attempt(candidate, request)
        except TooManyAttempts as exc:
            raise HTTPException(429, str(exc), headers={"Retry-After": str(math.ceil(exc.wait_seconds))}) from None
        if locked:
            miner.log("WARNING", "system", "Panele çok sayıda hatalı şifre denendi; denemeler bir süre durduruldu.")
        if not correct:
            raise HTTPException(status_code=401, detail=wrong)

    @app.post("/api/panel-auth/password")
    async def set_panel_password(req: PanelPasswordRequest, request: Request, response: Response) -> dict[str, Any]:
        """Panel şifresini belirler. Şifreyle açılmış bir oturumdan değiştirmek için eski şifre de gerekir."""
        if panel_auth.requires(request) and panel_auth.has_password:
            _check_password(req.current, request, "Şu anki şifre hatalı.")
        try:
            panel_auth.set_password(req.password)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        miner.log("INFO", "system", "Panel şifresi belirlendi; önceki uzak oturumlar kapatıldı.")
        if panel_auth.requires(request):
            _set_session_cookie(response, request)
        miner.remote.sync()
        miner._schedule_state_broadcast()
        return {"ok": True, "remote": miner.remote.snapshot()}

    @app.post("/api/remote/restart")
    async def restart_remote() -> dict[str, Any]:
        miner.remote.sync(restart=True)
        return {"ok": True, "remote": miner.remote.snapshot()}

    @app.post("/api/panel-auth/logout")
    async def panel_auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return miner.get_state_snapshot()

    @app.get("/api/campaigns")
    async def get_campaigns(platform: str | None = Query(default=None)) -> dict[str, Any]:
        try:
            return {"campaigns": miner.get_campaigns_list(platform)}
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/campaigns/{campaign_id}/channels")
    async def get_campaign_channels(campaign_id: str, platform: str = Query()) -> dict[str, Any]:
        try:
            return await miner.get_campaign_channels(platform, campaign_id)
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/logs")
    async def get_logs(limit: int = Query(default=200, ge=1, le=400)) -> dict[str, Any]:
        return {"logs": miner.get_logs(limit)}

    @app.post("/api/logs/clear")
    async def clear_logs() -> dict[str, Any]:
        miner._logs.clear()
        return {"ok": True}

    @app.put("/api/config")
    async def put_config(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            cfg = miner.update_config(payload)
            return {"ok": True, "config": cfg.model_dump(mode="json")}
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=_first_problem(exc)) from None
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.post("/api/stats/reset")
    async def reset_stats() -> dict[str, Any]:
        miner.bandwidth.reset()
        miner.store.save_stats({})
        miner._schedule_state_broadcast()
        return {"ok": True}

    @app.post("/api/telegram/pair")
    async def telegram_pair() -> dict[str, Any]:
        try:
            return {"ok": True, "telegram": await miner.telegram.start_pairing()}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/telegram/requests/{user_id}/dismiss")
    async def telegram_dismiss(user_id: str) -> dict[str, Any]:
        miner.telegram.dismiss(user_id)
        return {"ok": True, "telegram": miner.telegram.snapshot()}

    @app.post("/api/notifications/test")
    async def test_notification() -> dict[str, Any]:
        ok, err = await miner._send_notification(
            event="test",
            title="Test Bildirimi — streamdropminer",
            message="Bildirimler çalışıyor.",
            color=0x38BDF8,
        )
        if not ok:
            raise HTTPException(status_code=400, detail=err or "Bildirim gönderilemedi.")
        return {"ok": True}

    @app.get("/api/channels")
    async def get_channels(platform: str | None = Query(default=None)) -> dict[str, Any]:
        try:
            return {"channels": miner.get_tracked_channels(platform)}
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/history")
    async def get_history() -> dict[str, Any]:
        return {"history": [r.model_dump(mode="json") for r in reversed(miner.claimed_history)]}

    @app.get("/api/sub-rewards")
    async def get_sub_rewards(include_dismissed: bool = Query(default=False)) -> dict[str, Any]:
        return {"sub_rewards": miner.get_sub_rewards(include_dismissed=include_dismissed)}

    @app.post("/api/sub-rewards/reset")
    async def reset_sub_rewards() -> dict[str, Any]:
        miner.reset_sub_rewards()
        return {"ok": True}

    @app.post("/api/sub-rewards/{reward_id:path}/dismiss")
    async def dismiss_sub_reward(reward_id: str) -> dict[str, Any]:
        ok = miner.dismiss_sub_reward(reward_id)
        if not ok:
            raise HTTPException(status_code=400, detail="Geçersiz ödül kimliği.")
        return {"ok": True}

    @app.get("/api/queue")
    async def get_queue() -> dict[str, Any]:
        return {"queue": miner.get_queue(), "running": miner.queue_running}

    @app.post("/api/queue")
    async def add_queue(req: QueueAddRequest) -> dict[str, Any]:
        try:
            item = miner.add_queue_item(
                req.target,
                platform=req.platform,
                target_minutes=req.target_minutes,
                label=req.label,
                campaign_id=req.campaign_id,
                avatar_url=req.avatar_url,
            )
            return {"ok": True, "item": item.to_public_dict()}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/queue/add-campaign")
    async def add_queue_campaign(req: QueueAddCampaignRequest) -> dict[str, Any]:
        try:
            items = miner.add_campaign_to_queue(
                req.platform,
                req.campaign_id,
                target_minutes=req.target_minutes,
                channel_login=req.channel_login,
            )
            return {"ok": True, "count": len(items), "items": [i.to_public_dict() for i in items]}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/queue/start")
    async def start_queue(req: QueueScopeRequest | None = None) -> dict[str, Any]:
        plat = req.platform if req else None
        results = await miner.start_queue(plat)
        return {"ok": True, "results": results, "running": miner.queue_running}

    @app.post("/api/queue/stop")
    async def stop_queue(req: QueueScopeRequest | None = None) -> dict[str, Any]:
        plat = req.platform if req else None
        miner.stop_queue(plat)
        return {"ok": True, "running": miner.queue_running}

    @app.patch("/api/queue/{item_id}")
    async def update_queue(item_id: str, req: QueueUpdateRequest) -> dict[str, Any]:
        try:
            item = miner.update_queue_item(item_id, target_minutes=req.target_minutes, label=req.label)
            return {"ok": True, "item": item.to_public_dict()}
        except Exception as exc:
            raise _http_error(exc)

    @app.delete("/api/queue/{item_id}")
    async def delete_queue(item_id: str) -> dict[str, Any]:
        if not miner.remove_queue_item(item_id):
            raise HTTPException(status_code=404, detail="Kuyruk öğesi bulunamadı.")
        return {"ok": True}

    @app.post("/api/queue/{item_id}/action")
    async def queue_action(item_id: str, req: QueueActionRequest) -> dict[str, Any]:
        try:
            item = await miner.queue_item_action(item_id, req.action)
            return {"ok": True, "item": item.to_public_dict()}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/queue/{item_id}/move")
    async def queue_move(item_id: str, req: QueueMoveRequest) -> dict[str, Any]:
        if not miner.move_queue_item(item_id, req.direction):
            raise HTTPException(status_code=400, detail="Taşınamadı.")
        return {"ok": True}

    @app.post("/api/check")
    async def run_checkup() -> dict[str, Any]:
        return await miner.checkup.run()

    @app.get("/api/debug/dump")
    async def debug_dump() -> JSONResponse:
        return JSONResponse(
            content=miner.get_debug_dump(),
            headers={"Content-Disposition": 'attachment; filename="streamdropminer-dump.json"'},
        )

    @app.post("/api/miner/start")
    async def start_all() -> dict[str, Any]:
        results = await miner.start_all()
        return {"ok": True, "results": results}

    @app.post("/api/miner/stop")
    async def stop_all() -> dict[str, Any]:
        await miner.stop_all()
        return {"ok": True}

    @app.post("/api/miner/{platform}/start")
    async def start_platform(platform: str) -> dict[str, Any]:
        try:
            await miner.start_platform(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/miner/{platform}/stop")
    async def stop_platform(platform: str) -> dict[str, Any]:
        try:
            await miner.stop_platform(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/miner/{platform}/resume")
    async def resume_platform(platform: str) -> dict[str, Any]:
        try:
            await miner.resume_platform(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/miner/{platform}/refresh")
    async def refresh_platform(platform: str) -> dict[str, Any]:
        try:
            campaigns = await miner.refresh_campaigns(platform, user_initiated=True)
            return {"ok": True, "count": len(campaigns)}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/miner/{platform}/watch")
    async def pin_watch(platform: str, req: PinWatchRequest) -> dict[str, Any]:
        try:
            await miner.pin_watch(platform, campaign_id=req.campaign_id, channel_login=req.channel_login)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/miner/{platform}/auto")
    async def clear_manual(platform: str) -> dict[str, Any]:
        try:
            await miner.clear_manual_watch(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/token")
    async def auth_token(platform: str, req: TokenLoginRequest) -> dict[str, Any]:
        try:
            acc = await miner.login_with_token(platform, req.model_dump())
            return {"ok": True, "account": acc.model_dump(mode="json")}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/browser")
    async def auth_browser(platform: str) -> dict[str, Any]:
        try:
            acc = await miner.launch_browser_login(platform)
            return {"ok": True, "account": acc.model_dump(mode="json")}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/accounts")
    async def account_add(req: AccountAddRequest) -> dict[str, Any]:
        try:
            return {"ok": True, "platform": miner.add_account(req.platform)}
        except Exception as exc:
            raise _http_error(exc)

    @app.delete("/api/accounts/{platform}")
    async def account_remove(platform: str) -> dict[str, Any]:
        try:
            await miner.remove_account(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.put("/api/accounts/{platform}/settings")
    async def account_settings(platform: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"ok": True, "settings": miner.update_account_settings(platform, payload).model_dump()}
        except Exception as exc:
            raise _http_error(exc)

    @app.put("/api/accounts/{platform}/connection")
    async def account_connection(platform: str, req: ConnectionRequest) -> dict[str, Any]:
        try:
            settings = await miner.set_account_connection(platform, req.connection, req.proxy_url, req.wireguard)
            return {"ok": True, "settings": settings.model_dump()}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/accounts/{platform}/ip")
    async def account_ip(platform: str) -> dict[str, str]:
        try:
            return await miner.check_account_ip(platform)
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/accounts/{platform}/up-next")
    async def account_up_next(platform: str, req: UpNextRequest) -> dict[str, Any]:
        """Hesabın sırasını düzenler: `move` bir adım kaydırır, `next` izlenenin arkasına alır, `reset` sıfırlar."""
        try:
            if req.action == "move":
                miner.move_up_next(platform, req.campaign_id, req.direction)
            elif req.action == "next":
                miner.mine_next(platform, req.campaign_id)
            else:
                miner.reset_up_next(platform)
            return {"ok": True, "up_next": miner.get_up_next()}
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/points")
    async def points() -> dict[str, Any]:
        return miner.get_points()

    @app.post("/api/points/refresh")
    async def points_refresh() -> dict[str, Any]:
        try:
            await miner.refresh_points()
            return miner.get_points()
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/steam/library")
    async def steam_library() -> dict[str, Any]:
        return miner.get_steam_library()

    @app.post("/api/steam/library/refresh")
    async def steam_library_refresh(req: SteamLibraryRequest) -> dict[str, Any]:
        try:
            return await miner.refresh_steam_library(req.source)
        except Exception as exc:
            raise _http_error(exc)

    @app.get("/api/codes")
    async def codes() -> dict[str, Any]:
        return {"codes": miner.get_codes()}

    @app.post("/api/auth/{platform}/device")
    async def auth_device(platform: str) -> dict[str, Any]:
        try:
            return {"ok": True, "login_code": await miner.start_device_login(platform)}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/device/cancel")
    async def auth_device_cancel(platform: str) -> dict[str, Any]:
        try:
            miner.cancel_device_login(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/import-cookies-txt")
    async def auth_import_cookies_txt(platform: str, req: CookiesImportTxtRequest) -> dict[str, Any]:
        try:
            acc = await miner.import_cookies_txt(platform, req.content)
            return {"ok": True, "account": acc.model_dump(mode="json")}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/import-browser")
    async def auth_import_browser(platform: str, req: BrowserImportRequest) -> dict[str, Any]:
        try:
            acc = await miner.import_browser_cookies(platform, req.browser)
            return {"ok": True, "account": acc.model_dump(mode="json")}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/validate")
    async def auth_validate(platform: str) -> dict[str, Any]:
        try:
            acc = await miner.validate_platform(platform)
            return {"ok": acc.authenticated, "account": acc.model_dump(mode="json")}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/auth/{platform}/logout")
    async def auth_logout(platform: str) -> dict[str, Any]:
        try:
            await miner.logout_platform(platform)
            return {"ok": True}
        except Exception as exc:
            raise _http_error(exc)

    @app.post("/api/rewards/claim")
    async def claim_reward(req: ClaimRequest) -> dict[str, Any]:
        try:
            ok, msg = await miner.claim_reward(req.platform, req.campaign_id, req.reward_id)
            return {"ok": ok, "message": msg}
        except Exception as exc:
            raise _http_error(exc)

    async def _accept(websocket: WebSocket) -> bool:
        if not panel_auth.requires(websocket) and (
            foreign_host(websocket, env.public_url) or foreign_origin(websocket, env.public_url)
        ):
            await websocket.close()  # kabul edilmeden: tarayıcıya 403 döner
            return False
        await websocket.accept()  # kabul edilmeden kapatılırsa tarayıcı 4401 kodunu göremez ve kilit ekranı açılmaz
        if not panel_auth.is_authorized(websocket):
            await websocket.close(code=4401)
            return False
        return True

    @app.websocket("/ws/login/{platform}")
    async def ws_login(websocket: WebSocket, platform: str) -> None:
        """Panelin içindeki giriş penceresi: görüntü panele, tıklama ve yazılar sayfaya gider."""
        if foreign_origin(websocket, env.public_url):
            await websocket.close()
            return
        if not await _accept(websocket):
            return
        try:
            login = await miner.web_login.open(platform)
            await login.serve(websocket.send_json, websocket.send_bytes, websocket.receive_json)
            await websocket.close()
        except (ProviderError, ValueError) as exc:
            with contextlib.suppress(Exception):
                await websocket.send_json({"type": "status", "state": "error", "message": str(exc), "host": ""})
                await websocket.close()
        except (WebSocketDisconnect, RuntimeError):
            pass  # panel kapandı

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        if not await _accept(websocket):
            return
        queue = miner.subscribe()
        try:
            await websocket.send_json({"type": "state", "state": miner.get_state_snapshot()})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=25.0)
                except asyncio.TimeoutError:
                    event = {"type": "ping"}
                if not panel_auth.is_authorized(websocket):  # şifre bu arada değişmiş olabilir
                    await websocket.close(code=4401)
                    return
                await websocket.send_json(event)
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            miner.unsubscribe(queue)

    return app
