# -*- coding: utf-8 -*-
"""Kaggle API monitor: حالة الجلسة النشطة (بأي إصدار) + حصة GPU الأسبوعية + وقت الانتظار المقدر.

ملاحظة مهمة: `kernels/status` بدون versionLabel يعكس حالة *أحدث إصدار محفوظ* فقط،
لذلك بعد أي QUICK_SAVE يظهر «مكتمل» حتى لو كانت هناك جلسة أقدم تعمل أو في الطابور.
لذلك يفحص المراقب الإصدارات الأخيرة (vN..) ويختار الجلسة النشطة الحقيقية.
"""
from __future__ import annotations

import asyncio
import re
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from .config import Account
from .store import read_json, write_json

KAGGLE_API = "https://www.kaggle.com/api/v1"
DEFAULT_QUEUE_WAIT_SECONDS = 45 * 60  # تقدير أولي حتى تتوفر قياسات حقيقية من الجلسات السابقة
SESSION_LIMIT_SECONDS = 12 * 3600      # حد جلسة Kaggle الواحدة
QUOTA_CACHE_SECONDS = 40.0
META_CACHE_SECONDS = 60.0
VERSION_SCAN_DEPTH = 20
VERSION_SCAN_SECONDS = 45.0
QUEUE_HISTORY_LIMIT = 20
ACTIVE_STATUSES = {"queued", "running", "cancelrequested"}
# نسخة في الطابور منذ زمن أكبر من هذا لا تعتبر جلسة نشطة (قد لا تبدأ أبداً)
STUCK_QUEUE_SECONDS = 24 * 3600
QUEUED_STALE = "queuedstale"
QUEUE_POSITION_RE = re.compile(r"position in the queue is\s*([\d,]+)", re.I)


def _canon_status(value) -> str:
    """يوحّد صيغ حالة Kaggle: cancelAcknowledged / cancel_acknowledged → cancelacknowledged."""
    return str(value or "").strip().lower().replace("_", "").replace(" ", "").replace("-", "")


def extract_queue_position(text) -> int | None:
    """يستخرج رقم الترتيب من رسالة Kaggle:
    'Waiting for the next available notebook. Your position in the queue is 2159.'"""
    if not text:
        return None
    m = QUEUE_POSITION_RE.search(str(text))
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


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


def _pick_active(active: dict[str, str]) -> tuple[str | None, str | None]:
    """يختار الجلسة الأهم: running قبل queued، وعند التساوي الأحدث إصداراً."""
    if not active:
        return None, None

    def rank(item):
        label, status = item
        try:
            num = int(str(label).lstrip("v"))
        except ValueError:
            num = 0
        return (1 if status == "running" else 0, num)

    label, status = max(active.items(), key=rank)
    return label, status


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
    active_version: str | None = None
    other_active_versions: list[str] = field(default_factory=list)
    stale_active_versions: list[str] = field(default_factory=list)
    latest_version: int | None = None
    queue_since: float | None = None
    run_since: float | None = None
    queue_elapsed_seconds: float | None = None
    queue_est_wait_seconds: float | None = None
    queue_est_remaining_seconds: float | None = None
    queue_samples: int = 0
    queue_last_wait_seconds: float | None = None
    queue_position: int | None = None
    run_elapsed_seconds: float | None = None
    run_remaining_seconds: float | None = None
    session_limit_seconds: int = SESSION_LIMIT_SECONDS

    def as_dict(self) -> dict:
        return asdict(self)


