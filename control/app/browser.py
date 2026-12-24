# -*- coding: utf-8 -*-
"""Playwright session keeper: يبقي جلسة Kaggle حية على VPS (منفصلة عن متصفح المستخدم).

- متصفح Chromium لكل حساب مع ملف تعريف دائم (كوكيز محفوظة).
- يفتح صفحة الـ notebook، يلتقط لقطة شاشة دورية، ويستخرج حالة الطابور/الجلسة من نص الصفحة.
- زر Run All يبدأ تشغيل الـ notebook من VPS فلا يتأثر بفقدان اتصال المستخدم.
- الجلسة تُستأنف تلقائياً إذا انهار المتصفح.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time

from .config import Account, Settings
from .store import read_json, write_json

NOTEBOOK_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)

STATE_LABELS = {
    "stopped": "متوقف",
    "starting": "جاري التشغيل",
    "loading": "جاري فتح الصفحة",
    "login_required": "يتطلب تسجيل الدخول",
    "editor_ready": "جاهز — اضغط تشغيل الكل",
    "queued": "في الانتظار",
    "running": "قيد التشغيل",
    "error": "خطأ في المراقب",
}


class Keeper:
    def __init__(self, manager: "KeeperManager", account: Account):
        self.mgr = manager
        self.account = account
        self.profile_dir = manager.profiles_dir / account.key
        self.screenshot_path = manager.screens_dir / f"{account.key}.jpg"
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._ctx = None
        self._page = None
        self._cookie_applied = ""
        self.state = "stopped"
        self.queue_position: int | None = None
        self.note = ""
        self.page_status = ""
        self.last_error: str | None = None
        self.updated_at: float | None = time.time()
        self.last_action = ""
        self.last_action_at: float | None = None

    # -------------------------------------------------------------- snapshots
    def snapshot(self) -> dict:
        return {
            "state": self.state,
            "state_label": STATE_LABELS.get(self.state, self.state),
            "queue_position": self.queue_position,
            "note": self.note,
            "page_status": self.page_status,
            "last_error": self.last_error,
            "updated_at": self.updated_at,
            "last_action": self.last_action,
            "last_action_at": self.last_action_at,
            "has_cookie": bool(self.mgr.cookie_for(self.account)),
            "has_screenshot": self.screenshot_path.is_file(),
        }

    def _set(self, state: str, note: str | None = None, error: str | None = None) -> None:
        changed = state != self.state
        self.state = state
        if note is not None:
            self.note = note
        self.last_error = error
        self.updated_at = time.time()
        if changed:
            self.mgr.emit(f"مراقب [{self.account.username}]: {STATE_LABELS.get(state, state)}", "info")

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(0.1, seconds))
        except asyncio.TimeoutError:
            pass

    # ------------------------------------------------------------- lifecycle
    def start(self):
        if self._task and not self._task.done():
            return True, "المراقب يعمل مسبقاً"
        self._stop = asyncio.Event()
        self._set("starting", note="جاري تشغيل المتصفح على الخادم...")
        self._task = asyncio.create_task(self._run(), name=f"keeper-{self.account.key}")
        return True, "تم بدء مراقب الجلسة"

    async def stop(self):
        self._stop.set()
        t = self._task
        if t and not t.done():
            t.cancel()
            try:
                await t
            except BaseException:
                pass
        await self._close_ctx()
        self._task = None
        self.queue_position = None
        self._set("stopped", note="تم إيقاف المراقب")
        self.mgr.emit(f"تم إيقاف مراقب [{self.account.username}]", "info")

    async def _close_ctx(self):
        ctx, self._ctx, self._page = self._ctx, None, None
        if ctx is not None:
            try:
                await ctx.close()
            except Exception:
                pass

    async def _run(self):
        failures = 0
        try:
            while not self._stop.is_set():
                try:
                    pw = await self.mgr.ensure_playwright()
                    self.profile_dir.mkdir(parents=True, exist_ok=True)
                    ctx = await pw.chromium.launch_persistent_context(
                        user_data_dir=str(self.profile_dir),
                        headless=True,
                        viewport={"width": 1366, "height": 900},
                        locale="en-US",
                        user_agent=NOTEBOOK_UA,
                        args=[
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                            "--disable-gpu",
                            "--disable-blink-features=AutomationControlled",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--mute-audio",
                        ],
                    )
                    self._ctx = ctx
                    self._page = None
                    if not ctx.pages:
                        await ctx.new_page()
                    page = ctx.pages[0]
                    self._page = page
                    await self._apply_cookie_ctx(ctx, force=True)
                    self._set("loading", note="جاري فتح صفحة الـ notebook...")
                    await page.goto(self.account.notebook_url, wait_until="domcontentloaded", timeout=60000)
                    failures = 0
                    self._set("loading", note="تم فتح الصفحة — قراءة الحالة...")
                    while not self._stop.is_set():
                        try:
                            if page.is_closed():
                                break
                        except Exception:
                            break
                        await self._inspect(page)
                        await self._screenshot(page)
                        await self._sleep(max(2, self.mgr.settings.keeper_interval_seconds))
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    failures += 1
                    msg = f"{type(e).__name__}: {str(e)[:280]}"
                    self._set("error", note="تعذر تشغيل المتصفح — إعادة المحاولة تلقائياً", error=msg)
                    await self._sleep(min(30, 5 * failures))
                finally:
                    await self._close_ctx()
        except asyncio.CancelledError:
            raise
        finally:
            await self._close_ctx()
            if self.state != "stopped":
                self.queue_position = None
                self._set("stopped", note="توقف المراقب")

    # ---------------------------------------------------------------- cookies
    @staticmethod
    def _parse_cookies(raw: str) -> list[dict]:
        raw = (raw or "").strip()
        if not raw:
            return []
        raw = re.sub(r"(?i)^\s*cookie\s*:\s*", "", raw)
        if raw.startswith("["):
            try:
                data = json.loads(raw)
                out = []
                for c in data:
                    if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
                        item = {
                            "name": str(c["name"]),
                            "value": str(c["value"]),
                            "domain": c.get("domain") or ".kaggle.com",
                            "path": c.get("path") or "/",
                        }
                        if c.get("secure"):
                            item["secure"] = True
                        if c.get("httpOnly"):
                            item["httpOnly"] = True
                        out.append(item)
                return out
            except Exception:
                pass
        cookies: list[dict] = []
        for part in re.split(r";\s*", raw):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            name, value = name.strip(), value.strip()
            if not name or name.lower() in ("cookie", "set-cookie"):
                continue
            cookies.append(
                {"name": name, "value": value, "domain": ".kaggle.com", "path": "/", "secure": True}
            )
        return cookies

    async def _apply_cookie_ctx(self, ctx, force: bool = False) -> bool:
        raw = self.mgr.cookie_for(self.account)
        if not raw:
            return False
        if not force and raw == self._cookie_applied:
            return True
        cookies = self._parse_cookies(raw)
        if not cookies:
            self.last_error = "صيغة الكوكيز غير صالحة — انسخ قيمة ترويسة cookie كاملة من DevTools"
            return False
        try:
            await ctx.add_cookies(cookies)
            self._cookie_applied = raw
            return True
        except Exception as e:
            self.last_error = f"cookie: {type(e).__name__}: {str(e)[:160]}"
            return False

    async def apply_cookie_live(self):
        ctx, page = self._ctx, self._page
        if ctx is None:
            return
        try:
            await self._apply_cookie_ctx(ctx, force=True)
            if page is not None and not page.is_closed():
                await page.reload(wait_until="domcontentloaded", timeout=60000)
        except Exception:
            pass

    # ---------------------------------------------------------------- inspect
    async def _inspect(self, page) -> None:
        try:
            text = await page.evaluate(
                "() => (document.body ? document.body.innerText : '').slice(0, 30000)"
            )
        except Exception:
            return
        text = text or ""
        low = text.lower()
        url = page.url or ""

        queue = None
        m = re.search(r"position in the queue is\s*([\d,]+)", text, re.I) or re.search(
            r"queue position[^\d]{0,24}([\d,]+)", text, re.I
        )
        if m:
            try:
                queue = int(m.group(1).replace(",", ""))
            except ValueError:
                queue = None
        self.queue_position = queue

        lines: list[str] = []
        for raw_line in text.splitlines():
            s = raw_line.strip()
            if not s or len(s) > 180:
                continue
            l = s.lower()
            if any(
                k in l
                for k in (
                    "queue",
                    "waiting for the next",
                    "stop session",
                    "session",
                    "gpu",
                    "running",
                    "error",
                    "verification",
                    "captcha",
                )
            ):
                if s not in lines:
                    lines.append(s)
            if len(lines) >= 4:
                break
        self.page_status = " • ".join(lines[:4])

        looks_missing = (
            "we can't find that page" in low
            or "we can’t find that page" in low
            or "page not found" in low
        )
        looks_logged_out = (
            "/account/login" in url
            or "sign in with google" in low[:8000]
            or "sign in" in low[:8000] and "run all" not in low and "save version" not in low and queue is None
        )
        if looks_missing:
            if not self.page_status:
                self.page_status = "404 — We can't find that page"
            self._set(
                "login_required",
                note="الصفحة غير متاحة (404) — غالباً تحتاج كوكيز دخول صالحة أو الرابط/الـ slug غير صحيح",
            )
        elif looks_logged_out:
            self._set("login_required", note="انتهت جلسة الدخول — الصق كوكيز Kaggle من متصفحك")
        elif queue is not None or "waiting for the next available notebook" in low:
            note = f"في الطابور — الترتيب {queue:,}" if queue is not None else "في الطابور"
            self._set("queued", note=note)
        elif "stop session" in low or "interrupt" in low:
            self._set("running", note="الجلسة تعمل الآن على Kaggle")
        elif "run all" in low or "save version" in low:
            self._set("editor_ready", note="الـ notebook مفتوح — اضغط «تشغيل الكل»")
        else:
            self._set("loading", note="جاري تحميل صفحة Kaggle...")

    async def _screenshot(self, page) -> None:
        tmp = self.screenshot_path.with_suffix(".tmp")
        try:
            await page.screenshot(path=str(tmp), type="jpeg", quality=55, full_page=False, timeout=15000)
            os.replace(tmp, self.screenshot_path)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass

    # ---------------------------------------------------------------- actions
    async def run_all(self):
        page = self._page
        if page is None or self.state in ("stopped", "starting"):
            return False, "شغّل المراقب أولاً وانتظر فتح صفحة الـ notebook"
        try:
            if page.is_closed():
                return False, "الصفحة مغلقة — أعد تشغيل المراقب"
        except Exception:
            return False, "الصفحة غير جاهزة"

        clicked = False
        selectors = [
            lambda: page.get_by_role("button", name=re.compile(r"run\s*all", re.I)).first,
            lambda: page.locator("button:has-text('Run All')").first,
            lambda: page.locator("[data-testid*='run-all' i]").first,
            lambda: page.locator("button:has-text('Run all')").first,
        ]
        for make in selectors:
            try:
                loc = make()
                if await loc.count() > 0:
                    await loc.click(timeout=5000)
                    clicked = True
                    break
            except Exception:
                continue
        if not clicked:
            # Fallback: Run menu → Run All
            try:
                await page.get_by_text("Run", exact=True).first.click(timeout=3000)
                await page.get_by_text(re.compile(r"run\s+all", re.I)).first.click(timeout=3000)
                clicked = True
            except Exception:
                clicked = False

        if clicked:
            self.queue_position = None
            self.last_action = "Run All"
            self.last_action_at = time.time()
            self.updated_at = time.time()
            self.mgr.emit(f"تم الضغط على Run All للحساب [{self.account.username}]", "success")
            await self._sleep(2.0)
            try:
                if not page.is_closed():
                    await self._inspect(page)
                    await self._screenshot(page)
            except Exception:
                pass
            return True, "تم تشغيل الـ notebook — راقب حالة الطابور في اللوحة"

        msg = "لم أجد زر Run All في الصفحة. تحقق من لقطة الشاشة (قد تحتاج إلى كوكيز دخول صالحة)."
        self.last_error = msg
        self.updated_at = time.time()
        self.mgr.emit(f"فشل Run All للحساب [{self.account.username}] — الزر غير موجود", "warn")
        return False, msg

    async def reload(self):
        page = self._page
        if page is None:
            return False, "المراقب غير جاهز"
        try:
            await page.reload(wait_until="domcontentloaded", timeout=60000)
            await self._sleep(1.5)
            try:
                await self._inspect(page)
            except Exception:
                pass
            return True, "تم تحديث صفحة الـ notebook"
        except Exception as e:
            return False, f"تعذر تحديث الصفحة: {type(e).__name__}: {str(e)[:160]}"


class KeeperManager:
    def __init__(self, settings: Settings, hub=None):
        self.settings = settings
        self.hub = hub
        self.data_dir = settings.data_dir
        self.cookies_path = self.data_dir / "cookies.json"
        self.screens_dir = self.data_dir / "screens"
        self.profiles_dir = self.data_dir / "profiles"
        for d in (self.data_dir, self.screens_dir, self.profiles_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._cookies: dict[str, str] = read_json(self.cookies_path, {}) or {}
        self.keepers: dict[str, Keeper] = {a.key: Keeper(self, a) for a in settings.accounts}
        self._pw = None
        self._pw_cm = None
        self._lock = asyncio.Lock()

    def emit(self, message: str, level: str = "info") -> None:
        if self.hub is not None:
            self.hub.event(message, level)

    def cookie_for(self, acc: Account) -> str:
        val = self._cookies.get(acc.key)
        if not val:
            val = (os.environ.get(f"KAGGLE_ACC{acc.order}_COOKIE") or "").strip()
        return (val or "").strip()

    def set_cookie(self, key: str, cookie: str) -> bool:
        if key not in self.keepers:
            return False
        cookie = (cookie or "").strip()
        if len(cookie) > 30000:
            cookie = cookie[:30000]
        if cookie:
            self._cookies[key] = cookie
        else:
            self._cookies.pop(key, None)
        write_json(self.cookies_path, self._cookies, private=True)
        self.emit(f"تم تحديث كوكيز Kaggle للحساب [{key}]", "info")
        keeper = self.keepers[key]
        if keeper._ctx is not None:
            asyncio.create_task(keeper.apply_cookie_live())
        return True

    async def ensure_playwright(self):
        if self._pw is not None:
            return self._pw
        async with self._lock:
            if self._pw is None:
                try:
                    from playwright.async_api import async_playwright
                except Exception as e:
                    raise RuntimeError(
                        "مكتبة playwright غير مثبتة — نفّذ: uv sync ثم uv run playwright install chromium"
                    ) from e
                cm = async_playwright()
                pw = await cm.start()
                self._pw_cm = cm
                self._pw = pw
        return self._pw

    def start(self, key: str):
        k = self.keepers.get(key)
        if k is None:
            return False, "حساب غير معروف"
        return k.start()

    async def stop(self, key: str):
        k = self.keepers.get(key)
        if k is None:
            return False, "حساب غير معروف"
        await k.stop()
        return True, "تم إيقاف مراقب الجلسة"

    async def run_all(self, key: str):
        k = self.keepers.get(key)
        if k is None:
            return False, "حساب غير معروف"
        return await k.run_all()

    async def reload(self, key: str):
        k = self.keepers.get(key)
        if k is None:
            return False, "حساب غير معروف"
        return await k.reload()

    def start_all_if_autostart(self) -> None:
        if not self.settings.keeper_autostart:
            return
        for key in self.keepers:
            self.start(key)

    def snapshot(self) -> dict[str, dict]:
        return {key: k.snapshot() for key, k in self.keepers.items()}

    def screenshot_path(self, key: str):
        k = self.keepers.get(key)
        if k is None:
            return None
        return k.screenshot_path if k.screenshot_path.is_file() else None

    async def shutdown(self) -> None:
        for k in list(self.keepers.values()):
            try:
                await k.stop()
            except Exception:
                pass
        if self._pw is not None and self._pw_cm is not None:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:
                pass
        self._pw = None
        self._pw_cm = None
