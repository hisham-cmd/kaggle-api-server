# -*- coding: utf-8 -*-
"""Durable backup of control-server JSON state to the HuggingFace dataset.

The Render free plan uses an ephemeral filesystem, so local JSON state is
lost on spin-down, restart and every deploy.  This module mirrors the
local JSON files (ui_state.json, queue_history.json, session_tracking.json,
hub_state.json) into the HuggingFace dataset and restores them on startup,
so queue timers, tracking, hub events and the request log survive sleep
and redeploys.
"""
from __future__ import annotations

import asyncio
import base64
import os
import time
from pathlib import Path

import httpx

from .store import write_json

DEFAULT_REPO = "hisham-cmd/kaggle-uncensored-models"
DEFAULT_PREFIX = "control-state"
STATE_FILES = ["ui_state.json", "queue_history.json", "session_tracking.json", "hub_state.json"]


class StateSync:
    """Mirror local JSON files into the HF dataset with a debounced flush loop."""

    def __init__(self, repo: str | None = None, prefix: str | None = None,
                 data_dir=None, token: str | None = None, enabled: bool | None = None):
        self.repo = repo or os.environ.get("STATE_HF_REPO") or DEFAULT_REPO
        self.prefix = prefix or os.environ.get("STATE_HF_PREFIX") or DEFAULT_PREFIX
        self.data_dir = data_dir
        self.token = token if token is not None else os.environ.get("HF_TOKEN") or ""
        self.enabled = bool(enabled if enabled is not None else self.token)
        self._dirty: set[str] = set()
        self._task: asyncio.Task | None = None
        self.status: dict = {
            "enabled": self.enabled,
            "repo": self.repo,
            "prefix": self.prefix,
            "last_ok": None,
            "last_error": None,
        }

    # ------------------------------------------------------------- lifecycle
    def restore(self) -> dict:
        """Download the mirrored JSON files into data_dir (best effort)."""
        if not self.enabled:
            return {"restored": [], "checked": 0}
        restored: list[str] = []
        with httpx.Client(timeout=25.0, follow_redirects=True) as client:
            for name in STATE_FILES:
                url = f"https://huggingface.co/datasets/{self.repo}/resolve/main/{self.prefix}/{name}"
                try:
                    r = client.get(url)
                except Exception:
                    continue
                if r.status_code != 200:
                    continue
                try:
                    data = r.json()
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                path = Path(self.data_dir) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                write_json(path, data)
                restored.append(name)
        return {"restored": restored, "checked": len(STATE_FILES)}

    def start(self) -> None:
        if not self.enabled or self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            names = sorted(self._dirty)
            if not names:
                continue
            for n in names:
                self._dirty.discard(n)
            try:
                await self._upload(names)
            except Exception as e:
                self.status["last_error"] = f"{type(e).__name__}: {str(e)[:160]}"
                self._dirty.update(names)  # retry on next loop instead of losing the backup

    # --------------------------------------------------------------- changes
    def notify(self, name: str) -> None:
        if not self.enabled:
            return
        self._dirty.add(name)

    # ----------------------------------------------------------------- upload
    async def _upload(self, names: list[str]) -> None:
        if self.data_dir is None:
            raise RuntimeError("STATE data_dir is not set")
        async with httpx.AsyncClient(timeout=60.0) as client:
            rows = [
                '{"key":"header","value":{"summary":"control-state sync",'
                '"description":"","repoName":"%s","repoType":"dataset"}}' % self.repo
            ]
            for name in names:
                path = Path(self.data_dir) / name
                if not path.exists():
                    continue
                text = path.read_text(encoding="utf-8")
                content = base64.b64encode(text.encode("utf-8")).decode("ascii")
                rows.append(
                    '{"key":"file","value":{"path":"%s/%s","content":"%s","encoding":"base64"}}'
                    % (self.prefix, name, content)
                )
            if len(rows) < 2:
                return
            r = await client.post(
                f"https://huggingface.co/api/datasets/{self.repo}/commit/main",
                content="\n".join(rows) + "\n",
                headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/x-ndjson"},
            )
            if r.status_code not in (200, 201):
                raise RuntimeError(f"HF commit HTTP {r.status_code}: {str(r.text)[:200]}")
            self.status["last_ok"] = time.time()
            self.status["last_error"] = None
