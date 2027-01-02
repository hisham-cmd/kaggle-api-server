# -*- coding: utf-8 -*-
"""Pod watchdog: يضمن أن إقلاع بود Runpod يعمل تلقائياً بعد كل تشغيل.

المشكلة التي يحلّها: عند إنشاء بود جديد أو إعادة إنشائه يكون نظام ملفاته
الجذري فارغاً، فيضيع ملف /post_start.sh القديم ولا يعمل Ollama/الوكيل أبداً
حتى لو شُغّل البود من الكونسول. الحل على طبقتين:

1. سكربت الإقلاع الكامل (pod_post_start.sh بجانب هذا الملف) يحمله الـ watchdog
   معه ويرفعه عند كل علاج إلى الـ Network Volume الدائم
   (/workspace-data/post_start.sh) ثم يشغّله — الموديلات والخدمات على الـ volume.
2. هذا الـ watchdog (جهة Render): كل فترة يتحقق من البود الذي يركّب نفس
   الـ volume؛ إن كان RUNNING ووكيل البود غير متصل حديثاً، ينفّذ السكربت
   عبر Runpod exec API (بشكل detached والسكربت نفسه idempotent ومقفل بـ flock).

لا يبدأ البود تلقائياً ولا ينشئ بوداً جديداً أبداً — التشغيل/الإيقاف قرار
التكلفة يبقى بيد المستخدم والـ autostop على البود. يعمل فقط عند وجود
RUNPOD_API_KEY في البيئة.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx

from .config import Settings
from .hub import AgentHub

RUNPOD_API = "https://api.runpod.io/v2"
BOOT_SCRIPT = "/workspace-data/post_start.sh"
_BOOT_SRC = Path(__file__).with_name("pod_post_start.sh")
_HEREDOC_END = "POD_BOOT_EOS"
BOOT_LOG = "/workspace-data/services/boot.log"
GRACE_SECONDS = 120  # مهلة بعد إقلاع البود حتى يعمل الإقلاع الطبيعي بنفسه


def _pod_mounts_volume(pod: dict, volume_id: str) -> bool:
    mounts = pod.get("mounts") or {}
    for net in mounts.get("network") or []:
        if isinstance(net, dict) and net.get("volumeId") == volume_id:
            return True
    return False


def _pod_runtime_uptime(pod: dict) -> int:
    runtime = pod.get("runtime") or {}
    try:
        return int(runtime.get("uptime") or 0)
    except (TypeError, ValueError):
        return 0


class PodWatchdog:
    def __init__(self, settings: Settings, hub: AgentHub):
        self.settings = settings
        self.hub = hub
        self._task: asyncio.Task | None = None
        self._last_heal: dict[str, float] = {}
        try:
            self._boot_text: str | None = _BOOT_SRC.read_text(encoding="utf-8")
        except OSError:
            self._boot_text = None

    @property
    def enabled(self) -> bool:
        return bool(self.settings.runpod_api_key) and not self.settings.pod_watchdog_disabled

    def start(self) -> None:
        if not self.enabled:
            print("pod_watchdog: disabled (no RUNPOD_API_KEY or POD_WATCHDOG_ENABLED=0)", flush=True)
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(), name="pod-watchdog")
            print(
                f"pod_watchdog: started (volume={self.settings.runpod_volume_id}, "
                f"interval={self.settings.pod_watchdog_interval_seconds}s)",
                flush=True,
            )

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass
        self._task = None

    # ------------------------------------------------------------------ loop
    async def _loop(self) -> None:
        while True:
            try:
                await self._tick()
            except Exception as e:  # الشبكة/الواجهة: نسجّل ونكمل في الدورة التالية
                print(f"pod_watchdog: tick failed: {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(max(10, self.settings.pod_watchdog_interval_seconds))

    async def _tick(self) -> None:
        headers = {
            "Authorization": f"Bearer {self.settings.runpod_api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=25) as client:
            resp = await client.get(f"{RUNPOD_API}/pods", headers=headers)
            resp.raise_for_status()
            data = resp.json()
        pods = data.get("pods") if isinstance(data, dict) else data
        if not isinstance(pods, list):
            return

        volume_id = self.settings.runpod_volume_id
        target = None
        for pod in pods:
            if not isinstance(pod, dict):
                continue
            if pod.get("status") == "RUNNING" and _pod_mounts_volume(pod, volume_id):
                target = pod
                break
        if target is None:
            return  # البود متوقف/غير موجود: لا نبدأه تلقائياً أبداً

        if self._pod_agent_fresh():
            return  # وكيل البود متصل وجاهز — كل شيء سليم

        if _pod_runtime_uptime(target) < GRACE_SECONDS:
            return  # لم يمضِ إلا القليل على الإقلاع؛ نعطي الإقلاع الطبيعي فرصته

        pod_id = str(target.get("id") or "")
        if not pod_id:
            return
        now = time.time()
        if now - self._last_heal.get(pod_id, 0.0) < self.settings.pod_heal_cooldown_seconds:
            return
        self._last_heal[pod_id] = now

        command = self._heal_command(pod_id)
        async with httpx.AsyncClient(timeout=35) as client:
            resp = await client.post(
                f"{RUNPOD_API}/pods/{pod_id}/exec",
                headers=headers,
                json={"command": ["sh", "-c", command], "timeoutSeconds": 30},
            )
        ok = resp.status_code < 300
        msg = f"بود Runpod [{pod_id}] يعمل لكن وكيله غير متصل — إعادة إقلاع تلقائية {'تمت' if ok else 'فشلت'} (HTTP {resp.status_code})"
        self.hub.event(msg, "warn" if ok else "error")
        print(f"pod_watchdog: heal exec for {pod_id} -> HTTP {resp.status_code}", flush=True)

    def _heal_command(self, pod_id: str) -> str:
        # تحديث POD_ID في runpod.env أولاً: بعد إعادة إنشاء البود تبقى القيمة
        # القديمة فيه، فيحاول autostop إيقاف بودٍ منتهٍ ولا يوقف الحالي أبداً.
        fix_id = (
            f"sed -i 's|^POD_ID=.*|POD_ID={pod_id}|' "
            f"/workspace-data/services/runpod.env 2>/dev/null; "
        )
        run = f"POD_ID={pod_id} nohup bash {BOOT_SCRIPT} >>{BOOT_LOG} 2>&1 & echo heal-started"
        if not self._boot_text:
            return fix_id + run
        # رفع أحدث نسخة من سكربت الإقلاع إلى الـ volume قبل تشغيله، حتى لو
        # غاب أصلاً أو قدم — لا خطوة يدوية على البود بعد اليوم.
        text = self._boot_text.replace("\r\n", "\n")
        if not text.endswith("\n"):
            text += "\n"
        return (
            "mkdir -p /workspace-data/services && "
            f"cat > {BOOT_SCRIPT} <<'{_HEREDOC_END}'\n{text}{_HEREDOC_END}\n"
            f"chmod +x {BOOT_SCRIPT}; " + fix_id + run
        )

    def _pod_agent_fresh(self) -> bool:
        """هل يوجد وكيل بود متصل حديثاً وجاهز؟ (يُميَّز بـ GPU A5000 أو اسم الموديل)"""
        now = time.time()
        for session in self.hub.sessions.values():
            if not self.hub.is_usable(session, now):
                continue
            gpu = session.gpu or ""
            model = session.model or ""
            if "A5000" in gpu or model.startswith("kaggle-agent/"):
                return True
        return False
