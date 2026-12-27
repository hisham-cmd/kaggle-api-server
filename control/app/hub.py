# -*- coding: utf-8 -*-
"""AgentHub: يربط الوكلاء (Kaggle notebooks) بالرابط الثابت ويتولى التوجيه والفشل التلقائي.

بروتوكول WebSocket:
  notebook -> hub : hello / heartbeat / response_start / response_chunk / response_end / response_error / pong
  hub -> notebook : request / ping
"""
from __future__ import annotations

import asyncio
import base64
import json
import time
import uuid
from collections import deque

from starlette.websockets import WebSocket, WebSocketDisconnect

from .config import Settings

FIRST_RESPONSE_TIMEOUT = 900.0  # safety net only; slow non-streaming generations are legitimate


class NoAgentError(Exception):
    pass


class AgentSession:
    def __init__(self, account_key: str, ws: WebSocket):
        self.account_key = account_key
        self.ws = ws
        self.connected_at = time.time()
        self.last_seen = time.time()
        self.ready = False
        self.model = ""
        self.num_ctx: int | None = None
        self.gpu = ""
        self.session_id: int | None = None
        self.total_requests = 0
        self.inflight = 0
        self.pending: dict[str, asyncio.Queue] = {}
        self._send_lock = asyncio.Lock()
        self.closed = False

    async def send(self, payload: dict) -> None:
        text = json.dumps(payload, ensure_ascii=False)
        async with self._send_lock:
            await self.ws.send_text(text)

    def fail_pending(self, reason: str) -> None:
        for q in list(self.pending.values()):
            try:
                q.put_nowait({"type": "agent_gone", "message": reason})
            except Exception:
                pass

    def snapshot(self, now: float, stale: float | None = None) -> dict:
        alive = (not self.closed) and (stale is None or (now - self.last_seen) <= stale)
        return {
            "connected": alive,
            "ready": bool(alive and self.ready),
            "model": self.model,
            "num_ctx": self.num_ctx,
            "gpu": self.gpu,
            "session_id": self.session_id,
            "since": self.connected_at,
            "last_seen": self.last_seen,
            "inflight": self.inflight,
            "requests": self.total_requests,
        }