class KaggleMonitor:
    """Polls the Kaggle API for each configured account (token stays server-side)."""

    def __init__(self, accounts: list[Account], interval: int = 20, data_dir: Path | None = None,
                 state_sync=None):
        self.accounts = accounts
        self.interval = max(8, int(interval))
        self.status: dict[str, AccountStatus] = {
            a.key: AccountStatus(key=a.key, username=a.username) for a in accounts
        }
        self.data_dir = Path(data_dir) if data_dir else None
        self._state_sync = state_sync
        self._task: asyncio.Task | None = None
        self._client: httpx.AsyncClient | None = None
        self._poll_lock = asyncio.Lock()
        self._quota_cache: dict[str, tuple[float, dict]] = {}
        self._meta_cache: dict[str, tuple[float, dict]] = {}
        self._scans: dict[str, dict] = {}
        self._active_label: dict[str, str | None] = {}
        self._queue_position_hints: dict[str, int] = {}
        self._empty_streak: dict[str, int] = {}
        self.queue_history: dict[str, list[float]] = {}
        self.tracking: dict[str, dict] = {}
        self._load_persisted()

    def _version_stuck(self, key: str, label: str, status: str = "queued") -> bool:
        """هل النسخة المذكورة في الطابور منذ زمن أكبر من STUCK_QUEUE_SECONDS؟"""
        if _canon_status(status) != "queued":
            return False
        try:
            since = None
            tr = self.tracking.get(key) or {}
            if tr.get("queue_since"):
                since = float(tr["queue_since"])
            if since is None:
                st = self.status.get(key)
                if st is not None and st.queue_since:
                    since = float(st.queue_since)
            if not since:
                return False
            return (time.time() - since) > STUCK_QUEUE_SECONDS
        except Exception:
            return False

    def mark_submitted(self, key: str, version_label: str | None = None,
                       queue_position: int | None = None) -> None:
        """يُعيد ضبط مؤقّت الطابور عند تشغيل جديد فعلي (يُستدعى بعد نجاح Save & Run All)."""
        k = str(key)
        now = time.time()
        self.tracking[k] = {
            "status": "queued",
            "queue_since": now,
            "run_since": None,
            "active_version": version_label,
        }
        self._save_tracking()
        if version_label:
            self._active_label[k] = version_label
        self._scans.pop(k, None)
        self._meta_cache.pop(k, None)
        self._empty_streak[k] = 0
        if queue_position is not None:
            self._queue_position_hints[k] = int(queue_position)
        st = self.status.get(k)
        if st is not None:
            st.kernel_status = "queued"
            st.queue_since = now
            st.run_since = None
            if version_label:
                st.active_version = version_label

    def set_queue_position(self, key: str, pos: int) -> None:
        """يُضيف رقم ترتيب الطابور (إن كان معروفاً) لحساب معين."""
        if pos is not None:
            self._queue_position_hints[str(key)] = int(pos)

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
                            "active_version": value.get("active_version"),
                        }

    def _save_history(self) -> None:
        if self._history_path is not None:
            try:
                write_json(self._history_path, self.queue_history)
                if self._state_sync is not None:
                    self._state_sync.notify(self._history_path.name)
            except Exception:
                pass

    def _save_tracking(self) -> None:
        if self._tracking_path is not None:
            try:
                write_json(self._tracking_path, self.tracking)
                if self._state_sync is not None:
                    self._state_sync.notify(self._tracking_path.name)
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

    async def _fetch_meta(self, client: httpx.AsyncClient, acc: Account, headers: dict, now: float) -> dict:
        """آخر رقم إصدار محفوظ (currentVersionNumber) عبر kernels/pull."""
        cached = self._meta_cache.get(acc.key)
        if cached and now - cached[0] < META_CACHE_SECONDS:
            return cached[1]
        meta = {"latest_version": 0, "title": "", "last_run_time": None}
        try:
            r = await client.get(
                f"{KAGGLE_API}/kernels/pull",
                params={"userName": acc.username, "kernelSlug": acc.slug},
                headers=headers,
            )
            if r.status_code == 200:
                md = (r.json() or {}).get("metadata") or {}
                try:
                    meta["latest_version"] = int(md.get("currentVersionNumber") or 0)
                except (TypeError, ValueError):
                    pass
                meta["title"] = str(md.get("title") or "")
                meta["last_run_time"] = md.get("lastRunTime")
        except Exception:
            pass
        self._meta_cache[acc.key] = (now, meta)
        return meta

    async def _fetch_status(self, client: httpx.AsyncClient, acc: Account, headers: dict,
                            label: str | None = None) -> str:
        params = {"userName": acc.username, "kernelSlug": acc.slug}
        if label:
            params["versionLabel"] = label
        try:
            r = await client.get(f"{KAGGLE_API}/kernels/status", params=params, headers=headers)
            if r.status_code == 200:
                pos = extract_queue_position(r.text)
                if pos is not None:
                    self._queue_position_hints[acc.key] = pos
                return _canon_status((r.json() or {}).get("status"))
            if r.status_code in (401, 403):
                return "__auth__"
            if r.status_code == 404:
                return "__notfound__"
            return ""
        except Exception:
            return ""

    def _partition_active(self, key: str, raw: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
        """يفصل الجلسات النشطة الطازجة عن العالقة في الطابور (> STUCK_QUEUE_SECONDS)."""
        fresh: dict[str, str] = {}
        stale: dict[str, str] = {}
        for lab, st in raw.items():
            if st == "queued" and self._version_stuck(key, lab, st):
                stale[lab] = st
            else:
                fresh[lab] = st
        return fresh, stale

    async def scan_active(self, account: Account, force: bool = False) -> dict:
        """يحدد حالة الجلسة الحقيقية النشطة للحساب (بأي إصدار) مع فحص الإصدارات الأخيرة عند اللزوم.

        الجلسة العالقة في الطابور منذ أكثر من STUCK_QUEUE_SECONDS تُصنّف stale:
        لا تظهر كـ queued نشطة ولا تمنع تشغيل نسخة جديدة (effective = queuedstale).
        """
        now = time.time()
        client = await self._get_client()
        headers = {"Authorization": f"Bearer {account.token}"}
        meta = await self._fetch_meta(client, account, headers, now)
        latest_status = await self._fetch_status(client, account, headers, None)
        latest = int(meta.get("latest_version") or 0)

        raw: dict[str, str] = {}

        # جلسة الإصدار الأحدث نفسه نشطة؟
        if latest_status in ACTIVE_STATUSES and latest > 0:
            raw[f"v{latest}"] = latest_status
        else:
            # جلسة أقدم معروفة من فحص سابق؟
            label = self._active_label.get(account.key)
            if label and not force:
                st = await self._fetch_status(client, account, headers, label)
                if st in ACTIVE_STATUSES:
                    raw[label] = st
                else:
                    self._active_label[account.key] = None

        scanned = False
        if not raw:
            if not force:
                cached = self._scans.get(account.key)
                if (cached and cached.get("latest_version") == latest
                        and now - cached.get("ts", 0) < VERSION_SCAN_SECONDS
                        and not cached.get("active") and not cached.get("stale_active")):
                    return cached
            # فحص الإصدارات الأخيرة للعثور على جلسة queued/running تابعة لإصدار أقدم
            if latest > 0:
                labels = [f"v{v}" for v in range(max(1, latest - VERSION_SCAN_DEPTH + 1), latest + 1)]
                results = await asyncio.gather(
                    *[self._fetch_status(client, account, headers, lab) for lab in labels],
                    return_exceptions=True,
                )
                for lab, st in zip(labels, results):
                    if isinstance(st, str) and st in ACTIVE_STATUSES:
                        raw[lab] = st
            scanned = True

        # إن كانت أحدث حالة نشطة لكن رقم الإصدار غير معروف، احتفظ بها كحالة فعّالة
        if not raw and latest_status in ACTIVE_STATUSES:
            scan = {
                "ts": now, "latest_version": latest, "latest_status": latest_status,
                "active": {}, "stale_active": {}, "active_label": None,
                "effective_status": latest_status, "meta": meta, "scanned": scanned,
            }
            self._scans[account.key] = scan
            return scan

        fresh, stale = self._partition_active(account.key, raw)
        active_label, effective = _pick_active(fresh)
        if effective is None and stale:
            effective = QUEUED_STALE
        if effective is None:
            effective = latest_status
        if active_label:
            self._active_label[account.key] = active_label
        elif not stale:
            self._active_label[account.key] = None
        scan = {
            "ts": now, "latest_version": latest, "latest_status": latest_status,
            "active": fresh, "stale_active": stale, "active_label": active_label,
            "effective_status": effective, "meta": meta, "scanned": scanned,
        }
        self._scans[account.key] = scan
        return scan

    async def _fetch_account(self, client: httpx.AsyncClient, acc: Account) -> AccountStatus:
        previous = self.status.get(acc.key)
        new = AccountStatus(key=acc.key, username=acc.username, checked_at=time.time())
        headers = {"Authorization": f"Bearer {acc.token}"}

        try:
            scan = await self.scan_active(acc)
        except Exception as e:
            old = previous or AccountStatus(key=acc.key, username=acc.username)
            old.checked_at = time.time()
            old.error = f"{type(e).__name__}: {str(e)[:160]}"
            return old

        latest_status = str(scan.get("latest_status") or "")
        if latest_status == "__auth__":
            new.kernel_status = "auth_error"
            new.error = "Kaggle رفض المفتاح (HTTP 401/403)"
        elif latest_status == "__notfound__":
            new.kernel_status = "not_found"
            new.error = "لم يتم العثور على هذا الـ notebook لهذا الحساب"
        else:
            effective = _canon_status(scan.get("effective_status") or "")
            if effective:
                self._empty_streak[acc.key] = 0
                new.kernel_status = effective
            else:
                # Kaggle لم يُرجع حالة هذه المرة: احتفظ بالسابقة مؤقتاً فقط،
                # وبعد 3 فحوص فارغة متتالية اعتبر الحالة غير معروفة حتى لا تتجمد الواجهة للأبد.
                streak = self._empty_streak.get(acc.key, 0) + 1
                self._empty_streak[acc.key] = streak
                prev_name = (previous.kernel_status if previous is not None else "") or ""
                if not prev_name:
                    prev_name = _canon_status((self.tracking.get(acc.key) or {}).get("status") or "")
                if prev_name and streak < 3:
                    new.kernel_status = (
                        "auth_error" if prev_name == "autherror"
                        else "not_found" if prev_name == "notfound"
                        else prev_name
                    )
                else:
                    new.kernel_status = "unknown"
                    new.error = "Kaggle لم يُرجع حالة للـ notebook في آخر فحص"
            if effective not in ACTIVE_STATUSES and scan.get("latest_status") not in ("", "__auth__", "__notfound__"):
                new.error = None

        if new.kernel_status not in ("auth_error", "not_found"):
            preserved = (
                not scan.get("active") and not scan.get("stale_active")
                and new.kernel_status in ACTIVE_STATUSES
                and previous is not None and new.kernel_status == previous.kernel_status
            ) or (
                not scan.get("active") and not scan.get("stale_active")
                and new.kernel_status in ACTIVE_STATUSES
                and bool((self.tracking.get(acc.key) or {}).get("active_version"))
            )
            if preserved:
                new.active_version = (
                    (previous.active_version if previous is not None else None)
                    or (self.tracking.get(acc.key) or {}).get("active_version")
                )
                if previous is not None and previous.kernel_status == new.kernel_status:
                    new.other_active_versions = list(previous.other_active_versions or [])
                    new.stale_active_versions = list(previous.stale_active_versions or [])
            else:
                new.active_version = scan.get("active_label")
                active = scan.get("active") or {}
                new.other_active_versions = sorted(
                    (lab for lab in active if lab != new.active_version),
                    key=lambda x: int(str(x).lstrip("v") or 0),
                )
                stale_active = scan.get("stale_active") or {}
                new.stale_active_versions = sorted(
                    stale_active.keys(),
                    key=lambda x: int(str(x).lstrip("v") or 0),
                )
            try:
                new.latest_version = int(scan.get("latest_version") or 0) or None
            except (TypeError, ValueError):
                new.latest_version = None

            # Best effort: last run time + title from the kernels list.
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
        elif previous is not None:
            new.gpu_used_seconds = previous.gpu_used_seconds
            new.gpu_reserved_seconds = previous.gpu_reserved_seconds
            new.gpu_total_seconds = previous.gpu_total_seconds
            new.gpu_remaining_seconds = previous.gpu_remaining_seconds
            new.quota_refresh_time = previous.quota_refresh_time
            new.quota_checked_at = previous.quota_checked_at
        return new

    # --------------------------------------------------------------- timing
    def _apply_timing(self, key: str, st: AccountStatus) -> None:
        now = time.time()
        prev = self.tracking.get(key) or {}
        status = _canon_status(st.kernel_status)
        prev_status = _canon_status(prev.get("status") or "")
        tr = {
            "status": status,
            "queue_since": prev.get("queue_since"),
            "run_since": prev.get("run_since"),
            "active_version": prev.get("active_version"),
        }
        changed = status != prev_status
        if status == "queued":
            label_changed = bool(
                st.active_version and tr.get("active_version")
                and st.active_version != tr.get("active_version")
            )
            if prev_status not in ("queued", "unknown") or not tr.get("queue_since") or label_changed:
                tr["queue_since"] = now
                tr["run_since"] = None
                changed = True
            if st.active_version:
                if tr.get("active_version") != st.active_version:
                    changed = True
                tr["active_version"] = st.active_version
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
            if st.active_version:
                tr["active_version"] = st.active_version
        elif status == QUEUED_STALE:
            # الجلسة ما زالت queued في Kaggle لكنها عالقة: احتفظ بـ queue_since —
            # هو دليل العُلق الذي يمنعها من العودة كـ queued طازجة بمؤقّت جديد (تذبذب).
            if tr.get("run_since") is not None:
                tr["run_since"] = None
                changed = True
            if st.active_version:
                tr["active_version"] = st.active_version
        elif status in (
            "complete", "error", "cancelacknowledged", "cancelrequested",
            "newscript",
        ):
            # حالات نهائية مؤكدة من Kaggle: أوقف المؤقّتات حتى لا تستمر العدّادات للأبد.
            # أما unknown/auth_error/not_found فهي «لا نعرف» — نحتفظ بالمؤقّتات السابقة كما هي.
            if tr.get("queue_since") is not None or tr.get("run_since") is not None:
                tr["queue_since"] = None
                tr["run_since"] = None
                changed = True
            if status in ("complete", "error", "cancelacknowledged", "newscript", "unknown"):
                if tr.get("active_version") is not None:
                    tr["active_version"] = None
                    changed = True
        self.tracking[key] = tr
        if changed:
            self._save_tracking()

        hist = self.queue_history.get(key) or []
        est = float(statistics.median(hist)) if hist else float(DEFAULT_QUEUE_WAIT_SECONDS)
        st.queue_samples = len(hist)
        st.queue_last_wait_seconds = hist[-1] if hist else None
        st.queue_est_wait_seconds = est
        st.queue_position = self._queue_position_hints.get(key) if status == "queued" else None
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
