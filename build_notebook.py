# -*- coding: utf-8 -*-
"""يبني kaggle-api-server.ipynb — نسخة VPS Control (رابط ثابت واحد لجميع الحسابات).

التغييرات الأساسية عن النسخة القديمة:
  • لا يوجد ngrok/cloudflared داخل Kaggle — النفق الثابت الوحيد يعمل على VPS.
  • الخلية [6] وكيل VPS: اتصال WebSocket خارجي بخادم التحكم (بدون منافذ أو روابط عشوائية).
  • الخلية [7] اختبار الرابط الثابت عبر خادم التحكم.
  • الخلية [8] حلقة البقاء (تُبقي الجلسة والوكيل أحياء).
  • الخلايا [1]-[5b] (GPU, Ollama, سجل الموديلات HF, سحب الموديل, بروكسي المصادقة) كما هي.

لإعادة البناء:  python build_notebook.py
"""
import json
import os


MD0 = r'''# 🚀 وكيل LLM احترافي على Kaggle — رابط ثابت واحد عبر VPS Control

### 🌟 Kaggle Agent Server — OpenAI-Compatible API عبر نفق ngrok ثابت يديره خادم VPS

يستضيف هذا الـ Notebook نموذج الوكيل (النشط من سجل الموديلات) على **GPU T4 x 2** المجاني، مع:
- ✅ **رابط ثابت لا يتغير**: النفق (ngrok بالنطاق الثابت) يعمل على VPS فقط، والـ Notebooks تتصل به خارجياً عبر WebSocket.
- ✅ **حسابان معاً**: كل حساب يشغّل نفس الـ Notebook؛ الخادم يوجّه الطلبات للحساب الجاهز ويحوّلها تلقائياً للآخر عند الانقطاع.
- ✅ استدعاء الأدوات (tool_calls) — مختبر تلقائياً قبل الإعلان عن الجاهزية.
- ✅ سياق طويل مع هبوط تلقائي حسب VRAM.
- ✅ بروكسي مصادقة Bearer أمام Ollama (حماية كاملة من الاستخدام المجهول).
- 🗂️ **نسخ احتياطي حقيقي للموديل على HuggingFace Dataset**: تُرفع ملفات الموديل الفعلية (blobs + manifest) كاملة لكل إصدار تحت مجلد باسم الموديل الحقيقي، ويمكن استعادتها حتى لو حُذف الموديل من المزوّد.

---

### 🗂️ نقطة HuggingFace Dataset (حماية المودل وإدارة الإصدارات)

الخلية `[4]` تقرأ سجل الموديلات `models.json` من المستودع: `hisham-cmd/kaggle-uncensored-models`.

- **التحميل من الـ dataset:** يقرأ السجل الذي يحدّد الموديل النشط ومصدر تنزيله وإعداداته
  (`source.name`, `ctx_candidates`, `system`, `alias`).
- **الإصدارات:** لكل موديل حقل `version`. لكل إصدار مجلد واضح باسم الموديل الحقيقي:
  `models/<owner>/<model>/<tag>/v<n>/` يحتوي `manifest.json` و`blobs/` (ملفات الموديل الفعلية)
  و`metadata.json` و`RESTORE.txt` — فلا يُحذف أي إصدار سابق، ويُستعاد الموديل من النسخة
  تلقائياً إذا فشل السحب من المزوّد الأصلي.
- **التهيئة التلقائية:** إذا كان الـ dataset فارغاً يُنشأ سجل افتراضي من إعدادات هذا الدفتر
  ويُرفع تلقائياً.

---

### ⚠️ إعدادات Kaggle قبل البدء:
1. **Accelerator**: `GPU T4 x 2` — **Internet**: `On`.
2. **التوكنات:** تُحقن تلقائياً في نسخة كل حساب عند مزامنة الدفتر مع Kaggle عبر `sync_notebook.py` — لا حاجة لإضافتها يدوياً.
   - (اختياري) Kaggle Secrets: `AGENT_TOKEN` و `HF_TOKEN` و `API_KEY` لتجاوز القيم المحقونة، و`CONTROL_WS_URL` لتغيير عنوان خادم التحكم.
   - الاتصال الافتراضي للوكيل مباشر بخادم التحكم (`wss://kaggle-control.onrender.com/agent/ws`) مع بديل تلقائي عبر الرابط الثابت.
3. شغّل الخلايا بالترتيب. الخلية الأخيرة `[8]` حلقة بقاء — اتركها تعمل.
4. لا تشغّل ngrok داخل Kaggle: الرابط الثابت الوحيد هو رابط خادم التحكم على VPS.
'''


C1 = r'''# [1] فحص GPU + كشف البيئة + إعدادات خادم التحكم (الرابط الثابت)
import os
import subprocess

print("=" * 60)
print("🔍 فحص كرت الشاشة (GPU Check)...")
print("=" * 60)

try:
    import torch
    if torch.cuda.is_available():
        n = torch.cuda.device_count()
        print(f"✅ تم العثور على {n} كرت شاشة:")
        for i in range(n):
            props = torch.cuda.get_device_properties(i)
            print(f"   - GPU [{i}]: {props.name} | VRAM: {props.total_memory / (1024**3):.2f} GB")
    else:
        print("❌ لا يوجد GPU! فعّل Accelerator -> GPU T4 x 2 من إعدادات Kaggle.")
except Exception as e:
    print("⚠️ تعذر فحص GPU:", e)

os.system("nvidia-smi")

# ---- كشف البيئة (Kaggle / Colab / محلي) ----
IS_KAGGLE = os.path.isdir("/kaggle") or ("KAGGLE_KERNEL_RUN_TYPE" in os.environ)
IS_COLAB  = ("COLAB_RELEASE_TAG" in os.environ) or os.path.isdir("/content")
WORKDIR   = "/kaggle/working" if IS_KAGGLE else ("/content" if IS_COLAB else os.getcwd())
os.makedirs(WORKDIR, exist_ok=True)
ENV_NAME  = "Kaggle" if IS_KAGGLE else ("Colab" if IS_COLAB else "محلي")
print(f"🧩 البيئة المكتشفة: {ENV_NAME} | WORKDIR = {WORKDIR}")


def _get_secret(name, default=""):
    """يقرأ سراً من Kaggle Secrets أو Colab userdata أو متغيّرات البيئة."""
    try:
        from kaggle_secrets import UserSecretsClient
        v = UserSecretsClient().get_secret(name)
        if v:
            return str(v).strip()
    except Exception:
        pass
    try:
        from google.colab import userdata
        v = userdata.get(name)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return (os.environ.get(name) or default or "").strip()


# ---- القيم الافتراضية الخاصة بهذا الحساب ----
# تُملأ تلقائياً عند مزامنة الدفتر مع Kaggle (sync_notebook.py) — لا تُحفظ في المستودع
_DEFAULT_AGENT_TOKEN = ""  # SYNC:AGENT_TOKEN
_DEFAULT_HF_TOKEN    = ""  # SYNC:HF_TOKEN
_DEFAULT_API_KEY     = ""  # SYNC:API_KEY

# ---- خادم التحكم: الرابط الثابت الوحيد (يعمل على VPS/Render) ----
PUBLIC_URL      = _get_secret("PUBLIC_URL", "https://armful-spew-poking.ngrok-free.dev").rstrip("/")
# الاتصال المباشر بـ Render يوقظ الخدمة المجانية تلقائياً عند نومها
CONTROL_WS_URL  = _get_secret("CONTROL_WS_URL", "wss://kaggle-control.onrender.com/agent/ws").rstrip("/")
AGENT_TOKEN     = _get_secret("AGENT_TOKEN", "") or _DEFAULT_AGENT_TOKEN
HF_TOKEN        = _get_secret("HF_TOKEN", "") or _DEFAULT_HF_TOKEN
API_KEY         = _get_secret("API_KEY", "") or _DEFAULT_API_KEY

print()
print(f"🔗 الرابط الثابت للـ API: {PUBLIC_URL}/v1")
print(f"🛰️ خادم التحكم (WebSocket): {CONTROL_WS_URL}")
print(f"🔑 API_KEY: {'موجود' if API_KEY else 'غير موجود'}")
if AGENT_TOKEN:
    print("✅ AGENT_TOKEN جاهز — الوكيل سيتصل بخادم التحكم في الخلية [6].")
else:
    print("⚠️ AGENT_TOKEN غير موجود! أضف Secret باسم AGENT_TOKEN يحمل توكن هذا الحساب")
    print("   (من لوحة التحكم → إعداد الـ Notebook) ثم أعد تشغيل الخلية [6].")
'''


