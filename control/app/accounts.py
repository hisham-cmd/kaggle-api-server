# -*- coding: utf-8 -*-
"""Kaggle API monitor: حالة آخر تشغيل + حصة GPU الأسبوعية + وقت الانتظار المقدر لكل حساب."""
from __future__ import annotations

import asyncio
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from .config import Account
from .store import read_json, write_json

KAGGLE_API = "https://www.kaggle.com/api/v1"
DEFAULT_QUEUE_WAIT_SECONDS = 45 * 60  # تقدير أولي حتى تتوفر قياسات حقيقية من الجلسات السابقة
SESSION_LIMIT_SECONDS = 12 * 3600      # حد جلسة Kaggle الواحدة
QUOTA_CACHE_SECONDS = 40.0
QUEUE_HISTORY_LIMIT = 20


def _duration_seconds(value) -> float | None:
    """يحوّل مدة Kaggle (protobuf JSON: {seconds, nanos}) إلى ثوانٍ."""
    if isinstance(value, dict):
        try:
            return float(value.get("seconds") or 0) + float(value.get("nanos") or 0) / 1e9
        except (TypeError, ValueError):
            return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return float(value.rstrip("s"))
        except ValueError:
            return None
    return None


@dataclass
class AccountStatus:
    key: str
    username: str
    kernel_status: str = ""
    failure_message: str = ""
    last_run_time: str | None = None
    title: str = ""
    checked_at: float | None = None
    error: str | None = None

    # ---- حصة GPU المجانية الأسبوعية ----
    gpu_used_seconds: float | None = None
    gpu_reserved_seconds: float | None = None
    gpu_total_seconds: float | None = None
    gpu_remaining_seconds: float | None = None
    quota_refresh_time: str | None = None
    quota_checked_at: float | None = None
    quota_error: str | None = None

    # ---- الطابور والجلسة ----
    queue_since: float | None = None
    run_since: float | None = None
    queue_elapsed_seconds: float | None = None
    queue_est_wait_seconds: float | None = None
    queue_est_remaining_seconds: float | None = None
    queue_samples: int = 0
    queue_last_wait_seconds: float | None = None
    run_elapsed_seconds: float | None = None
    run_remaining_seconds: float | None = None
    session_limit_seconds: int = SESSION_LIMIT_SECONDS

    def as_dict(self) -> dict:
        return asdict(self)


