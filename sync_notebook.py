# -*- coding: utf-8 -*-
"""مزامنة دفتر الوكيل مع Kaggle مع حقن مفاتيح الحساب في نسخته الخاصة.

- يقرأ الدفتر من kaggle-api-server.ipynb (المولّد بـ build_notebook.py).
- يحقن القيم الافتراضية الخاصة بالحساب (AGENT_TOKEN / HF_TOKEN / API_KEY) في
  نص الدفتر قبل رفعه إلى Kaggle فقط؛ لا تُكتب هذه القيم في أي ملف داخل المستودع.
- يرسل SaveKernel مع إعدادات GPU + Internet + private.
- للتحقق من عدم وجود سر داخل ملفات المستودع: شغّل build_notebook.py مرة أخرى
  بعد المزامنة؛ القيم المحقونة تبقى في Kaggle فقط.

الاستخدام:
    uv run --project control python sync_notebook.py acc1 QUICK_SAVE
    uv run --project control python sync_notebook.py acc2 SAVE_AND_RUN_ALL
    uv run --project control python sync_notebook.py all QUICK_SAVE
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
NOTEBOOK = ROOT / "kaggle-api-server.ipynb"
META_FILE = ROOT / "kernel-metadata.json"
PULL_URL = "https://www.kaggle.com/api/v1/kernels/pull"
SAVE_URL = "https://api.kaggle.com/v1/kernels.KernelsApiService/SaveKernel"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)
EXECUTIONS = ("QUICK_SAVE", "SAVE_AND_RUN_ALL")
STATUS_URL = "https://www.kaggle.com/api/v1/kernels/status"
ACTIVE_STATUSES = {"queued", "running", "cancelrequested"}


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for raw in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def _set_default(src: str, marker: str, value: str) -> str:
    pattern = re.compile(rf'(?m)^(_DEFAULT_{marker}\s*=\s*)""(\s*# SYNC:{marker})$')
    new_src, count = pattern.subn(lambda m: f"{m.group(1)}{json.dumps(value)}{m.group(2)}", src)
    if count != 1:
        raise RuntimeError(f"marker SYNC:{marker} not found exactly once (count={count})")
    return new_src


def build_injected_notebook(env: dict[str, str], index: int) -> dict:
    """تحميل الدفتر من المستودع وحقن مفاتيح الحساب في الذاكرة فقط."""
    values = {
        "AGENT_TOKEN": env.get(f"KAGGLE_ACC{index}_AGENT_TOKEN", ""),
        "HF_TOKEN": env.get("HF_TOKEN", ""),
        "API_KEY": env.get("API_KEY", ""),
    }
    for name, value in values.items():
        if not value:
            raise RuntimeError(f"missing value for {name} (account {index})")

    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    pending = dict(values)
    for cell in nb.get("cells") or []:
        src = cell.get("source")
        if isinstance(src, list):
            src = "".join(src)
        cell_text = str(src or "")
        for name in list(pending):
            if f"# SYNC:{name}" in cell_text:
                cell_text = _set_default(cell_text, name, pending.pop(name))
        if cell.get("cell_type") == "code":
            try:
                compile(cell_text, f"cell-{cell.get('id')}", "exec")
            except SyntaxError as e:
                raise RuntimeError(f"syntax error in cell {cell.get('id')}: {e}") from e
            cell["outputs"] = []
        cell["source"] = cell_text
    if pending:
        raise RuntimeError(f"markers not found: {sorted(pending)}")
    return nb


def remote_metadata(client: httpx.Client, username: str, token: str, slug: str, title_fallback: str) -> dict:
    try:
        r = client.get(
            PULL_URL,
            params={"userName": username, "kernelSlug": slug},
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": UA,
                "Accept": "application/json",
            },
        )
        if r.status_code == 200:
            md = (r.json() or {}).get("metadata") or {}
            if md:
                shape = str(md.get("machineShape") or "").strip()
                if shape.lower() in ("none", "null"):
                    shape = ""
                return {
                    "title": md.get("title") or title_fallback,
                    "language": md.get("language") or "python",
                    "kernelType": md.get("kernelType") or "notebook",
                    "machineShape": shape,
                    "datasetDataSources": md.get("datasetDataSources") or [],
                    "kernelDataSources": md.get("kernelDataSources") or [],
                    "competitionDataSources": md.get("competitionDataSources") or [],
                    "modelDataSources": md.get("modelDataSources") or [],
                    "categoryIds": md.get("categoryIds") or [],
                }
    except Exception:
        pass
    return {
        "title": title_fallback,
        "language": "python",
        "kernelType": "notebook",
        "machineShape": "",
        "datasetDataSources": [],
        "kernelDataSources": [],
        "competitionDataSources": [],
        "modelDataSources": [],
        "categoryIds": [],
    }


def sync_account(env: dict[str, str], index: int, execution: str) -> bool:
    if execution not in EXECUTIONS:
        raise SystemExit(f"execution must be one of {EXECUTIONS}")
    username = env.get(f"KAGGLE_ACC{index}_USERNAME", "")
    token = env.get(f"KAGGLE_ACC{index}_TOKEN", "")
    slug = env.get(f"KAGGLE_ACC{index}_SLUG", "")
    if not (username and token and slug):
        raise RuntimeError(f"account {index} is not fully configured in .env")

    default_meta = {}
    try:
        default_meta = json.loads(META_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        pass
    fallback_title = (
        default_meta.get("title")
        if default_meta.get("id") == f"{username}/{slug}"
        else slug.replace("-", " ").title()
    ) or slug

    nb = build_injected_notebook(env, index)
    text = json.dumps(nb, ensure_ascii=False)
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": UA,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=90.0, follow_redirects=True) as client:
        if execution == "SAVE_AND_RUN_ALL":
            st = client.get(STATUS_URL, params={"userName": username, "kernelSlug": slug}, headers=headers)
            current = ""
            if st.status_code == 200:
                current = str((st.json() or {}).get("status") or "").lower()
            if current in ACTIVE_STATUSES:
                print(f"[acc{index}] {username}/{slug}: توجد جلسة سابقة ({current}) — لن يُنشأ تشغيل جديد. أوقفها أولاً.")
                return False
        md = remote_metadata(client, username, token, slug, fallback_title)
        payload = {
            "slug": f"{username}/{slug}",
            "newTitle": md["title"],
            "text": text,
            "language": md["language"],
            "kernelType": md["kernelType"],
            "isPrivate": True,
            "enableGpu": True,
            "enableTpu": False,
            "enableInternet": True,
            "kernelExecutionType": execution,
        }
        # GPU T4 x2 هو الشكل الافتراضي لحسابات Kaggle المجانية
        payload["machineShape"] = md.get("machineShape") or "NvidiaTeslaT4"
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
        r = client.post(SAVE_URL, json=payload, headers=headers)
    try:
        body = r.json() or {}
    except Exception:
        body = {}
    ok = r.status_code == 200 and not body.get("error")
    ver = body.get("versionNumber") or body.get("versionNumberNullable")
    extra = ""
    if not ok:
        err = body.get("error") or (body.get("message") if isinstance(body, dict) else "") or r.text[:200]
        extra = f" — {str(err)[:200]}"
    print(f"[acc{index}] {username}/{slug}: HTTP {r.status_code} version={ver} execution={execution} ok={ok}{extra}")
    return bool(ok)


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("acc1", "acc2", "all"):
        print(__doc__)
        return 2
    execution = sys.argv[2] if len(sys.argv) > 2 else "QUICK_SAVE"
    env = load_env()
    targets = [1, 2] if sys.argv[1] == "all" else [int(sys.argv[1][-1])]
    ok = True
    for index in targets:
        ok = sync_account(env, index, execution) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
