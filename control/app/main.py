# -*- coding: utf-8 -*-
"""Kaggle Control server.

- /v1/*          : OpenAI-compatible proxy behind ONE fixed public URL (ngrok on the VPS)
- /agent/ws      : outbound WebSocket from Kaggle notebooks (fixed-URL relay + failover)
- /api/*         : dashboard API (protected by DASHBOARD_TOKEN)
- /              : dark dashboard UI
"""
from __future__ import annotations

import asyncio
import hmac
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .accounts import KaggleMonitor
from .browser import KeeperManager
from .config import settings
from .hub import AgentHub, NoAgentError
from .store import read_json, write_json

STATIC_DIR = Path(__file__).resolve().parent / "static"

hub: AgentHub | None = None
monitor: KaggleMonitor | None = None
keepers: KeeperManager | None = None
ui_state_path: Path = settings.data_dir / "ui_state.json"

PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
CORS_HEADERS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "access-control-allow-headers": "authorization, content-type, accept, x-api-key, ngrok-skip-browser-warning",
    "access-control-max-age": "86400",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global hub, monitor, keepers, ui_state_path
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    ui_state_path = settings.data_dir / "ui_state.json"

    hub = AgentHub(settings)
    saved = read_json(ui_state_path, {}) or {}
    pref = saved.get("preferred") or settings.default_policy or "auto"
    if pref != "auto" and settings.account(pref) is None:
        pref = "auto"
    hub.preferred = pref

    monitor = KaggleMonitor(settings.accounts, settings.kaggle_poll_seconds)
    keepers = KeeperManager(settings, hub)
    app.state.hub = hub
    app.state.monitor = monitor
    app.state.keepers = keepers

    hub.event("تم تشغيل خادم التحكم", "success")
    monitor.start()
    hub.start_watchdog()
    keepers.start_all_if_autostart()
    try:
        yield
    finally:
        if keepers is not None:
            await keepers.shutdown()
        if monitor is not None:
            monitor.stop()
            await monitor.aclose()
        if hub is not None:
            await hub.shutdown()


app = FastAPI(title="Kaggle Control", version="2.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ------------------------------------------------------------------ helpers
def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-dashboard-token", "").strip()


def require_dashboard(request: Request) -> None:
    token = _bearer(request)
    if not settings.dashboard_token or not hmac.compare_digest(token, settings.dashboard_token):
        raise HTTPException(status_code=401, detail="dashboard token required")


def _proxy_authorized(request: Request) -> bool:
    if not settings.api_key:
        return False
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), settings.api_key):
        return True
    if hmac.compare_digest(request.headers.get("x-api-key", ""), settings.api_key):
        return True
    return False


def _require_account(key: str):
    acc = settings.account(key)
    if acc is None:
        raise HTTPException(status_code=404, detail="account not found")
    return acc


# --------------------------------------------------------------- static / UI
@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/health")
async def health():
    ready = len(hub.ready_sessions()) if hub else 0
    return {
        "ok": True,
        "service": "kaggle-control",
        "time": time.time(),
        "ready_agents": ready,
        "accounts": len(settings.accounts),
    }


# ------------------------------------------------------------------ auth API
@app.post("/api/auth")
async def api_auth(request: Request):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    token = str((payload or {}).get("token") or "").strip()
    if not settings.dashboard_token or not hmac.compare_digest(token, settings.dashboard_token):
        raise HTTPException(status_code=401, detail="رمز الدخول غير صحيح")
    return {"ok": True}


# --------------------------------------------------------------- dashboard API
@app.get("/api/state", dependencies=[Depends(require_dashboard)])
async def api_state():
    agents = hub.agents_snapshot()
    kg = monitor.snapshot()
    keeper_snaps = keepers.snapshot()
    active = hub.active_info()
    accounts = []
    for acc in sorted(settings.accounts, key=lambda a: a.order):
        accounts.append(
            {
                "key": acc.key,
                "username": acc.username,
                "slug": acc.slug,
                "notebook_url": acc.notebook_url,
                "kaggle": kg.get(acc.key, {}),
                "agent": agents.get(acc.key, {}),
                "keeper": keeper_snaps.get(acc.key, {}),
                "is_active": bool(active and active["account_key"] == acc.key),
                "is_preferred": hub.preferred == acc.key,
            }
        )
    return {
        "now": time.time(),
        "public_url": settings.public_url,
        "api_base_url": settings.public_url + "/v1",
        "policy": hub.preferred,
        "active": active,
        "accounts": accounts,
        "request_log": list(hub.request_log),
        "events": list(hub.events),
        "totals": {
            "requests": hub.total_requests,
            "failovers": hub.total_failovers,
            "ready_agents": len(hub.ready_sessions()),
        },
    }


