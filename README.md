# kaggle-api-server

وكيل LLM احترافي يعمل داخل **Kaggle Notebook** ويوفّر **واجهة متوافقة مع OpenAI** عبر نفق عام (ngrok بنطاق ثابت أو Cloudflare)، مربوط بـ Cursor / OpenCode / أي عميل MCP.

An OpenAI-compatible LLM API server that runs on Kaggle (GPU T4 x 2) using Ollama, exposed through an ngrok/Cloudflare tunnel.

## المزايا / Features

- ✅ استدعاء الأدوات `tool_calls` (مُختبر تلقائياً قبل إعلان الجاهزية).
- ✅ سياق طويل مع هبوط تلقائي حسب VRAM.
- ✅ بروكسي مصادقة `Bearer` أمام Ollama (حماية من الاستخدام المجهول).
- ✅ مراقبة النفق وإعادة إنشائه تلقائياً + إعادة بث الرابط.
- 🗂️ **سجل موديلات على HuggingFace Dataset** مع إدارة إصدارات (يبقي القديم وينزّل الجديد).

## الملفات / Files

| الملف | الوصف |
|---|---|
| [`kaggle-api-server.ipynb`](./kaggle-api-server.ipynb) | الدفتر الأساسي (يُشغَّل على Kaggle). |
| [`build_notebook.py`](./build_notebook.py) | مولّد الدفتر — لتعديل الخلايا وإعادة البناء: `python build_notebook.py`. |
| [`kernel-metadata.json`](./kernel-metadata.json) | بيانات كيرنل Kaggle (GPU/Internet/id). |
| [`hf_setup.py`](./hf_setup.py) | تهيئة سجل الموديلات على HuggingFace Dataset. |
| [`_models.json`](./_models.json) | نموذج سجل الموديلات المحلي. |

## التشغيل على Kaggle / Run on Kaggle

1. **Accelerator**: `GPU T4 x 2` — **Internet**: `On`.
2. (اختياري) Secret باسم `NGROK_AUTH_TOKEN` مع **Attach to notebook** لاستخدام نطاق ngrok ثابت.
3. شغّل الخلايا بالترتيب، ثم انسخ رابط الـ API الظاهر في خلية النفق.

## الربط مع المستودع / GitHub Link

لربط دفتر Kaggle بهذا المستودع مباشرة:
`Kaggle Notebook → File → Link to GitHub → اختر الحساب والمستودع والفرع (main) → اختر الملف kaggle-api-server.ipynb`.

## إعدادات العميل / Client Config

```
apiBase : https://<your-tunnel>/v1
apiKey  : <Bearer key من خلية البروكسي>
model   : <MODEL_NAME>
```

> ⚠️ **تحذير أمني:** هذا المستودع عام ويحتوي على توكنات تجريبية داخل `build_notebook.py`. بدّل المفاتيح بقيمك الخاصة، ولا ترفع مفاتيح إنتاج حقيقية إلى مستودع عام.