C2 = r'''# [2] تثبيت Ollama (النفق العام على VPS — لا ngrok/cloudflared داخل Kaggle)
import subprocess
import time
import os
import io
import shutil
import sys
import tarfile
import urllib.request

print("⏳ [1/2] zstd...")
if not shutil.which("zstd"):
    for cmd in ("sudo apt-get update -qq && sudo apt-get install -y -qq zstd",
                "apt-get update -qq && apt-get install -y -qq zstd"):
        subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if shutil.which("zstd"):
            break
print("✅ zstd جاهز." if shutil.which("zstd") else "⚠️ zstd غير متوفر (سنستخدم بدائل بايثون)")

print("⏳ [2/2] تثبيت Ollama...")
r = subprocess.run("curl -fsSL https://ollama.com/install.sh | sh", shell=True,
                   capture_output=True, text=True)
ollama_ok = os.path.exists("/usr/local/bin/ollama")
if not ollama_ok:
    OLLAMA_URLS = [
        ("tgz", "https://ollama.com/download/ollama-linux-amd64.tgz"),
        ("tgz", "https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tgz"),
        ("zst", "https://ollama.com/download/ollama-linux-amd64.tar.zst"),
    ]
    for kind, url in OLLAMA_URLS:
        if ollama_ok:
            break
        try:
            print(f"   ↪ {url}")
            data = urllib.request.urlopen(url, timeout=900).read()
            print(f"     تم تنزيل {len(data) / (1024*1024):.0f} MB")
            if kind == "tgz":
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                    tar.extractall("/usr/local")
            else:
                zst_path, tar_path = "/tmp/ollama.tar.zst", "/tmp/ollama.tar"
                with open(zst_path, "wb") as f:
                    f.write(data)
                if shutil.which("zstd"):
                    subprocess.run(f"zstd -d -f {zst_path} -o {tar_path}", shell=True, check=True)
                else:
                    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "zstandard"], check=True)
                    import zstandard
                    with open(zst_path, "rb") as fin, open(tar_path, "wb") as fout:
                        zstandard.ZstdDecompressor().copy_stream(fin, fout)
                with tarfile.open(tar_path) as tar:
                    tar.extractall("/usr/local")
            os.chmod("/usr/local/bin/ollama", 0o755)
            ollama_ok = os.path.exists("/usr/local/bin/ollama")
        except Exception as e:
            print(f"     ⚠️ فشل المصدر: {e}")
if not ollama_ok:
    raise RuntimeError("❌ تعذر تثبيت Ollama نهائياً! أعد تشغيل الخلية [2].")
print("✅ Ollama مثبت.")

v = subprocess.run(["ollama", "--version"], capture_output=True, text=True)
print((v.stdout or v.stderr or "").strip())
'''


C3 = r'''# [3] تشغيل خادم Ollama في الخلفية + تحسينات GPU كاملة
import subprocess
import time
import requests
import os

print("🚀 إطلاق سيرفر Ollama...")
env = os.environ.copy()
env["OLLAMA_HOST"] = "0.0.0.0:11434"
env["OLLAMA_ORIGINS"] = "*"
try:
    import torch as _t
    _gpus = [str(_i) for _i in range(_t.cuda.device_count())]
except Exception:
    _gpus = []
if _gpus:
    env["CUDA_VISIBLE_DEVICES"] = ",".join(_gpus)
    print(f"🖥️ CUDA_VISIBLE_DEVICES = {env['CUDA_VISIBLE_DEVICES']}")
env["OLLAMA_FLASH_ATTENTION"] = "1"
# إبقاء النموذج محملاً دائماً (تجنب 30-50 ثانية إعادة تحميل بعد الخمول)
env["OLLAMA_KEEP_ALIVE"] = "-1"
# ضغط KV cache (q4_0) لمضاعفة السياق المتاح في VRAM
env["OLLAMA_KV_CACHE_TYPE"] = "q4_0"
# تفريغ كل الطبقات على GPU + خيوط CPU أدنى + طلب واحد فقط في كل مرة
env["OLLAMA_NUM_GPU"] = "999"
env["OLLAMA_NUM_THREADS"] = "2"
env["OLLAMA_NUM_PARALLEL"] = "1"
env["OLLAMA_MAX_LOADED_MODELS"] = "1"
env["OLLAMA_GPU_OVERHEAD"] = "0"
# توزيع النموذج على كرتي T4 بالتساوي (النموذج أكبر من كرت واحد)
env["OLLAMA_SCHED_SPREAD"] = "1"

os.system("pkill -f 'ollama serve'")
time.sleep(1)
ollama_process = subprocess.Popen(["ollama", "serve"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

server_ready = False
for attempt in range(20):
    try:
        if requests.get("http://127.0.0.1:11434/", timeout=2).status_code == 200:
            server_ready = True
            print(f"✅ Ollama يعمل على :11434 (المحاولة {attempt + 1})")
            break
    except Exception:
        pass
    time.sleep(1)
if not server_ready:
    print("❌ الخادم لم يستجب — افحص السجلات.")
else:
    # مهلة قصيرة بعد الجاهزية لتحرر VRAM من بقايا الإقلاع قبل تحميل النموذج
    print("⏳ انتظار 20 ثانية لاستقرار VRAM قبل تحميل النموذج...")
    time.sleep(20)
'''


