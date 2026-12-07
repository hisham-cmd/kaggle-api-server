# -*- coding: utf-8 -*-
"""
hf_setup.py  --  ينشئ ويملأ مستودع Hugging Face Dataset الخاص بالمشروع:
    hisham-cmd/kaggle-uncensored-models

يقوم بـ:
  1) إنشاء الـ Dataset repo (public) إن لم يكن موجوداً.
  2) فحص كل مستودعات GGUF المرشّحة والتأكد من وجودها فعلياً (بدون تخمين).
  3) استخراج رقع الكمّية (quants) الحقيقية وأحجامها من الـ Hub.
  4) قراءة max_position_embeddings من config.json عند توفره.
  5) بناء models.json (سجل الموديلات) + README.md ورفعهما.

التشغيل:  python hf_setup.py
"""
import json
import re
import urllib.request
import urllib.error
from huggingface_hub import HfApi

HF_TOKEN = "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"
HF_USER = "hisham-cmd"
REPO_ID = f"{HF_USER}/kaggle-uncensored-models"
API = "https://huggingface.co/api"
HUB = "https://huggingface.co"

# سقف السياق المخدوم فعلياً: KV cache صار f16 (بلا ضغط) بسبب خلل q4_0 مع qwen2،
# و32k يبقى داخل حدود VRAM لـ T4 (llama-3.1-8B ≈ 4.3GB KV + 4.9GB أوزان).
MAX_SERVING_CTX = 32768

# ----------------------------------------------------------------------------
# وصف الموديلات (مصدرها: مستودعات GGUF حقيقية موثّقة على Hugging Face)
#   hf_repo : مستودع GGUF  |  id : معرف داخلي  | ctx_fallback : طول السياق
# ----------------------------------------------------------------------------
MODELS = [
    # --- المجموعة المختارة: تدعم tool calling وتناسب T4 x 2 (كود/وكلاء) ---
    dict(id="dolphin3-8b", name="Dolphin 3.0 Llama 3.1 8B (Uncensored)", hf_repo="cognitivecomputations/dolphin3.0-llama3.1-8B-GGUF", family="llama-3.1", ctx_fallback=131072, params="8B", tags=["uncensored", "dolphin", "general", "agent", "tools"]),
    # عائلة qwen2.5: رقع K-quant معطوبة في نسخة Ollama الحالية → الافتراضي Q8_0
    dict(id="qwen2.5-coder-7b", name="Qwen2.5 Coder 7B Instruct", hf_repo="bartowski/Qwen2.5-Coder-7B-Instruct-GGUF", family="qwen2.5", ctx_fallback=32768, params="7B", tags=["coder", "agent", "tools", "general"], prefer_quants=("Q8_0", "Q6_K", "Q5_K_M")),
    dict(id="hermes-3-8b", name="Nous Hermes 3 Llama 3.1 8B", hf_repo="bartowski/Hermes-3-Llama-3.1-8B-GGUF", family="llama-3.1", ctx_fallback=131072, params="8B", tags=["uncensored", "agent", "tools", "general"]),
]

QUANT_RE = re.compile(
    r"(?:^|[-_.])(IQ\d+(?:_[A-Z0-9]+)*|Q\d+(?:_[A-Z0-9]+)*|BF16|FP16|F16)(?=(-\d{5}-of-\d{5})?\.gguf$)",
    re.IGNORECASE,
)
CANON = {"FP16": "F16"}


def _get(url, raw=False, timeout=60):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {HF_TOKEN}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read().decode("utf-8", "replace")
        return data if raw else json.loads(data)


def repo_quants(repo_id):
    """يرجع {quant: size_gb} من ملفات GGUF الفعلية في المستودع."""
    try:
        meta = _get(f"{API}/models/{repo_id}?blobs=true")
    except urllib.error.HTTPError:
        return None
    out = {}
    for s in meta.get("siblings", []):
        fn = s.get("rfilename", "")
        if not fn.lower().endswith(".gguf"):
            continue
        m = QUANT_RE.search(fn)
        if not m:
            continue
        q = m.group(1).upper()
        q = CANON.get(q, q)
        size = s.get("size") or 0
        out[q] = round(out.get(q, 0) + size / 1e9, 2)
    return out or None


def repo_context(repo_id):
    """يقرأ max_position_embeddings من config.json إن وُجد."""
    try:
        cfg = _get(f"{HUB}/{repo_id}/resolve/main/config.json")
    except Exception:
        return None
    return cfg.get("max_position_embeddings") or cfg.get("n_positions")


