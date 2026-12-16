from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from .. import APP_NAME, __version__
from ..engine import MinerEngine
from ..env_config import RuntimeEnv
from ..providers import AuthRequiredError, ChallengeRequiredError, ProviderError
from .auth import SESSION_COOKIE_NAME, TOKEN_TTL_SECONDS, PanelAuth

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
}


class TokenLoginRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    token: str = ""
    cookie_header: str = ""
    device_id: str | None = None
    cookies: list[dict[str, Any]] | None = None


class PanelLoginRequest(BaseModel):
    password: str = ""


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


class BrowserImportRequest(BaseModel):
    browser: str = "auto"


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AuthRequiredError):
        return HTTPException(status_code=401, detail=str(exc))
    if isinstance(exc, ChallengeRequiredError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, ProviderError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def create_app(engine: MinerEngine | None = None, runtime_env: RuntimeEnv | None = None) -> FastAPI:
    env = runtime_env or (engine.runtime_env if engine is not None else RuntimeEnv())
    miner = engine or MinerEngine(runtime_env=env)
    panel_auth = PanelAuth(env.web_password, env.session_secret, miner.store.data_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if env.is_remote_exposed and not panel_auth.enabled:
            miner.log(
                "WARNING",
                "system",
                "UYARI: Sunucu yerel ağa açık (SDM_HOST="
                f"{env.host}) ancak SDM_WEB_PASSWORD ayarlı değil! .env dosyasına şifre eklemeniz önerilir.",
            )
        await miner.startup()
        try:
            yield
        finally:
            await miner.shutdown()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)
    app.state.engine = miner
    app.state.panel_auth = panel_auth

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next: Any):
        path = request.url.path
        if request.method != "OPTIONS" and path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
            if not panel_auth.is_request_authorized(request):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Panel şifresi gerekiyor.", "panel_auth_required": True},
                )
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(chrome-extension|moz-extension|extension)://.*$|^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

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
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "app": APP_NAME,
            "version": __version__,
            "auth_required": panel_auth.enabled,
        }

    @app.get("/api/panel-auth/status")
    async def panel_auth_status(request: Request) -> dict[str, Any]:
        return {
            "enabled": panel_auth.enabled,
            "authenticated": panel_auth.is_request_authorized(request),
        }

    @app.post("/api/panel-auth/login")
    async def panel_auth_login(req: PanelLoginRequest, response: Response) -> dict[str, Any]:
        if not panel_auth.enabled:
            return {"ok": True, "token": ""}
        if not panel_auth.verify_password(req.password):
            raise HTTPException(status_code=401, detail="Hatalı panel şifresi.")
        token = panel_auth.issue_token()
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=TOKEN_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return {"ok": True, "token": token}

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
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    @app.post("/api/stats/reset")
    async def reset_stats() -> dict[str, Any]:
        miner.bandwidth.reset()
        miner.store.save_stats({})
        miner._schedule_state_broadcast()
        return {"ok": True}

    @app.post("/api/notifications/test")
    async def test_notification() -> dict[str, Any]:
        ok, err = await miner._send_notification(
            title="Test Bildirimi — streamdropminer",
            message="Masaüstü, Discord webhook ve/veya Telegram bildirimleri çalışıyor.",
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

    @app.post("/api/miner/{platform}/refresh")
    async def refresh_platform(platform: str) -> dict[str, Any]:
        try:
            campaigns = await miner.refresh_campaigns(platform)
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

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        if not panel_auth.is_ws_authorized(websocket):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        queue = miner.subscribe()
        try:
            await websocket.send_json({"type": "state", "state": miner.get_state_snapshot()})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=25.0)
                    await websocket.send_json(event)
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "ping"})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            miner.unsubscribe(queue)

    return app