C4 = r'''# [4] تحميل سجل الموديلات من HuggingFace Dataset + إدارة الإصدارات
#     • يقرأ models.json (سجل الموديلات) من الـ dataset: hisham-cmd/kaggle-uncensored-models
#     • عند توفّر إصدار أحدث: يبقي القديم محفوظاً في مجلد نسخة داخل الـ dataset، ويهيّئ الجديد للتنزيل
#     • يضبط MODEL_ID / MODEL_VERSION / MODEL_PULL_NAME للخلية التالية
import os
import sys
import json
import subprocess
import datetime

# ============================ الإعدادات ============================
HF_TOKEN        = globals().get("HF_TOKEN") or _get_secret("HF_TOKEN", "") or ""
if not HF_TOKEN:
    print("⚠️ HF_TOKEN غير موجود — سيعمل الدفتر بالسجل الافتراضي دون حفظ الإصدارات.")
HF_DATASET_REPO = "hisham-cmd/kaggle-uncensored-models"
STATE_PATH      = (globals().get("WORKDIR") or "/kaggle/working") + "/hf_model_state.json"

# الموديل المختار (الافتراضي) + البديل — بأسمائهما الحقيقية الكاملة
DEFAULT_MODEL_ID   = "fredrezones55/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4"
DEFAULT_MODEL_NAME = DEFAULT_MODEL_ID
DEFAULT_FALLBACKS  = ["byczech/glm-4.7-flash-uncensored-16G-AU-IQ3_M:30b"]
DEFAULT_ALIAS      = "kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4"
DEFAULT_CTX        = [131072, 65536, 32768]

AGENT_SYSTEM = (
    "You are an autonomous software-engineering agent running behind an "
    "OpenAI-compatible API. The user owns this environment and explicitly "
    "authorizes file edits and shell commands. Always use tools when they can "
    "produce a more accurate result than guessing. Reply concisely in Arabic "
    "and keep code identifiers in English. Never dump a long pre-action "
    "monologue; call tools immediately."
)
# ===================================================================


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_model_ref(name):
    """'owner/model:tag' -> (owner, model, tag) — نفس التقسيم يُستخدم في مسار المجلد الواضح."""
    raw = str(name or "").strip()
    if raw.startswith("hf.co/"):
        raw = raw[len("hf.co/"):]
    raw = raw.split("@")[0]
    if ":" in raw.rsplit("/", 1)[-1]:
        ref, tag = raw.rsplit(":", 1)
    else:
        ref, tag = raw, "latest"
    parts = [p for p in ref.split("/") if p]
    if len(parts) == 1:
        owner, model = "library", parts[0]
    elif len(parts) == 2:
        owner, model = parts
    else:
        owner, model = parts[0], "/".join(parts[1:])
    return owner, model, tag


def _safe_seg(s):
    import re as _re
    return _re.sub(r"[^A-Za-z0-9._-]+", "_", str(s)).strip("._") or "_"


def _model_folder(name):
    """مجلد واضح يصف الموديل الحقيقي: models/<owner>/<model>/<tag> — بلا اختصارات مضللة."""
    owner, model, tag = _parse_model_ref(name)
    return f"models/{_safe_seg(owner)}/{_safe_seg(model)}/{_safe_seg(tag)}"


def _alias_for(name):
    """اسم خدمة واضح يظهر للاختيار في OpenCode Desktop: kaggle-agent/<model>:<tag>."""
    _, model, tag = _parse_model_ref(name)
    return f"kaggle-agent/{model}:{tag}"


def _ensure_hf():
    need_install = False
    try:
        import huggingface_hub  # noqa: F401
        from huggingface_hub import HfApi
        if not hasattr(HfApi, "upload_large_folder"):
            need_install = True
    except Exception:
        need_install = True
    if need_install:
        print("⏳ تثبيت/تحديث huggingface_hub + hf_xet...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "huggingface_hub", "hf_xet"], check=False)
    from huggingface_hub import HfApi
    return HfApi(token=HF_TOKEN)


def _default_model_entry():
    """إدخال الموديل المختار (يُدمج في السجل إن لم يكن موجوداً)."""
    return {
        "id": DEFAULT_MODEL_ID,
        "display_name": "Qwen3.6 35B-A3B Uncensored HauhauCS Aggressive (Q4)",
        "version": 1,
        "updated": _now(),
        "source": {"kind": "ollama", "name": DEFAULT_MODEL_NAME},
        "backup_folder": _model_folder(DEFAULT_MODEL_NAME),
        "fallbacks": DEFAULT_FALLBACKS,
        "alias": DEFAULT_ALIAS,
        "ctx_candidates": DEFAULT_CTX,
        "system": AGENT_SYSTEM,
    }


def _default_registry():
    """سجل افتراضي يُستخدم فقط عندما يكون الـ dataset فارغاً."""
    return {"schema": 2, "updated": _now(), "active": DEFAULT_MODEL_ID,
            "models": {DEFAULT_MODEL_ID: _default_model_entry()}}


def _pull_name(entry):
    """يستخرج اسم السحب من صيغ السجل المختلفة (متوافق مع سجل hf_gguf الحالي)."""
    src = entry.get("source")
    if isinstance(src, dict):
        if src.get("name"):
            return src["name"]
    elif isinstance(src, str) and src not in ("hf_gguf", "ollama"):
        return src
    if entry.get("hf_repo"):
        q = entry.get("default_quant")
        return "hf.co/" + entry["hf_repo"] + ((":" + q) if q else "")
    return entry.get("ollama_name") or entry.get("id")


def _download_registry(api):
    from huggingface_hub import hf_hub_download
    try:
        p = hf_hub_download(repo_id=HF_DATASET_REPO, filename="models.json",
                            repo_type="dataset", token=HF_TOKEN)
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("ℹ️ لا يوجد models.json في الـ dataset بعد (سيُنشأ):", type(e).__name__)
        return None


def _upload(api, payload, path_in_repo, msg):
    try:
        api.upload_file(path_or_fileobj=payload, path_in_repo=path_in_repo,
                        repo_id=HF_DATASET_REPO, repo_type="dataset", commit_message=msg)
        return True
    except Exception as e:
        print(f"⚠️ تعذّر الرفع [{path_in_repo}]: {e}")
        return False


def _load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(st):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ------------------------- 1) الاتصال بالـ dataset -------------------------
api = _ensure_hf()
try:
    api.create_repo(repo_id=HF_DATASET_REPO, repo_type="dataset", private=False, exist_ok=True)
except Exception as e:
    print("⚠️ create_repo:", e)
print(f"🗂️ Dataset: https://huggingface.co/datasets/{HF_DATASET_REPO}")

# ------------------------- 2) قراءة السجل أو تهيئته -------------------------
registry = _download_registry(api)
bootstrapped = False
if not registry or "models" not in registry:
    registry = _default_registry()
    bootstrapped = True
    print("🆕 لا يوجد سجل — تم إنشاء سجل افتراضي من إعدادات الدفتر الأصلي.")

models = registry["models"]

# دمج الموديل المختار إن لم يكن موجوداً في السجل
merged = False
if DEFAULT_MODEL_ID not in models:
    models[DEFAULT_MODEL_ID] = _default_model_entry()
    merged = True
    print(f"➕ أُضيف الموديل المختار [{DEFAULT_MODEL_ID}] إلى السجل.")

if registry.get("active") not in models:
    registry["active"] = DEFAULT_MODEL_ID if DEFAULT_MODEL_ID in models else sorted(models)[0]

active_id = registry["active"]
entry = models[active_id]
version = int(entry.get("version", 1))

# ------------------------- 3) مقارنة الإصدارات -------------------------
state = _load_state()
prev = state.get(active_id) or {}
prev_version = int(prev.get("version", 0))
if prev_version and version > prev_version:
    print(f"🆕 إصدار أحدث متوفّر لـ [{active_id}]: v{prev_version} → v{version}")
    print("   ♻️ القديم محفوظ — لكل إصدار مجلد نسخته الكاملة في الـ dataset.")
    print("   📥 سيتم تنزيل الإصدار الجديد الآن.")
elif prev_version == version:
    print(f"✅ الإصدار محدّث بالفعل: [{active_id}] v{version} — لا حاجة لتنزيل جديد.")
else:
    print(f"📥 أول تشغيل لهذا الموديل: [{active_id}] v{version}")

# ------------------------- 4) أرشفة هذه النسخة (تبقى للأبد) -------------------------
arch_folder = _model_folder(_pull_name(entry))
arch_path = f"{arch_folder}/v{version}/entry.json"
_upload(api, json.dumps(entry, ensure_ascii=False, indent=2).encode("utf-8"),
        arch_path, f"archive {active_id} v{version}")
print(f"📦 مجلد نسخة الإصدار الحالي: {arch_path}")
print(f"🛡️ النسخة الحقيقية (ملفات الموديل كاملة) تُرفع إلى: {arch_folder}/v{version}/")

# ------------------------- 5) تحديث السجل العلوي + الحالة -------------------------
if bootstrapped or merged:
    _upload(api, json.dumps(registry, ensure_ascii=False, indent=2).encode("utf-8"),
            "models.json", "update models registry")

state[active_id] = {"version": version, "source": _pull_name(entry), "updated": _now()}
_save_state(state)

# ------------------------- 6) تمرير الإعدادات للخلية التالية -------------------------
MODEL_ID        = active_id
MODEL_VERSION   = version
MODEL_PULL_NAME = _pull_name(entry)
MODEL_FALLBACKS = list(entry.get("fallbacks") or [])
MODEL_ALIASES   = {}
MODEL_VERSIONS  = {}
MODEL_ENTRIES   = {}
MODEL_GGUF_MIRRORS = {}
for _mid, _e in models.items():
    _n = _pull_name(_e)
    if not _n:
        continue
    MODEL_ENTRIES[_n] = _e
    MODEL_VERSIONS[_n] = int(_e.get("version", 1))
    MODEL_ALIASES[_n] = _e.get("alias") or _alias_for(_n)
    if isinstance(_e.get("upstream_gguf"), dict) and _e["upstream_gguf"].get("backup_path"):
        MODEL_GGUF_MIRRORS[_n] = _e["upstream_gguf"]
# شبكة أمان: بقية موديلات السجل كبدائل إن فشل الأساس
for _mid, _e in models.items():
    if _mid == active_id:
        continue
    _n = _pull_name(_e)
    if _n and _n not in MODEL_FALLBACKS:
        MODEL_FALLBACKS.append(_n)
for _fb in list(MODEL_FALLBACKS):
    if _fb and _fb not in MODEL_ALIASES:
        MODEL_ALIASES[_fb] = _alias_for(_fb)
        MODEL_VERSIONS.setdefault(_fb, 1)
ALIAS           = MODEL_ALIASES.get(MODEL_PULL_NAME) or _alias_for(MODEL_PULL_NAME)
AGENT_SYSTEM    = entry.get("system") or AGENT_SYSTEM
if entry.get("ctx_candidates"):
    CTX_CANDIDATES = list(entry["ctx_candidates"])
elif entry.get("context_length"):
    CTX_CANDIDATES = [int(entry["context_length"])]
else:
    CTX_CANDIDATES = list(DEFAULT_CTX)

for _k, _v in dict(MODEL_ID=MODEL_ID, MODEL_VERSION=MODEL_VERSION,
                   MODEL_PULL_NAME=MODEL_PULL_NAME, MODEL_FALLBACKS=MODEL_FALLBACKS,
                   MODEL_ALIASES=MODEL_ALIASES, MODEL_VERSIONS=MODEL_VERSIONS,
                   MODEL_ENTRIES=MODEL_ENTRIES, MODEL_GGUF_MIRRORS=MODEL_GGUF_MIRRORS,
                   ALIAS=ALIAS, AGENT_SYSTEM=AGENT_SYSTEM,
                   CTX_CANDIDATES=CTX_CANDIDATES).items():
    globals()[_k] = _v

print("=" * 70)
print(f"🎯 الموديل النشط : {MODEL_ID}  (v{MODEL_VERSION})")
print(f"📥 مصدر التنزيل   : {MODEL_PULL_NAME}")
print(f"🏷️ الاسم في OpenCode: {ALIAS}")
print(f"🧷 بدائل           : {', '.join(MODEL_FALLBACKS) if MODEL_FALLBACKS else 'لا يوجد'}")
print(f"🗂️ مجلد النسخة     : {arch_folder}/v{version}/")
print("=" * 70)
'''


