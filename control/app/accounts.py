# -*- coding: utf-8 -*-
"""Kaggle API monitor: يعرض حالة آخر تشغيل لكل حساب (KGAT عبر Bearer)."""
from __future__ import annotations

import asyncio
import time
from dataclasses import asdict, dataclass

import httpx

from .config import Account

KAGGLE_API = "https://www.kaggle.com/api/v1"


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

    def as_dict(self) -> dict:
        return asdict(self)


class KaggleMonitor:
    """Polls the Kaggle API for each configured account (token stays server-side)."""

    def __init__(self, accounts: list[Account], interval: int = 20):
        self.accounts = accounts
        self.interval = max(8, int(interval))
        self.status: dict[str, AccountStatus] = {
            a.key: AccountStatus(key=a.key, username=a.username) for a in accounts
        }
        self._task: asyncio.Task | None = None
        self._client: httpx.AsyncClient | None = None
        self._poll_lock = asyncio.Lock()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0),
                follow_redirects=True,
                headers={"Accept": "application/json", "User-Agent": "kaggle-control/2.0"},
            )
        return self._client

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
        return new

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