@app.post("/api/policy", dependencies=[Depends(require_dashboard)])
async def api_policy(request: Request):
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    policy = str((payload or {}).get("policy") or "auto").strip()
    if policy != "auto" and settings.account(policy) is None:
        raise HTTPException(status_code=400, detail="حساب غير معروف")
    hub.preferred = policy
    hub.sticky_active = None
    write_json(ui_state_path, {"preferred": policy})
    label = "تلقائي" if policy == "auto" else policy
    hub.event(f"تم تغيير سياسة التوجيه إلى: {label}", "info")
    return {"ok": True, "policy": policy}


@app.post("/api/refresh", dependencies=[Depends(require_dashboard)])
async def api_refresh():
    await monitor.poll_once()
    return {"ok": True}


@app.post("/api/accounts/{key}/keeper", dependencies=[Depends(require_dashboard)])
async def api_keeper(key: str, request: Request):
    _require_account(key)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    action = str((payload or {}).get("action") or "")
    if action == "start":
        ok, message = keepers.start(key)
    elif action == "stop":
        ok, message = await keepers.stop(key)
    elif action == "run_all":
        ok, message = await keepers.run_all(key)
    elif action == "reload":
        ok, message = await keepers.reload(key)
    else:
        raise HTTPException(status_code=400, detail="إجراء غير معروف")
    return {"ok": bool(ok), "message": message}


@app.post("/api/accounts/{key}/cookies", dependencies=[Depends(require_dashboard)])
async def api_cookies(key: str, request: Request):
    _require_account(key)
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    cookie = str((payload or {}).get("cookie") or "")
    keepers.set_cookie(key, cookie)
    return {"ok": True, "message": "تم حفظ كوكيز الدخول" if cookie.strip() else "تم حذف كوكيز الدخول"}


@app.get("/api/accounts/{key}/screenshot", dependencies=[Depends(require_dashboard)])
async def api_screenshot(key: str):
    _require_account(key)
    path = keepers.screenshot_path(key)
    if path is None:
        raise HTTPException(status_code=404, detail="لا توجد لقطة شاشة بعد")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/accounts/{key}/agent-config", dependencies=[Depends(require_dashboard)])
async def api_agent_config(key: str):
    acc = _require_account(key)
    return {
        "account": acc.username,
        "ws_url": settings.agent_ws_url,
        "token": acc.agent_token,
        "secret_name": "AGENT_TOKEN",
        "notebook_url": acc.notebook_url,
    }


# ------------------------------------------------------------- agent websocket
@app.websocket("/agent/ws")
async def agent_ws(websocket: WebSocket, token: str = Query(default="")):
    if hub is None:
        await websocket.close(code=1011)
        return
    session = await hub.accept(websocket, token)
    if session is None:
        return
    await hub.run_session(session)


# ------------------------------------------------------------- fixed-URL proxy
@app.api_route("/v1", methods=PROXY_METHODS)
@app.api_route("/v1/{subpath:path}", methods=PROXY_METHODS)
async def proxy_v1(request: Request, subpath: str = ""):
    if request.method == "OPTIONS":
        return Response(status_code=204, headers=CORS_HEADERS)
    if not _proxy_authorized(request):
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "message": "Invalid or missing API key. Send header: Authorization: Bearer <key>",
                    "type": "auth_error",
                    "code": 401,
                }
            },
            headers=CORS_HEADERS,
        )
    if hub is None:
        return JSONResponse(status_code=503, content={"error": {"message": "server starting", "type": "service_unavailable"}}, headers=CORS_HEADERS)

    body = await request.body()
    path = "/v1" + (("/" + subpath) if subpath else "")
    if request.url.query:
        path += "?" + request.url.query
    headers = {}
    for name in ("content-type", "accept"):
        v = request.headers.get(name)
        if v:
            headers[name] = v

    try:
        status, resp_headers, stream = await hub.open_stream(request.method, path, headers, body)
    except NoAgentError as e:
        return JSONResponse(
            status_code=503,
            content={"error": {"message": str(e), "type": "service_unavailable", "code": 503}},
            headers=CORS_HEADERS,
        )

    merged = dict(CORS_HEADERS)
    merged.update(resp_headers)
    merged["cache-control"] = "no-cache"
    return StreamingResponse(stream, status_code=status, headers=merged)