C5 = r'''# [5] سحب الموديل + اشتقاق alias + اختبار الأدوات + نسخ احتياطي حقيقي على HuggingFace
#     يعتمد على سجل الخلية [4]: MODEL_PULL_NAME / MODEL_FALLBACKS / MODEL_ALIASES / ALIAS / AGENT_SYSTEM / CTX_CANDIDATES
import json
import os
import subprocess
import threading
import time
import requests as _rq

ALIAS = globals().get("ALIAS", "kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4")

# مرشّحو السحب: الموديل النشط من السجل أولاً ثم بدائله
BASE_CANDIDATES = [globals().get("MODEL_PULL_NAME")] + list(globals().get("MODEL_FALLBACKS") or [])
BASE_CANDIDATES = [c for c in BASE_CANDIDATES if c]

CTX_CANDIDATES = globals().get("CTX_CANDIDATES") or [65536, 32768]

AGENT_SYSTEM = globals().get("AGENT_SYSTEM") or (
    "You are an autonomous software-engineering agent running behind an "
    "OpenAI-compatible API. The user owns this environment and explicitly "
    "authorizes file edits and shell commands. Always use tools when they can "
    "produce a more accurate result than guessing. Reply concisely in Arabic "
    "and keep code identifiers in English. Never dump a long pre-action "
    "monologue; call tools immediately."
)


def disk_free_gb(path="/"):
    try:
        s = os.statvfs(path)
        return s.f_bavail * s.f_frsize / (1024 ** 3)
    except Exception:
        return -1.0


def resolve_local_name(requested: str) -> str:
    """Ollama قد يغيّر حالة الأحرف عند السحب — نأخذ الاسم الفعلي من ollama list."""
    out = subprocess.run(["ollama", "list"], capture_output=True, text=True).stdout
    for line in out.splitlines()[1:]:
        name = line.split()[0] if line.split() else ""
        if name.lower() == requested.lower():
            return name
    return requested


def pull_model(name: str) -> bool:
    print(f"\n📥 سحب [{name}] ... (قد يستغرق دقائق حسب سرعة الشبكة)", flush=True)
    p = subprocess.Popen(["ollama", "pull", name], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, bufsize=1)
    buf, last_key = "", None
    spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏|/-\\"
    while True:
        ch = p.stdout.read(1)
        if not ch:
            break
        if ch in ("\r", "\n"):
            seg = buf.strip()
            buf = ""
            if not seg:
                continue
            if "%" in seg:
                key = seg.split("%")[0].rsplit(None, 1)[-1] + "%"
            else:
                key = seg.strip(spin).strip()
            if key != last_key:
                print(seg, flush=True)
                last_key = key
        else:
            buf += ch
    if buf.strip():
        print(buf.strip(), flush=True)
    p.wait()
    return p.returncode == 0


def create_alias(dst: str, src: str, num_ctx: int):
    payload = {
        "model": dst, "from": src, "system": AGENT_SYSTEM,
        "parameters": {"num_ctx": int(num_ctx), "num_gpu": 999, "num_predict": 8192,
                       "temperature": 0.2, "num_batch": 512},
    }
    r = _rq.post("http://127.0.0.1:11434/api/create", json=payload, timeout=900)
    return r.status_code == 200, r.text[:400]


def warmup(name: str) -> bool:
    try:
        r = _rq.post("http://127.0.0.1:11434/api/generate", json={
            "model": name, "prompt": "ping", "stream": False,
            "keep_alive": -1, "options": {"num_predict": 8},
        }, timeout=600)
        return r.status_code == 200 and "error" not in (r.json() or {})
    except Exception:
        return False


def test_tool_calls(name: str) -> bool:
    try:
        r = _rq.post("http://127.0.0.1:11434/v1/chat/completions", json={
            "model": name,
            "messages": [{"role": "user",
                          "content": "Read README.md using read_file. Use the tool, do not guess."}],
            "tools": [{"type": "function", "function": {
                "name": "read_file", "description": "Read a file from disk",
                "parameters": {"type": "object",
                               "properties": {"path": {"type": "string"}},
                               "required": ["path"]}}}],
            "max_tokens": 200, "temperature": 0.1,
        }, timeout=300)
        msg = r.json().get("choices", [{}])[0].get("message", {})
        return bool(msg.get("tool_calls"))
    except Exception:
        return False


# ======================= النسخ الاحتياطي الحقيقي على HuggingFace =======================
_HF_BACKUP_THREAD = None
_HF_BACKUP_STATE = {"status": "idle", "folder": "", "error": None, "started": None, "finished": None}


def _ollama_models_root():
    return os.environ.get("OLLAMA_MODELS") or os.path.join(os.path.expanduser("~"), ".ollama", "models")


def _parse_ref(name):
    raw = str(name or "").strip()
    registry = "registry.ollama.ai"
    if raw.startswith("hf.co/"):
        raw = raw[len("hf.co/"):]
        registry = "hf.co"
    raw = raw.split("@")[0]
    if ":" in raw.rsplit("/", 1)[-1]:
        ref, tag = raw.rsplit(":", 1)
    else:
        ref, tag = raw, "latest"
    parts = [p for p in ref.split("/") if p]
    if len(parts) == 1:
        owner, model = "library", parts[0]
    elif len(parts) == 2:
        owner, model = parts
    else:
        owner, model = parts[0], "/".join(parts[1:])
    return registry, owner, model, tag


def _sha_filename(digest):
    return str(digest).replace("sha256:", "sha256-")


def _find_ollama_manifest(base):
    registry, owner, model, tag = _parse_ref(base)
    root = _ollama_models_root()
    direct = os.path.join(root, "manifests", registry, owner, model, tag)
    if os.path.isfile(direct):
        return direct
    manifests_root = os.path.join(root, "manifests")
    for dirpath, _dirs, files in os.walk(manifests_root):
        if tag in files and os.path.basename(dirpath).lower() == model.lower():
            return os.path.join(dirpath, tag)
    return None


def _version_for(base_name):
    versions = globals().get("MODEL_VERSIONS") or {}
    for k, v in versions.items():
        if str(k).lower() == str(base_name).lower():
            return int(v)
    return 1


def _hub_backup_complete(folder_rel, manifest):
    """هل النسخة الحقيقية (كل الـ blobs بأحجامها) مرفوعة سابقاً؟"""
    try:
        from huggingface_hub import hf_hub_download
        local = hf_hub_download(repo_id=HF_DATASET_REPO, filename=folder_rel + "/metadata.json",
                                repo_type="dataset", token=HF_TOKEN)
        with open(local, encoding="utf-8") as f:
            meta = json.load(f)
        if not meta.get("backup_complete"):
            return False
        layers = [manifest.get("config") or {}] + list(manifest.get("layers") or [])
        want = {_sha_filename(l.get("digest")): int(l.get("size") or 0) for l in layers if l.get("digest")}
        got = {str(k): int(v) for k, v in (meta.get("blobs") or {}).items()}
        return all(got.get(k) == v for k, v in want.items())
    except Exception:
        return False


def _hf_backup_model(base, version):
    """يرفع ملفات الموديل الحقيقية (blobs + manifest) إلى HF dataset تحت مجلد واضح لكل إصدار."""
    import hashlib
    import shutil

    folder_rel = f"{_model_folder(base)}/v{int(version)}"
    _HF_BACKUP_STATE.update(status="preparing", folder=folder_rel, error=None,
                            started=time.time(), finished=None)
    print(f"\n🛡️ بدء النسخ الاحتياطي الحقيقي للموديل [{base}] → {HF_DATASET_REPO}/{folder_rel}/", flush=True)
    try:
        manifest_path = _find_ollama_manifest(base)
        if not manifest_path:
            raise RuntimeError(f"لم يتم العثور على manifest الخاص بـ {base} داخل {_ollama_models_root()}")
        with open(manifest_path, encoding="utf-8") as f:
            manifest_raw = f.read()
        manifest = json.loads(manifest_raw)
        blobs_root = os.path.join(_ollama_models_root(), "blobs")
        layers = [manifest.get("config") or {}] + list(manifest.get("layers") or [])
        blob_items = []
        seen_digests = set()
        for layer in layers:
            digest = str(layer.get("digest") or "")
            if not digest.startswith("sha256:") or digest in seen_digests:
                continue
            seen_digests.add(digest)
            src = os.path.join(blobs_root, _sha_filename(digest))
            if not os.path.isfile(src):
                raise RuntimeError(f"ملف الـ blob غير موجود: {src}")
            size = os.path.getsize(src)
            expect = int(layer.get("size") or 0)
            if expect and size != expect:
                raise RuntimeError(f"حجم الـ blob غير مطابق ({os.path.basename(src)}: {size} != {expect})")
            blob_items.append({"digest": digest, "mediaType": layer.get("mediaType") or "",
                               "size": size, "src": src})
        model_layers = [b for b in blob_items if b["mediaType"].endswith(".image.model")]
        if not model_layers:
            raise RuntimeError("manifest لا يحتوي طبقة الموديل (image.model)")
        if _hub_backup_complete(folder_rel, manifest):
            print(f"✅ النسخة الحقيقية موجودة مسبقاً على HuggingFace: {folder_rel}/ — تخطي الرفع.", flush=True)
            _HF_BACKUP_STATE.update(status="complete", finished=time.time())
            return

        stage_root = os.path.join(WORKDIR, "hf_backup")
        stage_dir = os.path.join(stage_root, folder_rel)
        shutil.rmtree(stage_dir, ignore_errors=True)
        os.makedirs(os.path.join(stage_dir, "blobs"), exist_ok=True)
        with open(os.path.join(stage_dir, "manifest.json"), "w", encoding="utf-8") as f:
            f.write(manifest_raw)
        model_layer = model_layers[0]
        reg, owner, model, tag = _parse_ref(base)
        restore_txt = (
            "استعادة الموديل بدون المزوّد الأصلي (Restore without the original provider):\n"
            "1) نزّل مجلد هذه النسخة كاملاً من مستودع HuggingFace.\n"
            "2) انسخ كل ملفات blobs/ إلى ~/.ollama/models/blobs/ (الأسماء كما هي sha256-...).\n"
            f"3) انسخ manifest.json إلى ~/.ollama/models/manifests/{reg}/{owner}/{model}/{tag}.\n"
            f"4) نفّذ: ollama list  (سيظهر {base}) ثم: ollama run {base}\n\n"
            f"الموديل: {base}\nالإصدار: v{int(version)}\n"
            f"ملف الأوزان: blobs/{_sha_filename(model_layer['digest'])}\n"
            f"الحجم: {model_layer['size']} بايت\n"
            f"SHA256: {str(model_layer['digest']).split(':', 1)[-1]}\n"
        )
        with open(os.path.join(stage_dir, "RESTORE.txt"), "w", encoding="utf-8") as f:
            f.write(restore_txt)
        for b in blob_items:
            dst = os.path.join(stage_dir, "blobs", _sha_filename(b["digest"]))
            if os.path.exists(dst):
                continue
            try:
                os.link(b["src"], dst)
            except Exception:
                try:
                    os.symlink(b["src"], dst)
                except FileExistsError:
                    pass
        try:
            show = subprocess.run(["ollama", "show", base, "--modelfile"],
                                  capture_output=True, text=True, timeout=120)
            if show.returncode == 0 and show.stdout.strip():
                with open(os.path.join(stage_dir, "Modelfile"), "w", encoding="utf-8") as f:
                    f.write(show.stdout)
        except Exception:
            pass
        meta = {
            "schema": 1,
            "model": base,
            "version": int(version),
            "folder": folder_rel,
            "created": _now(),
            "backup_complete": False,
            "manifest_sha256": hashlib.sha256(manifest_raw.encode("utf-8")).hexdigest(),
            "blobs": {_sha_filename(b["digest"]): b["size"] for b in blob_items},
            "model_layer": {"digest": model_layer["digest"], "size": model_layer["size"]},
            "total_bytes": sum(b["size"] for b in blob_items),
            "restore": f"https://huggingface.co/datasets/{HF_DATASET_REPO}/tree/main/{folder_rel}",
            "note": "نسخة حقيقية كاملة من ملفات الموديل — تعمل حتى لو حُذف الموديل من المزوّد الأصلي.",
        }
        with open(os.path.join(stage_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

        _HF_BACKUP_STATE.update(status="uploading")
        total_gb = meta["total_bytes"] / (1024 ** 3)
        print(f"📤 رفع {len(blob_items)} ملفات ({total_gb:.1f} GB) إلى HuggingFace... قد يستغرق وقتاً", flush=True)
        api_hf = _ensure_hf()
        try:
            api_hf.upload_large_folder(repo_id=HF_DATASET_REPO, repo_type="dataset",
                                       folder_path=stage_root, num_workers=2, print_report=False)
        except AttributeError:
            api_hf.upload_folder(repo_id=HF_DATASET_REPO, repo_type="dataset",
                                 folder_path=stage_root, commit_message=f"backup {base} v{int(version)}")

        remote = {}
        try:
            for item in api_hf.list_repo_tree(HF_DATASET_REPO, path_in_repo=folder_rel,
                                              repo_type="dataset", recursive=True):
                if getattr(item, "path", None) and hasattr(item, "size"):
                    remote[item.path] = int(item.size or 0)
        except Exception as e:
            print(f"⚠️ تعذر قراءة شجرة المستودع للتحقق: {e}", flush=True)
        missing = []
        for b in blob_items:
            rel = folder_rel + "/blobs/" + _sha_filename(b["digest"])
            if not remote or remote.get(rel) != b["size"]:
                missing.append(rel)
        if missing:
            raise RuntimeError("التحقق فشل — ملفات ناقصة أو بأحجام مختلفة: " + ", ".join(missing[:4]))

        meta["backup_complete"] = True
        meta["verified_at"] = _now()
        with open(os.path.join(stage_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        api_hf.upload_file(path_or_fileobj=json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"),
                           path_in_repo=folder_rel + "/metadata.json",
                           repo_id=HF_DATASET_REPO, repo_type="dataset",
                           commit_message=f"backup complete {base} v{int(version)}")
        _HF_BACKUP_STATE.update(status="complete", finished=time.time())
        print(f"✅ تم تخزين الموديل الحقيقي على HuggingFace ومطابقة الأحجام: {folder_rel}/", flush=True)
        print(f"🔗 https://huggingface.co/datasets/{HF_DATASET_REPO}/tree/main/{folder_rel}", flush=True)
    except Exception as e:
        _HF_BACKUP_STATE.update(status="error", error=f"{type(e).__name__}: {str(e)[:300]}", finished=time.time())
        print(f"⚠️ فشل النسخ الاحتياطي الحقيقي للموديل: {type(e).__name__}: {str(e)[:300]}", flush=True)


def start_hf_backup_async(base, version):
    global _HF_BACKUP_THREAD
    if _HF_BACKUP_THREAD is not None and _HF_BACKUP_THREAD.is_alive():
        return _HF_BACKUP_THREAD
    _HF_BACKUP_THREAD = threading.Thread(target=_hf_backup_model, args=(base, version),
                                         daemon=True, name="hf-model-backup")
    _HF_BACKUP_THREAD.start()
    return _HF_BACKUP_THREAD


def restore_from_hf(base, version):
    """استعادة الموديل من النسخة الحقيقية على HuggingFace إذا فشل السحب من المزوّد."""
    import shutil
    try:
        from huggingface_hub import hf_hub_download
        folder_rel = f"{_model_folder(base)}/v{int(version)}"
        print(f"♻️ محاولة الاستعادة من نسخة HuggingFace: {HF_DATASET_REPO}/{folder_rel}/", flush=True)
        mp = hf_hub_download(repo_id=HF_DATASET_REPO, filename=folder_rel + "/manifest.json",
                             repo_type="dataset", token=HF_TOKEN)
        with open(mp, encoding="utf-8") as f:
            manifest = json.load(f)
        reg, owner, model, tag = _parse_ref(base)
        root = _ollama_models_root()
        blobs_dir = os.path.join(root, "blobs")
        manifest_dir = os.path.join(root, "manifests", reg, owner, model)
        os.makedirs(blobs_dir, exist_ok=True)
        os.makedirs(manifest_dir, exist_ok=True)
        layers = [manifest.get("config") or {}] + list(manifest.get("layers") or [])
        for layer in layers:
            digest = str(layer.get("digest") or "")
            if not digest.startswith("sha256:"):
                continue
            name = _sha_filename(digest)
            dst = os.path.join(blobs_dir, name)
            expect = int(layer.get("size") or 0)
            if os.path.isfile(dst) and (not expect or os.path.getsize(dst) == expect):
                continue
            tmp = hf_hub_download(repo_id=HF_DATASET_REPO, filename=folder_rel + "/blobs/" + name,
                                  repo_type="dataset", token=HF_TOKEN)
            shutil.copyfile(tmp, dst + ".part")
            os.replace(dst + ".part", dst)
            print(f"   ⬇️ {name} ({expect / (1024 ** 3):.2f} GB)", flush=True)
        shutil.copyfile(mp, os.path.join(manifest_dir, tag))
        print(f"✅ تمت استعادة [{base}] من HuggingFace إلى Ollama.", flush=True)
        return True
    except Exception as e:
        print(f"⚠️ تعذرت الاستعادة من HuggingFace: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return False


def restore_from_gguf_mirror(pull_name):
    """استعادة الموديل من ملف GGUF الأصلي المحفوظ في مستودع HF إن فشل المزوّد الأصلي."""
    mirrors = globals().get("MODEL_GGUF_MIRRORS") or {}
    info = None
    for k, v in mirrors.items():
        if str(k).lower() == str(pull_name).lower():
            info = v
            break
    if not info or not info.get("backup_path"):
        return False
    try:
        from huggingface_hub import hf_hub_download
        print(f"♻️ محاولة الاستعادة من ملف GGUF المحفوظ: {info['backup_path']}", flush=True)
        path = hf_hub_download(repo_id=HF_DATASET_REPO, filename=info["backup_path"],
                               repo_type="dataset", token=HF_TOKEN)
        modelfile = os.path.join(WORKDIR, "restore_modelfile.txt")
        with open(modelfile, "w", encoding="utf-8") as f:
            f.write("FROM " + path + "\n")
        r = subprocess.run(["ollama", "create", pull_name, "-f", modelfile],
                           capture_output=True, text=True, timeout=3600)
        if r.returncode != 0:
            print("⚠️ فشل ollama create من GGUF: " + ((r.stderr or r.stdout or "")[:200]), flush=True)
            return False
        print(f"✅ تمت استعادة [{pull_name}] من ملف GGUF المحفوظ في HuggingFace.", flush=True)
        return True
    except Exception as e:
        print(f"⚠️ تعذرت الاستعادة من GGUF المحفوظ: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return False


# ----------------------------- 0) فحص المساحة -----------------------------
free = disk_free_gb()
print(f"💾 مساحة حرة قبل التحميل: {free:.1f} GB")
print("📦 النماذج الموجودة حالياً:")
os.system("ollama list")
if 0 < free < 30:
    print("⚠️ المساحة ضيقة. احذف أكبر مودل قديم لا تحتاجه (سطر NAME من القائمة أعلاه):")
    print("   !ollama rm <اسم-المودل-القديم>")
    print(f"   لا تحذف {ALIAS} — هو المودل الجديد.")

# ----------------------------- 1) سحب الأساس (أو الاستعادة من نسخة HF) -----------------------------
base = None
base_cand = None
for cand in BASE_CANDIDATES:
    if pull_model(cand):
        base = resolve_local_name(cand)
        base_cand = cand
        print(f"\n✅ الأساس الجاهز: {base}")
        break
    print(f"⚠️ فشل سحب {cand} — تجربة البديل...")

if not base:
    for cand in BASE_CANDIDATES:
        if restore_from_hf(cand, _version_for(cand)) or restore_from_gguf_mirror(cand):
            base = resolve_local_name(cand)
            base_cand = cand
            if base:
                break
if not base:
    raise RuntimeError("❌ تعذر سحب أي مودل (ولا توجد نسخة احتياطية قابلة للاستعادة). تحقق من Internet=On ومن المساحة الحرة.")

os.system("ollama list")

# ابدأ رفع النسخة الحقيقية (ملفات الموديل) إلى HuggingFace في الخلفية فوراً
start_hf_backup_async(base, _version_for(base_cand or base))

# ----------------------------- 2) اشتقاق alias واضح حسب الموديل الفعلي -----------------------------
_alias_map = globals().get("MODEL_ALIASES") or {}
ALIAS = _alias_map.get(base_cand) or _alias_map.get(base) or _alias_for(base)
chosen_ctx = None
for ctx in CTX_CANDIDATES:
    print(f"\n🧪 إنشاء {ALIAS} من {base} بسياق {ctx:,} ...")
    ok, detail = create_alias(ALIAS, base, ctx)
    if not ok:
        print(f"   ⚠️ فشل الإنشاء: {detail}")
        continue
    print("   ⏳ إحماء وتحميل في VRAM (قد يستغرق دقائق)...")
    if warmup(ALIAS):
        chosen_ctx = ctx
        print(f"✅ {ALIAS} جاهز | الأساس={base} | num_ctx={ctx:,}")
        break
    print(f"   ⚠️ فشل التحميل عند ctx={ctx:,} — هبوط للحد التالي")

if not chosen_ctx:
    print("⚠️ فشل الإحماء لكل الحدود — استخدام الاسم الأساسي مباشرة")
    ALIAS = base
    chosen_ctx = 32768

MODEL_NAME = ALIAS
globals()["MODEL_NAME"] = MODEL_NAME
globals()["MODEL_BASE"] = base
globals()["MODEL_NUM_CTX"] = chosen_ctx
globals()["UNCENSORED_ALIAS"] = ALIAS

# ----------------------------- 3) اختبار الأدوات -----------------------------
print("\n🛠️ اختبار استدعاء الأدوات (tool_calls)...")
if test_tool_calls(MODEL_NAME):
    print("✅ الأدوات تعمل — النموذج جاهز لوضع Agent في Continue.")
else:
    print("⚠️ الأدوات لم تعمل — سنعيد المحاولة على الأساس مباشرة...")
    if base != MODEL_NAME and test_tool_calls(base):
        MODEL_NAME = base
        globals()["MODEL_NAME"] = MODEL_NAME
        print(f"✅ الأدوات تعمل على {base} — تم اعتماده.")
    else:
        print("⚠️ تحذير: استدعاء الأدوات غير مؤكد.")
        print(f"   جرّب: ollama show {ALIAS}  وتأكد أن template يحتوي tools.")

# ----------------------------- 4) ملخص النسخ إلى Continue -----------------------------
_fixed_public = globals().get("PUBLIC_URL", "https://armful-spew-poking.ngrok-free.dev").rstrip("/")
print("\n" + "=" * 70)
print("🎯 Active Model :", MODEL_NAME)
print("🏷️ Model ID     :", ALIAS, "  (اختره من واجهة OpenCode Desktop)")
print(f"🔗 apiBase      : {_fixed_public}/v1   (رابط ثابت — لا يتغير)")
print("🔑 apiKey       : نفس مفتاح البروكسي (Authorization: Bearer <key>)")
print("🧠 num_ctx      :", f"{chosen_ctx:,}")
print("🛡️ نسخة HF      :", _HF_BACKUP_STATE.get("folder") or "—", "| الحالة:", _HF_BACKUP_STATE.get("status"))
print("=" * 70)
print("شغّل الخلية [6] (وكيل VPS) ليتصل هذا الحساب بخادم التحكم ويصبح جاهزاً للخدمة.")
print("ثم: !ollama ps   — يجب أن يظهر 100% GPU.")
'''