def main():
    api = HfApi(token=HF_TOKEN)
    # 1) إنشاء المستودع
    api.create_repo(repo_id=REPO_ID, repo_type="dataset", private=False, exist_ok=True)
    print(f"[repo] https://huggingface.co/datasets/{REPO_ID}")

    # 2) بناء السجل
    registry, skipped = {}, []
    for m in MODELS:
        quants = repo_quants(m["hf_repo"])
        if not quants:
            skipped.append(m["id"])
            print(f"  SKIP {m['id']}  ({m['hf_repo']} غير متاح/بدون GGUF)")
            continue
        ctx = min(repo_context(m["hf_repo"]) or m["ctx_fallback"], MAX_SERVING_CTX)
        pref_order = m.get("prefer_quants") or ("Q4_K_M", "Q5_K_M", "Q8_0", "F16")
        preferred = [q for q in pref_order if q in quants]
        default_q = preferred[0] if preferred else sorted(quants)[0]
        registry[m["id"]] = dict(
            id=m["id"], display_name=m["name"], params=m["params"], family=m["family"],
            context_length=ctx, tags=m["tags"], source="hf_gguf", hf_repo=m["hf_repo"],
            default_quant=default_q,
            quants=sorted(quants.keys()),
            quant_sizes_gb=dict(sorted(quants.items())),
            est_vram_gb={q: round(s * 1.2 + 0.8, 2) for q, s in quants.items() if q in ("Q2_K", "Q3_K_M", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "F16", "Q4_0", "IQ4_XS")},
        )
        print(f"  OK   {m['id']:<32} ctx={ctx:<7} quants={len(quants)} default={default_q}")

    manifest = dict(
        schema=1, owner=HF_USER, registry_repo=REPO_ID,
        description="سجل موديلات uncensored / abliterated المستخدمة في كاجل API server",
        models=registry,
    )
    with open("_models.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # 3) بطاقة المستودع README.md
    rows = ["| id | الموديل | القياس | السياق | المصدر (HF GGUF) | رقع الكمّية |", "|---|---|---|---|---|---|"]
    for e in registry.values():
        rows.append(f"| `{e['id']}` | {e['display_name']} | {e['params']} | {e['context_length']:,} | `{e['hf_repo']}` | {', '.join(e['quants'])} |")
    readme = f"""---
license: apache-2.0
task_categories:
- text-generation
language:
- en
tags:
- uncensored
- abliterated
- gguf
- ollama
- kaggle
---

# 🗂️ Kaggle Uncensored Models — Registry

سجل (Registry) لموديلات **uncensored / abliterated** الجاهزة للتشغيل عبر Ollama على كاجل.

- **الملف الرئيسي:** [`models.json`](./models.json) — يقرأه الـ Notebook تلقائياً.
- جميع المستودعات المصدرية **موثّقة فعلياً** على Hugging Face (ليست أسماء مُقدّرة).
- طريقة الجلب في الـ Notebook: `ollama pull hf.co/<repo>:<QUANT>`

## الموديلات ({len(registry)})

{chr(10).join(rows)}

## رقع الكمّية المدعومة
`Q2_K`, `Q3_K_*`, `Q4_0`, `Q4_K_M`, `Q5_K_*`, `Q6_K`, `Q8_0`, `F16`, وبعض `IQ*` (حسب المستودع).

## التخزين/الكاش
يمكن لهذا المستودع أن يعمل أيضاً كـ **كاش دائم**: يرفع الـ Notebook ملفات GGUF إلى
`models/<id>/<QUANT>/` لتسريع الجلسات اللاحقة (`mirror_to_hf` في الـ Notebook).

> ⚠️ الموديلات مملوكة لمُنشئيها على Hugging Face؛ هذا المستودع فهرس/كاش فقط.
"""
    with open("_README.md", "w", encoding="utf-8") as f:
        f.write(readme)

    # 4) الرفع
    api.upload_file(path_or_fileobj="_models.json", path_in_repo="models.json",
                    repo_id=REPO_ID, repo_type="dataset",
                    commit_message="build: verified uncensored models registry")
    api.upload_file(path_or_fileobj="_README.md", path_in_repo="README.md",
                    repo_id=REPO_ID, repo_type="dataset",
                    commit_message="docs: model registry card")
    print(f"\nOK -> https://huggingface.co/datasets/{REPO_ID}")
    print(f"models={len(registry)}  skipped={skipped}")


if __name__ == "__main__":
    main()
