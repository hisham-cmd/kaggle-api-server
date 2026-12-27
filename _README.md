---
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

# 🗂️ Kaggle Uncensored Models — Registry + Real Backups

سجل (Registry) لموديلات **uncensored / abliterated** الجاهزة للتشغيل عبر Ollama على كاجل،
مع **نسخ احتياطية حقيقية** لملفات الموديل كاملةً على Hugging Face.

- **الملف الرئيسي:** [`models.json`](./models.json) — يقرأه الـ Notebook تلقائياً.
- **الموديل النشط:** `fredrezones55/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4`
- **الاسم في OpenCode Desktop:** `kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4`
- **البديل:** `byczech/glm-4.7-flash-uncensored-16G-AU-IQ3_M:30b`

## 📁 تسمية المجلدات (واضحة — ليست اختصارات)

```
models/<owner>/<model>/<tag>/v<n>/
  manifest.json     # manifest الأصلي من Ollama
  blobs/            # ملفات الموديل الفعلية (sha256-…) — ليست مجرد معلومات
  metadata.json     # تفاصيل الإصدار + الأحجام + backup_complete
  Modelfile         # نسخة من Modelfile إن توفرت
  RESTORE.txt       # خطوات الاستعادة بدون المزوّد الأصلي
  entry.json        # إدخال السجل لهذا الإصدار
```

أمثلة:
- `models/fredrezones55/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive/Q4/v2/`
- `models/byczech/glm-4.7-flash-uncensored-16G-AU-IQ3_M/30b/v1/`

## 🛡️ التخزين الحقيقي والاستعادة

- الـ Notebook يسحب الموديل من المزوّد (`ollama pull`) ثم يرفع **ملفات الـ blobs الفعلية + manifest**
  إلى هذا المستودع تحت مجلد الإصدار المطابق، ويتحقق من الأحجام بعد الرفع.
- **لكل إصدار جديد** (`version` في `models.json`) مجلد `v<n>` مستقل — الإصدارات القديمة تبقى محفوظة.
- إذا حُذف الموديل من المزوّد أو فشل سحبه، يستعيده الـ Notebook تلقائياً من النسخة الموجودة هنا
  (`restore_from_hf`) ويعمل بدون إنترنت من المزوّد الأصلي.
- للاستعادة اليدوية: انسخ `blobs/*` إلى `~/.ollama/models/blobs/` و`manifest.json` إلى
  `~/.ollama/models/manifests/registry.ollama.ai/<owner>/<model>/<tag>` ثم `ollama list`.

> ⚠️ الموديلات مملوكة لمُنشئيها الأصليين؛ هذا المستودع يحتفظ بنسخة احتياطية لاستمرارية الخدمة.