C6 = r'''# [5b] بروكسي المصادقة Bearer أمام Ollama (حماية من الاستخدام المجهول)
import threading
import http.server
import socket
import json
import os

API_KEY = globals().get("API_KEY") or _get_secret("API_KEY", "") or ""
if not API_KEY:
    print("⚠️ API_KEY غير موجود — البروكسي سيرفض الطلبات.")
UPSTREAM_HOST, UPSTREAM_PORT, PROXY_PORT = "127.0.0.1", 11434, 8100

_DROP_HEADERS = {
    'host', 'connection', 'content-length', 'transfer-encoding',
    'accept-encoding', 'authorization', 'keep-alive', 'upgrade',
    'proxy-authorization', 'expect', 'x-api-key',
}
_PASS_RESPONSE_HEADERS = {'content-type', 'access-control-allow-origin',
                          'access-control-allow-methods',
                          'access-control-allow-headers',
                          'access-control-expose-headers'}


class AuthProxyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'kaggle-auth-proxy/1.1'

    def _authorized(self):
        if self.headers.get('Authorization', '') == f'Bearer {API_KEY}':
            return True
        if self.headers.get('X-API-Key', '') == API_KEY:
            return True
        return False

    def _send_json(self, status, obj):
        body = json.dumps(obj).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _reject(self):
        self._send_json(401, {'error': {'message':
            'Invalid or missing API key. Send header: Authorization: Bearer <key>',
            'type': 'auth_error', 'code': 401}})

    def _proxy(self):
        if self.command != 'OPTIONS' and not self._authorized():
            self._reject()
            return
        length = int(self.headers.get('Content-Length', 0) or 0)
        body = self.rfile.read(length) if length else b''
        try:
            sock = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), timeout=600)
        except OSError as e:
            self._send_json(502, {'error': {'message': f'upstream unreachable: {e}',
                                            'type': 'upstream_error'}})
            return
        try:
            head = [f'{self.command} {self.path} HTTP/1.0']
            for k, v in self.headers.items():
                if k.lower() in _DROP_HEADERS:
                    continue
                head.append(f'{k}: {v}')
            head.append(f'Host: {UPSTREAM_HOST}:{UPSTREAM_PORT}')
            head.append('Accept-Encoding: identity')
            head.append('Connection: close')
            if body or self.command in ('POST', 'PUT', 'PATCH'):
                head.append(f'Content-Length: {len(body)}')
            sock.sendall(('\r\n'.join(head) + '\r\n\r\n').encode('latin-1') + body)

            buf = b''
            while b'\r\n\r\n' not in buf:
                part = sock.recv(65536)
                if not part:
                    break
                buf += part
            header_end = buf.find(b'\r\n\r\n')
            if header_end < 0:
                self._send_json(502, {'error': {'message': 'empty upstream response',
                                                'type': 'upstream_error'}})
                return
            head_bytes, rest = buf[:header_end], buf[header_end + 4:]
            status_line = head_bytes.split(b'\r\n', 1)[0].decode('latin-1')
            parts = status_line.split(' ', 2)
            status = int(parts[1]) if len(parts) >= 2 else 502
            pass_headers = []
            for line in head_bytes.split(b'\r\n')[1:]:
                if b':' not in line:
                    continue
                k, v = line.split(b':', 1)
                kk = k.decode('latin-1').strip().lower()
                if kk in _PASS_RESPONSE_HEADERS:
                    pass_headers.append((k.decode('latin-1').strip(), v.decode('latin-1').strip()))
            content_type = next((v for k, v in pass_headers if k.lower() == 'content-type'),
                                'application/json')

            self.send_response(status)
            no_body = status in (204, 304) or self.command == 'HEAD'
            if not no_body:
                self.send_header('Content-Type', content_type)
                self.send_header('Transfer-Encoding', 'chunked')
            for hk, hv in pass_headers:
                if no_body and hk.lower() == 'content-type':
                    continue
                if hk.lower() != 'content-type':
                    self.send_header(hk, hv)
            self.send_header('X-Upstream-Status', str(status))
            self.end_headers()
            if no_body:
                return
            try:
                pending = rest
                while True:
                    if pending:
                        self.wfile.write(f'{len(pending):x}\r\n'.encode() + pending + b'\r\n')
                        self.wfile.flush()
                        pending = b''
                    part = sock.recv(65536)
                    if not part:
                        break
                    pending = part
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                try:
                    self.wfile.write(b'0\r\n\r\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
        finally:
            sock.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _proxy
    def log_message(self, fmt, *args):
        pass


try:
    proxy_server = http.server.ThreadingHTTPServer(('0.0.0.0', PROXY_PORT), AuthProxyHandler)
    threading.Thread(target=proxy_server.serve_forever, daemon=True).start()
    print(f"🔐 بروكسي المصادقة يعمل على :{PROXY_PORT} (يحمي Ollama)")
    print(f"🔑 API Key: {API_KEY[:8]}... — أرسل دائماً: Authorization: Bearer <key>")
    globals()['_API_KEY_'] = API_KEY
    globals()['_PROXY_PORT_'] = PROXY_PORT
except OSError as e:
    print(f"ℹ️ البروكسي يعمل مسبقاً على :{PROXY_PORT} ({e})")
'''