class AgentHub:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.sessions: dict[str, AgentSession] = {}
        self.last_agent: dict[str, dict] = {}
        self.preferred: str = "auto"
        self.sticky_active: str | None = None
        self.request_log: deque[dict] = deque(maxlen=80)
        self.events: deque[dict] = deque(maxlen=80)
        self.total_requests = 0
        self.total_failovers = 0
        self._watchdog: asyncio.Task | None = None
        self.pending_stop: set[str] = set()

    # ------------------------------------------------------------------ events
    def event(self, message: str, level: str = "info") -> None:
        self.events.appendleft({"ts": time.time(), "level": level, "message": message})

    def username(self, key: str) -> str:
        acc = self.settings.account(key)
        return acc.username if acc else key

    # ----------------------------------------------------------------- agents
    async def accept(self, ws: WebSocket, token: str) -> AgentSession | None:
        acc = self.settings.account_by_agent_token(token)
        if acc is None:
            try:
                await ws.close(code=4401, reason="invalid agent token")
            except Exception:
                pass
            return None
        await ws.accept()
        old = self.sessions.get(acc.key)
        if old is not None and old.ws is not ws:
            old.closed = True
            old.fail_pending("agent_replaced")
            try:
                await old.ws.close(code=4001, reason="replaced by new connection")
            except Exception:
                pass
        session = AgentSession(acc.key, ws)
        self.sessions[acc.key] = session
        self.event(f"وكيل [{acc.username}] اتصل بخادم التحكم", "success")
        return session

    async def request_stop(self, key: str) -> bool:
        """يرسل أمر إيقاف للوكيل المتصل؛ وإن لم يكن متصلاً يسجّل طلباً يُنفَّذ عند اتصاله."""
        session = self.sessions.get(key)
        if session is None or session.closed:
            self.pending_stop.add(key)
            return False
        try:
            await session.send({"type": "stop"})
            self.pending_stop.discard(key)
            return True
        except Exception:
            self.pending_stop.add(key)
            return False

    def clear_pending_stop(self, key: str) -> None:
        self.pending_stop.discard(key)

    async def run_session(self, session: AgentSession) -> None:
        ws = session.ws
        try:
            while True:
                raw = await ws.receive_text()
                session.last_seen = time.time()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if isinstance(msg, dict):
                    await self.handle_message(session, msg)
        except WebSocketDisconnect:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            session.fail_pending(f"agent_error: {type(e).__name__}")
        finally:
            await self._drop(session)

    async def handle_message(self, session: AgentSession, msg: dict) -> None:
        typ = msg.get("type")
        if typ == "hello":
            session.model = str(msg.get("model") or "")
            session.num_ctx = msg.get("num_ctx")
            session.gpu = str(msg.get("gpu") or "")
            if msg.get("session_id") is not None:
                try:
                    session.session_id = int(msg.get("session_id"))
                except Exception:
                    pass
            session.ready = bool(msg.get("ready", True))
            self.event(
                f"وكيل [{self.username(session.account_key)}] جاهز — النموذج {session.model or '—'}",
                "success" if session.ready else "warn",
            )
            if session.account_key in self.pending_stop:
                self.pending_stop.discard(session.account_key)
                try:
                    await session.send({"type": "stop"})
                    self.event(f"أُرسل أمر إيقاف مؤجل إلى وكيل [{self.username(session.account_key)}]", "info")
                except Exception:
                    pass
        elif typ == "heartbeat":
            prev_ready = session.ready
            if msg.get("session_id") is not None:
                try:
                    session.session_id = int(msg.get("session_id"))
                except Exception:
                    pass
            if msg.get("model"):
                session.model = str(msg.get("model") or "")
            if msg.get("num_ctx") is not None:
                session.num_ctx = msg.get("num_ctx")
            session.ready = bool(msg.get("ready"))
            if prev_ready != session.ready:
                if session.ready:
                    self.event(f"وكيل [{self.username(session.account_key)}] أصبح جاهزاً لاستقبال الطلبات", "success")
                else:
                    self.event(f"وكيل [{self.username(session.account_key)}] غير جاهز مؤقتاً", "warn")
        elif typ in ("response_start", "response_chunk", "response_end", "response_error"):
            q = session.pending.get(str(msg.get("id") or ""))
            if q is not None:
                q.put_nowait(msg)
        elif typ == "pong":
            pass

    async def _drop(self, session: AgentSession) -> None:
        current = self.sessions.get(session.account_key)
        if current is not session:
            return
        session.closed = True
        session.fail_pending("agent_disconnected")
        self.sessions.pop(session.account_key, None)
        snap = session.snapshot(time.time())
        snap["connected"] = False
        snap["ready"] = False
        snap["inflight"] = 0
        self.last_agent[session.account_key] = snap
        if self.sticky_active == session.account_key:
            self.sticky_active = None
        self.event(
            f"انقطع وكيل [{self.username(session.account_key)}] — سيتم التحويل تلقائياً للحساب الآخر عند الحاجة",
            "warn",
        )

    # --------------------------------------------------------------- selection
    def is_usable(self, session: AgentSession | None, now: float | None = None) -> bool:
        if session is None or session.closed:
            return False
        now = now if now is not None else time.time()
        return bool(session.ready and (now - session.last_seen) <= self.settings.agent_stale_seconds)

    def ready_sessions(self) -> list[AgentSession]:
        return [
            self.sessions[k]
            for k in self.account_order()
            if k in self.sessions and self.is_usable(self.sessions[k])
        ]

    def candidates(self) -> list[AgentSession]:
        ready = self.ready_sessions()
        if not ready:
            return []
        by_key = {s.account_key: s for s in ready}
        ordered: list[str] = []
        if self.preferred != "auto" and self.preferred in by_key:
            ordered = [self.preferred] + [s.account_key for s in ready if s.account_key != self.preferred]
        elif self.preferred == "auto" and self.sticky_active in by_key:
            ordered = [self.sticky_active] + [s.account_key for s in ready if s.account_key != self.sticky_active]
        else:
            ordered = [s.account_key for s in ready]
        return [by_key[k] for k in ordered]

    def active_info(self) -> dict | None:
        cands = self.candidates()
        if not cands:
            return None
        s = cands[0]
        if self.preferred == s.account_key:
            reason = "preferred"
        elif self.preferred != "auto":
            reason = "failover"
        elif self.sticky_active == s.account_key:
            reason = "sticky"
        else:
            reason = "auto"
        return {
            "account_key": s.account_key,
            "username": self.username(s.account_key),
            "model": s.model,
            "reason": reason,
        }

    # ------------------------------------------------------------------- proxy
    async def open_stream(self, method: str, path: str, headers: dict, body: bytes):
        """Returns (status, response_headers, async_body_generator). Raises NoAgentError."""
        candidates = self.candidates()
        if not candidates:
            connected = [k for k, s in self.sessions.items() if not s.closed]
            if connected:
                names = "، ".join(self.username(k) for k in connected)
                raise NoAgentError(f"الوكلاء متصلون لكنهم غير جاهزين بعد ({names})")
            raise NoAgentError("لا يوجد وكيل Notebook متصل. شغّل الخلايا حتى خلية «وكيل VPS».")

        errors: list[str] = []
        for index, session in enumerate(candidates):
            failover = index > 0 or len(errors) > 0
            req_id = uuid.uuid4().hex
            q: asyncio.Queue = asyncio.Queue()
            session.pending[req_id] = q
            session.inflight += 1
            frame = {
                "type": "request",
                "id": req_id,
                "method": method,
                "path": path,
                "headers": headers,
                "body": base64.b64encode(body).decode("ascii") if body else "",
            }
            t0 = time.time()
            try:
                await session.send(frame)
                first = await asyncio.wait_for(q.get(), timeout=FIRST_RESPONSE_TIMEOUT)
            except Exception as e:
                first = {"type": "agent_gone", "message": f"{type(e).__name__}: {e}"}

            if first.get("type") in ("agent_gone", "response_error"):
                session.pending.pop(req_id, None)
                session.inflight = max(0, session.inflight - 1)
                msg = str(first.get("message") or first.get("type"))
                errors.append(f"{self.username(session.account_key)}: {msg[:160]}")
                self.event(
                    f"فشل الطلب عبر [{self.username(session.account_key)}] ({msg[:80]}) — تجربة الوكيل التالي",
                    "warn",
                )
                if self.sticky_active == session.account_key:
                    self.sticky_active = None
                continue

            # response_start received → commit to this agent for the whole stream
            self.sticky_active = session.account_key
            session.total_requests += 1
            self.total_requests += 1
            if failover:
                self.total_failovers += 1
                self.event(
                    f"تحويل تلقائي ناجح: الطلب يُخدم الآن عبر [{self.username(session.account_key)}] بدون تغيير الرابط",
                    "success",
                )
            status = int(first.get("status") or 502)
            raw_headers = first.get("headers") or {}
            content_type = raw_headers.get("content-type") or raw_headers.get("Content-Type") or "application/json"
            resp_headers = {"content-type": content_type}

            async def stream_body(session=session, req_id=req_id, q=q, status=status,
                                  method=method, path=path, t0=t0, failover=failover):
                total = 0
                err = None
                try:
                    while True:
                        item = await q.get()
                        typ = item.get("type")
                        if typ == "response_chunk":
                            data = base64.b64decode(item.get("data") or "")
                            total += len(data)
                            yield data
                        elif typ == "response_end":
                            break
                        elif typ in ("agent_gone", "response_error"):
                            err = str(item.get("message") or typ)[:200]
                            break
                finally:
                    session.pending.pop(req_id, None)
                    session.inflight = max(0, session.inflight - 1)
                    ms = int((time.time() - t0) * 1000)
                    self.request_log.appendleft(
                        {
                            "ts": time.time(),
                            "method": method,
                            "path": path,
                            "account_key": session.account_key,
                            "username": self.username(session.account_key),
                            "status": status,
                            "ms": ms,
                            "bytes": total,
                            "failover": failover,
                            "error": err,
                        }
                    )

            return status, resp_headers, stream_body()

        raise NoAgentError("تعذر تنفيذ الطلب عبر أي وكيل — " + " | ".join(errors))

    # ---------------------------------------------------------------- watchdog
    def start_watchdog(self) -> None:
        if self._watchdog is None or self._watchdog.done():
            self._watchdog = asyncio.create_task(self._watchdog_loop(), name="agent-watchdog")

    async def _watchdog_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for session in list(self.sessions.values()):
                if session.closed:
                    continue
                if now - session.last_seen > self.settings.agent_stale_seconds:
                    session.fail_pending("heartbeat timeout")
                    await self._drop(session)
                    try:
                        await session.ws.close(code=4008, reason="heartbeat timeout")
                    except Exception:
                        pass

    async def shutdown(self) -> None:
        if self._watchdog and not self._watchdog.done():
            self._watchdog.cancel()
            try:
                await self._watchdog
            except Exception:
                pass
        for session in list(self.sessions.values()):
            session.closed = True
            session.fail_pending("server shutdown")
            try:
                await session.ws.close(code=1001, reason="server shutdown")
            except Exception:
                pass
        self.sessions.clear()

    # --------------------------------------------------------------- snapshots
    def agents_snapshot(self) -> dict[str, dict]:
        now = time.time()
        out: dict[str, dict] = {}
        for acc in self.settings.accounts:
            s = self.sessions.get(acc.key)
            if s is not None:
                out[acc.key] = s.snapshot(now, self.settings.agent_stale_seconds)
            elif acc.key in self.last_agent:
                info = dict(self.last_agent[acc.key])
                info["connected"] = False
                info["ready"] = False
                info["inflight"] = 0
                out[acc.key] = info
            else:
                out[acc.key] = {
                    "connected": False, "ready": False, "model": "", "num_ctx": None,
                    "gpu": "", "session_id": None, "since": None, "last_seen": None,
                    "inflight": 0, "requests": 0,
                }
        return out

    def account_order(self) -> list[str]:
        return [a.key for a in sorted(self.settings.accounts, key=lambda a: a.order)]
