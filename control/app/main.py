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
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .accounts import KaggleMonitor, extract_queue_position
from .config import Account, settings
from .hub import AgentHub, NoAgentError
from .pod_watchdog import PodWatchdog
from .state_sync import StateSync
from .store import read_json, write_json

STATIC_DIR = Path(__file__).resolve().parent / "static"

hub: AgentHub | None = None
pod_watchdog: PodWatchdog | None = None
monitor: KaggleMonitor | None = None
ui_state_path: Path = settings.data_dir / "ui_state.json"
state_sync: StateSync | None = None

PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
CORS_HEADERS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
    "access-control-allow-headers": "authorization, content-type, accept, x-api-key, ngrok-skip-browser-warning",
    "access-control-max-age": "86400",
}


def _hub_state_snapshot(hub: AgentHub) -> dict:
    """نسخة مستمرة للحالة في hub (أحداث، طلبات، إحصاءات، تفضيل، أوامر إيقاف معلقة)."""
    return {
        "preferred": hub.preferred,
        "sticky_active": hub.sticky_active,
        "pending_stop": sorted(hub.pending_stop),
        "totals": {
            "requests": hub.total_requests,
            "failovers": hub.total_failovers,
        },
        "events": list(hub.events),
        "request_log": list(hub.request_log),
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    global hub, pod_watchdog, monitor, ui_state_path, state_sync
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    ui_state_path = settings.data_dir / "ui_state.json"

    state_sync = StateSync(data_dir=settings.data_dir)
    restored = state_sync.restore() if state_sync.enabled else {"restored": [], "checked": 0}
    if state_sync.enabled and restored.get("restored"):
        print(f"state_sync: restored {len(restored['restored'])} files from HF dataset", flush=True)

    hub = AgentHub(settings)
    saved = read_json(ui_state_path, {}) or {}
    pref = saved.get("preferred") or settings.default_policy or "auto"
    if pref != "auto" and settings.account(pref) is None:
        pref = "auto"
    hub.preferred = pref

    # استعادة حالة الـhub المحفوظة (أحداث/طلبات/إجماليات/طلب إيقاف معلق) إن وُجدت
    try:
        hs = read_json(settings.data_dir / "hub_state.json", {}) or {}
        if isinstance(hs, dict):
            if isinstance(hs.get("events"), list):
                for _e in reversed(hs["events"]):
                    hub.events.appendleft(_e)
            if isinstance(hs.get("request_log"), list):
                for _r in reversed(hs["request_log"]):
                    hub.request_log.appendleft(_r)
            totals = hs.get("totals") or {}
            if isinstance(totals, dict):
                hub.total_requests = int(totals.get("requests") or 0)
                hub.total_failovers = int(totals.get("failovers") or 0)
            if hs.get("sticky_active") and settings.account(str(hs["sticky_active"])) is not None:
                hub.sticky_active = str(hs["sticky_active"])
            if isinstance(hs.get("pending_stop"), list):
                hub.pending_stop.update(str(x) for x in hs["pending_stop"])
            if hs.get("preferred") and settings.account(str(hs["preferred"])) is not None:
                hub.preferred = str(hs["preferred"])
    except Exception:
        pass

    monitor = KaggleMonitor(
        settings.accounts,
        settings.kaggle_poll_seconds,
        data_dir=settings.data_dir,
        state_sync=state_sync,
    )
    app.state.hub = hub
    app.state.monitor = monitor

    hub.event("تم تشغيل خادم التحكم", "success")
    monitor.start()
    hub.start_watchdog()
    pod_watchdog = PodWatchdog(settings, hub)
    pod_watchdog.start()
    hub_task = None
    if state_sync is not None and state_sync.enabled:
        state_sync.start()
        hub_state_path = settings.data_dir / "hub_state.json"
        last_sig = None

        async def _hub_persist_loop() -> None:
            nonlocal last_sig
            while True:
                await asyncio.sleep(5.0)
                snap = _hub_state_snapshot(hub)
                sig = json.dumps(snap, ensure_ascii=False, sort_keys=True)
                if sig != last_sig:
                    last_sig = sig
                    write_json(hub_state_path, snap)
                    state_sync.notify("hub_state.json")

        hub_task = asyncio.create_task(_hub_persist_loop())
    if restored.get("restored"):
        hub.event(f"استعادة الحالة من الـ backup: {len(restored['restored'])} ملفات", "info")
    try:
        yield
    finally:
        if hub_task is not None:
            hub_task.cancel()
            try:
                await hub_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        if monitor is not None:
            monitor.stop()
            await monitor.aclose()
        if state_sync is not None:
            await state_sync.aclose()
        if pod_watchdog is not None:
            await pod_watchdog.stop()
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

NOTEBOOK_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)