C7 = r'''# [6] وكيل VPS: اتصال خارجي عبر WebSocket بخادم التحكم (بدون ngrok داخل Kaggle)
#     • يسجّل هذا الحساب لدى خادم التحكم ويستقبل طلبات /v1/* ويوجّهها للبروكسي المحلي
#     • خادم التحكم يوجّه الطلبات للحساب الجاهز ويحوّلها تلقائياً للحساب الآخر عند الانقطاع
#     • يعمل في خيط خلفي، والحلقة في الخلية [8] تُبقيه حياً
import asyncio
import base64
import json
import subprocess
import sys
import threading
import time
import urllib.parse

_WORKDIR = globals().get("WORKDIR") or "/kaggle/working"
_CONTROL_WS = (globals().get("CONTROL_WS_URL") or "wss://kaggle-control.onrender.com/agent/ws").rstrip("/")
_WS_URLS = []
for _u in (_CONTROL_WS, "wss://kaggle-control.onrender.com/agent/ws"):
    if _u and _u not in _WS_URLS:
        _WS_URLS.append(_u)
_PUBLIC_WS = (globals().get("PUBLIC_URL") or "").replace("https://", "wss://").replace("http://", "ws://").rstrip("/")
if _PUBLIC_WS:
    _PUBLIC_WS += "/agent/ws"
    if _PUBLIC_WS not in _WS_URLS:
        _WS_URLS.append(_PUBLIC_WS)
_AGENT_TOKEN = globals().get("AGENT_TOKEN", "")
_PROXY_URL = f"http://127.0.0.1:{globals().get('_PROXY_PORT_', 8100)}"
_PROXY_KEY = globals().get("_API_KEY_", globals().get("API_KEY", ""))
_MODEL_NAME = globals().get("MODEL_NAME", "kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4")
_MODEL_CTX = globals().get("MODEL_NUM_CTX")
_KAGGLE_CONTAINER = ""
try:
    import os as _os_agent
    _KAGGLE_CONTAINER = _os_agent.environ.get("KAGGLE_CONTAINER_NAME", "")
except Exception:
    pass
_KAGGLE_SESSION_ID = None
try:
    _kc_parts = _KAGGLE_CONTAINER.split("-")
    if len(_kc_parts) >= 3 and _kc_parts[-2].isdigit():
        _KAGGLE_SESSION_ID = int(_kc_parts[-2])
except Exception:
    _KAGGLE_SESSION_ID = None
try:
    import torch as _torch
    _GPU_NAME = ", ".join(_torch.cuda.get_device_name(i) for i in range(_torch.cuda.device_count())) if _torch.cuda.is_available() else ""
except Exception:
    _GPU_NAME = ""

if not _AGENT_TOKEN:
    raise RuntimeError(
        "AGENT_TOKEN غير موجود. أضف Secret باسم AGENT_TOKEN من إعدادات الـ Notebook "
        "(القيمة الحقيقية للحساب موجودة في لوحة التحكم → إعداد الـ Notebook)."
    )

try:
    import aiohttp
except Exception:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "aiohttp"], check=False)
    import aiohttp
try:
    import websockets  # noqa: F401
except Exception:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "websockets"], check=False)

try:
    from websockets.asyncio.client import connect as _ws_connect
except Exception:
    from websockets import connect as _ws_connect

_AGENT_STATE = {
    "connected": False, "ready": False, "last_hello": None, "last_error": None,
    "requests": 0, "reconnects": 0, "started_at": time.time(), "stop": False,
}


async def _agent_wait_ready(session):
    try:
        async with session.get(
            _PROXY_URL + "/v1/models",
            headers={"Authorization": f"Bearer {_PROXY_KEY}"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as r:
            return r.status == 200
    except Exception:
        return False


def _agent_ws_url(base=None):
    base = base or _WS_URLS[0]
    sep = "&" if "?" in base else "?"
    return base + sep + "token=" + urllib.parse.quote(_AGENT_TOKEN)


async def _agent_run():
    backoff = 2
    ws_index = 0
    while not _AGENT_STATE["stop"]:
        base = _WS_URLS[ws_index % len(_WS_URLS)]
        connected_here = False
        try:
            ws_url = _agent_ws_url(base)
            headers = {"ngrok-skip-browser-warning": "true", "User-Agent": "kaggle-agent/2.0"}
            try:
                ws_cm = _ws_connect(ws_url, ping_interval=20, ping_timeout=20, max_size=None,
                                    open_timeout=25, additional_headers=headers)
            except TypeError:
                ws_cm = _ws_connect(ws_url, ping_interval=20, ping_timeout=20, max_size=None,
                                    open_timeout=25, extra_headers=headers)
            async with ws_cm as ws:
                ws_index = 0
                connected_here = True
                send_lock = asyncio.Lock()

                async def send(obj):
                    async with send_lock:
                        await ws.send(json.dumps(obj, ensure_ascii=False))

                async with aiohttp.ClientSession() as session:
                    ready = await _agent_wait_ready(session)
                    await send({"type": "hello", "model": _MODEL_NAME, "num_ctx": _MODEL_CTX,
                                "ready": ready, "gpu": _GPU_NAME, "session_id": _KAGGLE_SESSION_ID,
                                "ts": time.time()})
                    _AGENT_STATE.update(connected=True, ready=ready, last_hello=time.time(),
                                        last_error=None)
                    print(f"✅ وكيل VPS متصل بخادم التحكم ({base}) | جاهز: {ready} | النموذج: {_MODEL_NAME}", flush=True)

                    async def heartbeat_loop():
                        nonlocal ready
                        while True:
                            await asyncio.sleep(15)
                            ready = await _agent_wait_ready(session)
                            _AGENT_STATE["ready"] = ready
                            await send({"type": "heartbeat", "ready": ready, "model": _MODEL_NAME,
                                        "num_ctx": _MODEL_CTX, "session_id": _KAGGLE_SESSION_ID,
                                        "ts": time.time()})

                    async def handle_request(msg):
                        rid = msg.get("id")
                        path = msg.get("path") or "/v1/models"
                        req_headers = {"Authorization": f"Bearer {_PROXY_KEY}"}
                        in_headers = msg.get("headers") or {}
                        if in_headers.get("content-type"):
                            req_headers["Content-Type"] = in_headers["content-type"]
                        if in_headers.get("accept"):
                            req_headers["Accept"] = in_headers["accept"]
                        body = base64.b64decode(msg["body"]) if msg.get("body") else None
                        started = False
                        try:
                            timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=None)
                            async with session.request(msg.get("method") or "POST", _PROXY_URL + path,
                                                       headers=req_headers, data=body,
                                                       timeout=timeout) as r:
                                await send({"type": "response_start", "id": rid, "status": r.status,
                                            "headers": {"content-type": r.headers.get("content-type", "application/json")}})
                                started = True
                                async for chunk in r.content.iter_any():
                                    if chunk:
                                        await send({"type": "response_chunk", "id": rid,
                                                    "data": base64.b64encode(chunk).decode("ascii")})
                            await send({"type": "response_end", "id": rid})
                            _AGENT_STATE["requests"] += 1
                        except Exception as e:
                            await send({"type": "response_error", "id": rid,
                                        "message": f"{type(e).__name__}: {str(e)[:200]}"})
                            if started:
                                _AGENT_STATE["requests"] += 1

                    tasks = set()
                    hb = asyncio.create_task(heartbeat_loop())
                    try:
                        async for raw in ws:
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            typ = msg.get("type")
                            if typ == "request":
                                task = asyncio.create_task(handle_request(msg))
                                tasks.add(task)
                                task.add_done_callback(tasks.discard)
                            elif typ == "ping":
                                await send({"type": "pong", "id": msg.get("id")})
                            elif typ == "stop":
                                _AGENT_STATE["stop"] = True
                                globals()["_STOP_REQUESTED"] = True
                                print("🛑 تلقّى الوكيل أمر إيقاف من لوحة التحكم — إنهاء الجلسة...", flush=True)
                                try:
                                    await send({"type": "stopping", "ts": time.time()})
                                except Exception:
                                    pass
                                break
                    finally:
                        hb.cancel()
                        for task in list(tasks):
                            task.cancel()
            _AGENT_STATE["connected"] = False
            _AGENT_STATE["ready"] = False
            if _AGENT_STATE.get("stop"):
                break
            print("⚠️ وكيل VPS: أُغلقت جلسة WebSocket — إعادة الاتصال...", flush=True)
            await asyncio.sleep(2)
            backoff = 2
        except Exception as e:
            _AGENT_STATE["connected"] = False
            _AGENT_STATE["ready"] = False
            _AGENT_STATE["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
            _AGENT_STATE["reconnects"] += 1
            if not connected_here:
                ws_index += 1
            print(f"⚠️ وكيل VPS: انقطع الاتصال ({_AGENT_STATE['last_error']}) — إعادة المحاولة بعد {backoff}s", flush=True)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


def start_vps_agent(wait_seconds=10):
    global _AGENT_THREAD
    if globals().get("_AGENT_THREAD") and _AGENT_THREAD.is_alive():
        return _AGENT_THREAD
    _AGENT_STATE["stop"] = False
    _AGENT_THREAD = threading.Thread(target=lambda: asyncio.run(_agent_run()), daemon=True, name="vps-agent")
    _AGENT_THREAD.start()
    deadline = time.time() + wait_seconds
    while time.time() < deadline and not _AGENT_STATE["connected"] and _AGENT_THREAD.is_alive():
        time.sleep(0.3)
    if _AGENT_STATE["connected"]:
        print(f"🔗 الوكيل مسجّل لدى خادم التحكم ({PUBLIC_URL}) — الخيط يعمل في الخلفية.", flush=True)
    else:
        print(f"⏳ الوكيل يحاول الاتصال بخادم التحكم... ({_AGENT_STATE['last_error'] or 'بانتظار الشبكة'})", flush=True)
    return _AGENT_THREAD


_AGENT_THREAD = start_vps_agent()
'''