class KaggleMonitor:
    """Polls the Kaggle API for each configured account (token stays server-side)."""

    def __init__(self, accounts: list[Account], interval: int = 20, data_dir: Path | None = None):
        self.accounts = accounts
        self.interval = max(8, int(interval))
        self.status: dict[str, AccountStatus] = {
            a.key: AccountStatus(key=a.key, username=a.username) for a in accounts
        }
        self.data_dir = Path(data_dir) if data_dir else None
        self._task: asyncio.Task | None = None
        self._client: httpx.AsyncClient | None = None
        self._poll_lock = asyncio.Lock()
        self._quota_cache: dict[str, tuple[float, dict]] = {}
        self.queue_history: dict[str, list[float]] = {}
        self.tracking: dict[str, dict] = {}
        self._load_persisted()

    # ------------------------------------------------------------ persistence
    @property
    def _history_path(self) -> Path | None:
        return self.data_dir / "queue_history.json" if self.data_dir else None

    @property
    def _tracking_path(self) -> Path | None:
        return self.data_dir / "session_tracking.json" if self.data_dir else None

    def _load_persisted(self) -> None:
        if self._history_path is not None:
            raw = read_json(self._history_path, {})
            if isinstance(raw, dict):
                for key, values in raw.items():
                    if isinstance(values, list):
                        clean = []
                        for v in values:
                            try:
                                fv = float(v)
                            except (TypeError, ValueError):
                                continue
                            if 0 < fv < 6 * 3600:
                                clean.append(fv)
                        self.queue_history[str(key)] = clean[-QUEUE_HISTORY_LIMIT:]
        if self._tracking_path is not None:
            raw = read_json(self._tracking_path, {})
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if isinstance(value, dict):
                        self.tracking[str(key)] = {
                            "status": str(value.get("status") or ""),
                            "queue_since": value.get("queue_since"),
                            "run_since": value.get("run_since"),
                        }

    def _save_history(self) -> None:
        if self._history_path is not None:
            try:
                write_json(self._history_path, self.queue_history)
            except Exception:
                pass

    def _save_tracking(self) -> None:
        if self._tracking_path is not None:
            try:
                write_json(self._tracking_path, self.tracking)
            except Exception:
                pass

    # ------------------------------------------------------------------ HTTP
    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0),
                follow_redirects=True,
                headers={"Accept": "application/json", "User-Agent": "kaggle-control/2.0"},
            )
        return self._client

    async def _fetch_quota(self, client: httpx.AsyncClient, acc: Account, now: float) -> dict:
        cached = self._quota_cache.get(acc.key)
        if cached and now - cached[0] < QUOTA_CACHE_SECONDS:
            return cached[1]
        headers = {"Authorization": f"Bearer {acc.token}"}
        result: dict
        try:
            r = await client.get(f"{KAGGLE_API}/kernels/quota", headers=headers)
            if r.status_code == 200:
                data = r.json() or {}
                gpu = data.get("gpuQuota") or {}
                used = _duration_seconds(gpu.get("timeUsed"))
                reserved = _duration_seconds(gpu.get("timeReserved")) or 0.0
                total = _duration_seconds(gpu.get("totalTimeAllowed"))
                remaining = None
                if total is not None and used is not None:
                    remaining = max(0.0, total - used - reserved)
                result = {
                    "gpu_used_seconds": used,
                    "gpu_reserved_seconds": reserved,
                    "gpu_total_seconds": total,
                    "gpu_remaining_seconds": remaining,
                    "quota_refresh_time": data.get("quotaRefreshTime"),
                    "quota_checked_at": time.time(),
                    "quota_error": None,
                }
            else:
                result = {"quota_error": f"Kaggle quota HTTP {r.status_code}"}
        except Exception as e:
            result = {"quota_error": f"{type(e).__name__}: {str(e)[:120]}"}
        self._quota_cache[acc.key] = (now, result)
        return result

    async def _fetch_account(self, client: httpx.AsyncClient, acc: Account) -> AccountStatus:
        previous = self.status.get(acc.key)
        new = AccountStatus(key=acc.key, username=acc.username, checked_at=time.time())
        headers = {"Authorization": f"Bearer {acc.token}"}
        try:
            r = await client.get(
                f"{KAGGLE_API}/kernels/status",
                params={"userName": acc.username, "kernelSlug": acc.slug},
                headers=headers,
            )
            if r.status_code == 200:
                try:
                    data = r.json()
                except Exception:
                    data = {}
                new.kernel_status = str(data.get("status") or "unknown")
                new.failure_message = str(data.get("failureMessage") or "")
            elif r.status_code in (401, 403):
                new.kernel_status = "auth_error"
                new.error = f"Kaggle رفض المفتاح (HTTP {r.status_code})"
            elif r.status_code == 404:
                new.kernel_status = "not_found"
                new.error = "لم يتم العثور على هذا الـ notebook لهذا الحساب"
            else:
                new.kernel_status = previous.kernel_status if previous else "unknown"
                new.error = f"Kaggle API HTTP {r.status_code}"
        except Exception as e:  # network / timeout
            old = previous or AccountStatus(key=acc.key, username=acc.username)
            old.checked_at = time.time()
            old.error = f"{type(e).__name__}: {str(e)[:160]}"
            return old

        # Best effort: last run time + title from the kernels list.
        if new.kernel_status not in ("auth_error",):
            try:
                lr = await client.get(
                    f"{KAGGLE_API}/kernels/list",
                    params={"user": acc.username, "page": 1},
                    headers=headers,
                )
                if lr.status_code == 200:
                    items = lr.json()
                    if isinstance(items, list):
                        ref = f"{acc.username}/{acc.slug}"
                        for it in items:
                            if isinstance(it, dict) and it.get("ref") == ref:
                                new.last_run_time = it.get("lastRunTime")
                                new.title = it.get("title") or ""
                                break
            except Exception:
                pass

        # حصة GPU المجانية الأسبوعية (مع الاحتفاظ بآخر قيمة ناجحة عند فشل القراءة).
        quota = await self._fetch_quota(client, acc, time.time())
        if quota.get("quota_error") and quota.get("gpu_total_seconds") is None:
            if previous is not None:
                new.gpu_used_seconds = previous.gpu_used_seconds
                new.gpu_reserved_seconds = previous.gpu_reserved_seconds
                new.gpu_total_seconds = previous.gpu_total_seconds
                new.gpu_remaining_seconds = previous.gpu_remaining_seconds
                new.quota_refresh_time = previous.quota_refresh_time
                new.quota_checked_at = previous.quota_checked_at
            new.quota_error = quota.get("quota_error")
        else:
            for field_name in (
                "gpu_used_seconds",
                "gpu_reserved_seconds",
                "gpu_total_seconds",
                "gpu_remaining_seconds",
                "quota_refresh_time",
                "quota_checked_at",
            ):
                setattr(new, field_name, quota.get(field_name))
            new.quota_error = None
        return new

    # --------------------------------------------------------------- timing
    def _apply_timing(self, key: str, st: AccountStatus) -> None:
        now = time.time()
        prev = self.tracking.get(key) or {}
        status = (st.kernel_status or "").lower()
        prev_status = str(prev.get("status") or "").lower()
        tr = {
            "status": status,
            "queue_since": prev.get("queue_since"),
            "run_since": prev.get("run_since"),
        }
        changed = status != prev_status
        if status == "queued":
            if prev_status != "queued" or not tr.get("queue_since"):
                tr["queue_since"] = now
                tr["run_since"] = None
                changed = True
        elif status == "running":
            if prev_status == "queued" and tr.get("queue_since"):
                wait = now - float(tr["queue_since"])
                if 0 < wait < 6 * 3600:
                    hist = self.queue_history.setdefault(key, [])
                    hist.append(round(wait, 1))
                    self.queue_history[key] = hist[-QUEUE_HISTORY_LIMIT:]
                    self._save_history()
            if prev_status != "running" or not tr.get("run_since"):
                tr["run_since"] = now
                changed = True
            tr["queue_since"] = None
        elif status in ("complete", "error", "cancelacknowledged", "cancelrequested", "newscript", "new_script"):
            if tr.get("queue_since") is not None or tr.get("run_since") is not None:
                tr["queue_since"] = None
                tr["run_since"] = None
                changed = True
        self.tracking[key] = tr
        if changed:
            self._save_tracking()

        hist = self.queue_history.get(key) or []
        est = float(statistics.median(hist)) if hist else float(DEFAULT_QUEUE_WAIT_SECONDS)
        st.queue_samples = len(hist)
        st.queue_last_wait_seconds = hist[-1] if hist else None
        st.queue_est_wait_seconds = est
        st.queue_since = tr.get("queue_since")
        st.run_since = tr.get("run_since")
        now = time.time()
        if status == "queued" and st.queue_since:
            elapsed = max(0.0, now - float(st.queue_since))
            st.queue_elapsed_seconds = elapsed
            st.queue_est_remaining_seconds = max(0.0, est - elapsed)
        if status == "running" and st.run_since:
            elapsed = max(0.0, now - float(st.run_since))
            st.run_elapsed_seconds = elapsed
            st.run_remaining_seconds = max(0.0, SESSION_LIMIT_SECONDS - elapsed)

    async def poll_once(self) -> None:
        if not self.accounts:
            return
        async with self._poll_lock:
            client = await self._get_client()
            results = await asyncio.gather(
                *[self._fetch_account(client, acc) for acc in self.accounts],
                return_exceptions=True,
            )
            for acc, res in zip(self.accounts, results):
                if isinstance(res, AccountStatus):
                    self._apply_timing(acc.key, res)
                    self.status[acc.key] = res
                else:
                    prev = self.status.get(acc.key) or AccountStatus(key=acc.key, username=acc.username)
                    prev.checked_at = time.time()
                    prev.error = f"{type(res).__name__}: {str(res)[:160]}"
                    self.status[acc.key] = prev

    async def _loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="kaggle-monitor")

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    def snapshot(self) -> dict[str, dict]:
        return {k: v.as_dict() for k, v in self.status.items()}