KAGGLE_PULL_URL = "https://www.kaggle.com/api/v1/kernels/pull"
KAGGLE_SAVE_URL = "https://api.kaggle.com/v1/kernels.KernelsApiService/SaveKernel"
KAGGLE_STATUS_URL = "https://www.kaggle.com/api/v1/kernels/status"
ACTIVE_KAGGLE_STATUSES = {"queued", "running", "cancelrequested"}
STATUS_LABEL_AR = {
    "queued": "في الانتظار",
    "running": "قيد التشغيل",
    "cancelrequested": "إلغاء قيد التنفيذ",
    "queuedstale": "عالقة في الطابور",
}
_ACCOUNT_LOCKS: dict[str, asyncio.Lock] = {}


def _account_lock(key: str) -> asyncio.Lock:
    lock = _ACCOUNT_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _ACCOUNT_LOCKS[key] = lock
    return lock


async def fetch_kaggle_status(account: Account) -> str:
    """حالة الجلسة النشطة الحقيقية للحساب (بأي إصدار) — وليس فقط حالة آخر إصدار محفوظ."""
    if not account.token or not account.slug:
        return ""
    if monitor is not None:
        try:
            scan = await monitor.scan_active(account, force=True)
            effective = str(scan.get("effective_status") or "").strip().lower()
            if effective and not effective.startswith("__"):
                return effective
        except Exception:
            pass
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(
                KAGGLE_STATUS_URL,
                params={"userName": account.username, "kernelSlug": account.slug},
                headers={
                    "Authorization": f"Bearer {account.token}",
                    "User-Agent": NOTEBOOK_UA,
                    "Accept": "application/json",
                },
            )
            if r.status_code == 200:
                raw_st = str((r.json() or {}).get("status") or "").strip().lower()
                return raw_st.replace("_", "").replace(" ", "").replace("-", "")
    except Exception:
        pass
    return ""


async def stop_account_sessions(account: Account, wait_seconds: float = 60.0) -> tuple[bool, str]:
    """إيقاف جلسة الحساب: أمر stop للوكيل (ينهي حلقة البقاء) ثم انتظار خروج الجلسة من Kaggle."""
    status0 = await fetch_kaggle_status(account)
    agent = hub.sessions.get(account.key) if hub is not None else None
    if status0 == "queuedstale" and agent is None:
        hub.clear_pending_stop(account.key) if hub is not None else None
        return False, (
            "الجلسة الوحيدة في Kaggle عالقة في الطابور منذ أكثر من 24 ساعة ولا يمكن إلغاؤها عبر API — "
            "أوقفها من صفحة Kaggle (Active Events ← Stop) أو شغّل نسخة جديدة من زر «تشغيل الكل»"
        )
    if status0 not in ACTIVE_KAGGLE_STATUSES and agent is None:
        hub.clear_pending_stop(account.key) if hub is not None else None
        return False, "لا توجد جلسة نشطة لهذا الحساب"
    sent = await hub.request_stop(account.key) if hub is not None else False
    if not sent:
        return True, (
            "لا يوجد وكيل متصل الآن (الجلسة في الانتظار أو قيد الإقلاع) — سُجّل طلب الإيقاف "
            "وسيتم إنهاء الجلسة تلقائياً فور اتصالها بخادم التحكم"
        )
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        await asyncio.sleep(2.0)
        status = await fetch_kaggle_status(account)
        still_connected = hub is not None and account.key in hub.sessions
        if status not in ACTIVE_KAGGLE_STATUSES and not still_connected:
            break
    status = await fetch_kaggle_status(account)
    still_connected = hub is not None and account.key in hub.sessions
    if status not in ACTIVE_KAGGLE_STATUSES and not still_connected:
        return True, "تم إيقاف الجلسة وإنهاء تشغيل الـ Notebook"
    if still_connected:
        detail = "الوكيل ما زال متصلاً"
    else:
        detail = f"الجلسة ما زالت «{STATUS_LABEL_AR.get(status, status or 'نشطة')}»"
    return False, (
        f"أُرسل أمر الإيقاف لكن {detail} — قد تكون نسخة قديمة من الدفتر لا تدعم الإيقاف؛ "
        "أوقف الجلسة من صفحة Kaggle (Active Events ← زر Stop)"
    )