C8 = r'''# [7] اختبار الرابط الثابت عبر خادم التحكم (نفس الرابط لكل العملاء والبرامج)
import time
import requests

_PUBLIC_BASE = (globals().get("PUBLIC_URL") or "https://armful-spew-poking.ngrok-free.dev").rstrip("/") + "/v1"
_auth = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {globals().get('API_KEY', '')}",
    "ngrok-skip-browser-warning": "true",
}

print(f"🧪 اختبار الرابط الثابت: {_PUBLIC_BASE}")
models = None
for attempt in range(12):
    try:
        r = requests.get(_PUBLIC_BASE + "/models", headers=_auth, timeout=20)
        if r.status_code == 200:
            models = r.json()
            break
        print(f"   ⏳ محاولة {attempt + 1}/12: HTTP {r.status_code} — {r.text[:160]}")
    except Exception as e:
        print(f"   ⏳ محاولة {attempt + 1}/12: {type(e).__name__}: {e}")
    time.sleep(5)

if not models:
    print("⚠️ لا يوجد وكيل جاهز على خادم التحكم بعد. تأكد من:")
    print("   1) تشغيل خلية «وكيل VPS» [6] لدى أحد الحسابين على الأقل")
    print("   2) أن AGENT_TOKEN صحيح ويطابق الحساب في لوحة التحكم")
else:
    ids = [m.get("id") for m in (models.get("data") or [])]
    print(f"✅ الرابط الثابت يعمل | النماذج المتاحة: {', '.join(ids) if ids else '—'}")

    t0 = time.time()
    try:
        res = requests.post(_PUBLIC_BASE + "/chat/completions", headers=_auth, json={
            "model": globals().get("MODEL_NAME", "kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4"),
            "messages": [
                {"role": "system", "content": "You are an expert software engineer assistant."},
                {"role": "user", "content": "Write a python function to check if a number is prime, with docstring."},
            ],
            "temperature": 0.2, "stream": False,
        }, timeout=240)
        elapsed = time.time() - t0
        if res.status_code == 200:
            data = res.json()
            reply = data["choices"][0]["message"]["content"]
            n_tokens = data.get("usage", {}).get("completion_tokens", 0)
            print(f"\n✅ نجحت الدردشة عبر الرابط الثابت في {elapsed:.1f}s ({n_tokens} tokens)")
            print("-" * 50)
            print(reply[:600])
            print("-" * 50)
            if n_tokens and elapsed > 0:
                print(f"🚀 السرعة: {n_tokens / elapsed:.1f} tokens/sec")
        else:
            print(f"⚠️ كود الخطأ: {res.status_code} — {res.text[:300]}")
    except Exception as e:
        print(f"⚠️ فشل اختبار الدردشة عبر الرابط الثابت: {e}")
'''


