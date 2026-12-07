# 🚀 تحسينات Kaggle Agent Server

## ملخص التحسينات الجديدة

### 1. تخزين الموديل على Hugging Face Dataset ⭐

**لماذا Hugging Face وليس Kaggle؟**

| المعيار | Hugging Face | Kaggle |
|---------|-------------|--------|
| التخزين المجاني | غير محدود (public) | 200GB فقط |
| سرعة التحميل | عالية + caching | أبطأ |
| سهولة الاستخدام | `huggingface_hub` بسيط | API معقد |
| المجتمع LLM | الأكبر عالمياً | أقل تركيزاً |
| Rate Limits | معتدل جداً | أكثر صرامة |

### 2. خطوات الإعداد (مرة واحدة)

#### الخطوة 1: إنشاء Dataset على Hugging Face

```bash
# تثبيت الأدوات
pip install huggingface_hub kaggle

# تسجيل الدخول
huggingface-cli login
# أو أدخل التوكن يدوياً عند الطلب
```

#### الخطوة 2: تحميل الموديل محلياً ثم رفعه

```python
from huggingface_hub import HfApi, snapshot_download
import os

api = HfApi()

# 1. تحميل الموديل من Ollama أولاً (مرة واحدة)
# ollama pull qwen3:32k

# 2. تحميل الملفات من مجلد Ollama
ollama_models = "/root/.ollama/models"
dataset_repo = "your-username/qwen3-uncensored-dataset"

# 3. إنشاء Dataset جديد على Hugging Face
# https://huggingface.co/new → اختر Datasets → اسم: qwen3-uncensored-dataset

# 4. رفع الملفات
api.upload_folder(
    folder_path=ollama_models,
    repo_id=dataset_repo,
    repo_type="dataset",
    ignore_patterns=["*.txt"],  # تجاهل ملفات النص الصغيرة
)
```

#### الخطوة 3: إضافة المتغيرات البيئية في Kaggle

في إعدادات الـ Notebook (Settings):
- `HF_TOKEN`: توكن Hugging Face الخاص بك (hf_xxxxxxx)
- `HF_DATASET_REPO`: اسم المستودع (مثال: `your-username/qwen3-uncensored-dataset`)

### 3. آلية العمل الجديدة

```
┌─────────────────────────────────────────────────────┐
│                  Kaggle Notebook                     │
├─────────────────────────────────────────────────────┤
│                                                      │
│  [1] فحص GPU                                       │
│  [2] تثبيت Ollama + النفق                           │
│  [3] تشغيل Ollama server                          │
│  [4] تحميل الموديل ← الجدة!                        │
│       │                                              │
│       ├─ Hugging Face Dataset (أسرع ✅)             │
│       │   └─ snapshot_download()                    │
│       │                                              │
│       └─ Ollama Hub fallback (أبطأ ⚠️)              │
│           └─ ollama pull                            │
│                                                      │
│  [5] نفق ngrok/cloudflared + بروكسي auth            │
│  [6] اختبار API                                    │
│  [7] مراقبة مستمرة                                 │
│                                                      │
└─────────────────────────────────────────────────────┘
```

### 4. مزايا التخزين على Hugging Face

1. **تجنب الحظر**: الموديل محفوظ في dataset خاص بك - لا يعتمد على Ollama Hub
2. **سرعة التحميل**: تحميل مباشر من HF بدلاً من انتظار Ollama Hub
3. **نسخ احتياطي**: يمكنك رفع نسخ متعددة (qwen3:32k, qwen3-coder:30b, etc.)
4. **مشاركة سهلة**: أي شخص يمكنه تحميل الموديل بـ `snapshot_download()`
5. **تخزين دائم**: لا يتأثر بإيقاف Ollama Hub أو تغيير سياساته

### 5. نصائح للرفع

```python
# رفع ملفات GGUF فقط (أصغر حجماً)
api.upload_file(
    path_or_fileobj="./qwen3-32k-Q4_K_M.gguf",
    path_in_repo="qwen3-32k-Q4_K_M.gguf",
    repo_id="your-username/qwen3-uncensored-dataset",
    repo_type="dataset",
)

# أو رفع مجلد كامل
api.upload_folder(
    folder_path="./models/",
    repo_id="your-username/qwen3-uncensored-dataset",
    repo_type="dataset",
)
```

### 6. تحديثات مستقبلية مقترحة

- [ ] إضافة دعم لـ multiple models (تبديل بين الموديلات)
- [ ] إضافة نظام cache محلي لتجنب إعادة التحميل
- [ ] إضافة health check تلقائي للموديل
- [ ] دعم quantization مختلف (Q4, Q8, FP16)
- [ ] إضافة logging متقدم للأداء