def _kaggle_error(resp: httpx.Response) -> str:
    try:
        body = resp.json() or {}
    except Exception:
        return ""
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or "").strip()
    if isinstance(err, str):
        return err.strip()
    return str(body.get("message") or "").strip()


def _notebook_text(source: str) -> str:
    """تجهيز نص الدفتر للنشر: تنظيف المخرجات ودمج الأسطر (مثل kaggle kernels push)."""
    try:
        nb = json.loads(source)
    except Exception:
        return source
    if not isinstance(nb, dict) or not isinstance(nb.get("cells"), list):
        return source
    for cell in nb["cells"]:
        if not isinstance(cell, dict):
            continue
        if cell.get("cell_type") == "code" and "outputs" in cell:
            cell["outputs"] = []
        if isinstance(cell.get("source"), list):
            cell["source"] = "".join(cell["source"])
    return json.dumps(nb)


async def run_all_via_api(account: Account) -> tuple[bool, str]:
    lock = _account_lock(account.key)
    async with lock:
        return await _run_all_locked(account)


async def _run_all_locked(account: Account) -> tuple[bool, str]:
    """تشغيل الـ Notebook كاملاً (Save & Run All) عبر Kaggle API — دون أي متصفح.

    نقرأ نسخة الـ notebook الحالية من Kaggle ثم نعيد حفظها وتشغيلها بنوع
    SAVE_AND_RUN_ALL؛ لأن CreateKernelSession ينشئ جلسة تفاعلية فقط ولا ينفّذ الخلايا.
    """
    current_status = await fetch_kaggle_status(account)
    agent_live = hub is not None and account.key in hub.sessions
    if current_status in ACTIVE_KAGGLE_STATUSES or agent_live:
        if not agent_live:
            label = STATUS_LABEL_AR.get(current_status, current_status or "نشطة")
            return False, (
                f"توجد جلسة سابقة «{label}» لهذا الحساب — لن يُنشأ تشغيل جديد قبل انتهائها. "
                "طابور Kaggle لا يمكن إلغاؤه عبر API؛ استخدم زر الإيقاف عند بدء الجلسة أو أوقفها من Kaggle"
            )
        stopped_ok, stop_msg = await stop_account_sessions(account, wait_seconds=60.0)
        if not stopped_ok:
            return False, stop_msg
    if hub is not None:
        hub.clear_pending_stop(account.key)
    if not account.token:
        return False, "لا يوجد token للمفتاح — لا يمكن تشغيل الـ notebook عبر API"
    if not account.slug:
        return False, "لا يوجد slug للـ notebook"
    slug = f"{account.username}/{account.slug}"
    headers = {
        "Authorization": f"Bearer {account.token}",
        "User-Agent": NOTEBOOK_UA,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            pulled = await client.get(
                KAGGLE_PULL_URL,
                params={"userName": account.username, "kernelSlug": account.slug},
                headers=headers,
            )
            if pulled.status_code != 200:
                detail = _kaggle_error(pulled)
                msg = f"تعذر قراءة الـ notebook من Kaggle (HTTP {pulled.status_code})"
                if detail:
                    msg += f" — {detail[:160]}"
                return False, msg
            try:
                data = pulled.json() or {}
                md = data.get("metadata") or {}
                source = str((data.get("blob") or {}).get("source") or "")
            except Exception:
                md, source = {}, ""
            if not source.strip():
                return False, "نسخة الـ notebook على Kaggle فارغة — تعذر تشغيلها"

            payload = {
                "slug": slug,
                "newTitle": str(md.get("title") or account.slug),
                "text": _notebook_text(source),
                "language": str(md.get("language") or "python"),
                "kernelType": str(md.get("kernelType") or "notebook"),
                "kernelExecutionType": "SAVE_AND_RUN_ALL",
            }
            for key in ("isPrivate", "enableGpu", "enableTpu", "enableInternet"):
                if isinstance(md.get(key), bool):
                    payload[key] = md[key]
            shape = str(md.get("machineShape") or "").strip()
            payload["machineShape"] = (
                shape if shape and shape.lower() not in ("none", "null") else "NvidiaTeslaT4"
            )
            for key in ("isPrivate", "enableGpu", "enableInternet"):
                if not isinstance(payload.get(key), bool):
                    payload[key] = True
            for key in (
                "datasetDataSources",
                "kernelDataSources",
                "competitionDataSources",
                "modelDataSources",
                "categoryIds",
            ):
                val = md.get(key)
                if isinstance(val, list) and val:
                    payload[key] = val

            resp = await client.post(KAGGLE_SAVE_URL, json=payload, headers=headers)
    except Exception as e:
        return False, f"تعذر الاتصال بـ Kaggle API: {str(e)[:120]}"

    if resp.status_code != 200:
        detail = _kaggle_error(resp)
        if resp.status_code == 409:
            return False, "توجد جلسة قيد التشغيل بالفعل لهذا الـ notebook — أعد المحاولة بعد انتهائها"
        msg = f"فشل تشغيل الـ notebook عبر API (HTTP {resp.status_code})"
        if detail:
            msg += f" — {detail[:160]}"
        return False, msg
    queue_pos = extract_queue_position(resp.text)
    queue_note = ""
    if queue_pos is not None:
        if monitor is not None:
            monitor.set_queue_position(account.key, queue_pos)
        queue_note = f" — في طابور Kaggle (الترتيب #{queue_pos})"
    try:
        saved = resp.json() or {}
    except Exception:
        saved = {}
    if saved.get("error"):
        return False, f"فشل تشغيل الـ notebook عبر API — {str(saved.get('error'))[:160]}"
    ver = saved.get("versionNumber")
    if monitor is not None:
        ver_label = None
        try:
            if ver is not None:
                ver_label = f"v{int(ver)}"
        except (TypeError, ValueError):
            ver_label = None
        monitor.mark_submitted(account.key, ver_label, queue_pos)
    suffix = f" (الإصدار {ver})" if ver else ""
    return True, f"تم بدء تشغيل الـ notebook عبر Kaggle API{suffix}{queue_note} — تابع الحالة في بطاقة الحساب"


# --------------------------------------------------------------- static / UI
@app.get("/")
async def index():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    token = settings.dashboard_token or ""
    html = html.replace("@@DASHBOARD_TOKEN@@", token)
    return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-store"})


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
                "is_active": bool(active and active["account_key"] == acc.key),
                "is_preferred": hub.preferred == acc.key,
                "stop_pending": bool(hub is not None and acc.key in hub.pending_stop),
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
        "state_sync": (state_sync.status if state_sync is not None else None),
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
    if state_sync is not None and state_sync.enabled:
        state_sync.notify("ui_state.json")
    label = "تلقائي" if policy == "auto" else policy
    hub.event(f"تم تغيير سياسة التوجيه إلى: {label}", "info")
    return {"ok": True, "policy": policy}


@app.post("/api/refresh", dependencies=[Depends(require_dashboard)])
async def api_refresh():
    await monitor.poll_once()
    return {"ok": True}


@app.post("/api/accounts/{key}/run_all", dependencies=[Depends(require_dashboard)])
async def api_run_all(key: str):
    acc = _require_account(key)
    ok, message = await run_all_via_api(acc)
    if hub is not None:
        hub.event(f"Run All [{acc.username}]: {message}", "success" if ok else "warn")
    return {"ok": bool(ok), "message": message}


@app.post("/api/accounts/{key}/stop", dependencies=[Depends(require_dashboard)])
async def api_stop(key: str):
    acc = _require_account(key)
    async with _account_lock(acc.key):
        ok, message = await stop_account_sessions(acc)
    if hub is not None:
        hub.event(f"إيقاف [{acc.username}]: {message}", "success" if ok else "warn")
    if monitor is not None:
        try:
            await monitor.poll_once()
        except Exception:
            pass
    return {"ok": bool(ok), "message": message}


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