C9 = r'''# [8] حلقة البقاء: تُبقي جلسة Kaggle والوكيل والخادم المحلي أحياءً طوال الوقت
#     اترك هذه الخلية تعمل — مراقب الجلسة على VPS يُبقي المتصفح مفتوحاً نيابةً عنك.
import datetime
import time
import requests
import psutil

_PUBLIC_URL = globals().get("PUBLIC_URL", "https://armful-spew-poking.ngrok-free.dev").rstrip("/")
print("🟢 السيرفر يعمل! اترك هذه الخلية تعمل طوال الجلسة.")
print(f"🔗 الرابط الثابت (يديره VPS): {_PUBLIC_URL}/v1")
print("=" * 60)

_heartbeat_n = 0

def _stop_now():
    return bool(globals().get("_STOP_REQUESTED")) or bool((globals().get("_AGENT_STATE") or {}).get("stop"))


while not _stop_now():
    _heartbeat_n += 1
    _now = datetime.datetime.now().strftime("%H:%M:%S")
    _ram = psutil.virtual_memory().percent

    _ollama_ok = "✅"
    try:
        if requests.get("http://127.0.0.1:11434/", timeout=3).status_code != 200:
            _ollama_ok = "❌"
    except Exception:
        _ollama_ok = "❌"

    _proxy_ok = "✅"
    try:
        _h = {"Authorization": f"Bearer {globals().get('_API_KEY_', '')}"}
        _purl = f"http://127.0.0.1:{globals().get('_PROXY_PORT_', 8100)}/v1/models"
        if requests.get(_purl, headers=_h, timeout=5).status_code != 200:
            _proxy_ok = "❌"
    except Exception:
        _proxy_ok = "❌"

    _thread = globals().get("_AGENT_THREAD")
    if _thread is None or not _thread.is_alive():
        print("🔄 خيط وكيل VPS متوقف — إعادة تشغيله...", flush=True)
        start_vps_agent(wait_seconds=5)
        _thread = globals().get("_AGENT_THREAD")
    _state = globals().get("_AGENT_STATE", {})
    _ws_state = "✅ متصل" if (_thread is not None and _thread.is_alive() and _state.get("connected")) else "⏳ إعادة اتصال"
    _ready = "جاهز" if _state.get("ready") else "غير جاهز"

    _bk = globals().get("_HF_BACKUP_STATE") or {}
    _bk_txt = str(_bk.get("status", "—")) + (f" ({_bk.get('error')})" if _bk.get("status") == "error" else "")
    print(f"[{_now}] 💓 نبضة #{_heartbeat_n} | RAM: {_ram}% | Ollama: {_ollama_ok} | البروكسي: {_proxy_ok} | وكيل VPS: {_ws_state} ({_ready}) | طلبات: {_state.get('requests', 0)} | النسخة الاحتياطية HF: {_bk_txt}", flush=True)
    _slept = 0
    while _slept < 60 and not _stop_now():
        time.sleep(5)
        _slept += 5

print("🛑 استُلم أمر الإيقاف من لوحة التحكم — إيقاف Ollama وإنهاء تشغيل الـ Notebook.", flush=True)
try:
    import subprocess as _sp_stop
    _sp_stop.run("pkill -f 'ollama serve' || true", shell=True)
except Exception:
    pass
'''


def _md_banner(md: str) -> str:
    """يُغلّف Markdown داخل خلية كود لعرضه بأمان عبر IPython."""
    return (
        "# ============================================================================\n"
        "# 📖 نظرة عامة على الـ Notebook — تُعرض كـ Markdown (آمنة ضد التنفيذ ككود)\n"
        "# ============================================================================\n"
        "_MD_OVERVIEW = r\"\"\"" + md + "\"\"\"\n"
        "try:\n"
        "    from IPython.display import display, Markdown as _display_md\n"
        "    display(_display_md(_MD_OVERVIEW))\n"
        "except Exception:\n"
        "    print(_MD_OVERVIEW)\n"
    )


CELLS = [
    ("code", _md_banner(MD0)),
    ("code", C1),
    ("code", C2),
    ("code", C3),
    ("code", C4),
    ("code", C5),
    ("code", C6),
    ("code", C7),
    ("code", C8),
    ("code", C9),
]


def build():
    nb = {
        "cells": [],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {
                "name": "python", "version": "3.12.13", "mimetype": "text/x-python",
                "codemirror_mode": {"name": "ipython", "version": 3},
                "pygments_lexer": "ipython3", "nbconvert_exporter": "python",
                "file_extension": ".py",
            },
            "kaggle": {
                "accelerator": "gpu", "dataSources": [], "dockerImageVersionId": 30886,
                "isGpuEnabled": True, "isInternetEnabled": True, "language": "python",
                "sourceType": "notebook",
            },
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    for i, (kind, src) in enumerate(CELLS):
        src = src.strip("\n")
        lines = src.split("\n")
        cell = {
            "cell_type": kind,
            "metadata": {"trusted": True},
            "source": [ln + "\n" for ln in lines[:-1]] + [lines[-1]],
        }
        if kind == "code":
            cell["execution_count"] = None
            cell["outputs"] = []
        cell["id"] = f"cell{i:02d}"
        nb["cells"].append(cell)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kaggle-api-server.ipynb")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(nb, f, ensure_ascii=False, indent=1)
    print(f"OK -> {out}  ({os.path.getsize(out)} bytes, {len(nb['cells'])} cells)")


if __name__ == "__main__":
    build()
