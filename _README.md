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

# 🗂️ Kaggle Uncensored Models — Registry

سجل (Registry) لموديلات **uncensored / abliterated** الجاهزة للتشغيل عبر Ollama على كاجل.

- **الملف الرئيسي:** [`models.json`](./models.json) — يقرأه الـ Notebook تلقائياً.
- جميع المستودعات المصدرية **موثّقة فعلياً** على Hugging Face (ليست أسماء مُقدّرة).
- طريقة الجلب في الـ Notebook: `ollama pull hf.co/<repo>:<QUANT>`

## الموديلات (3)

| id | الموديل | القياس | السياق | المصدر (HF GGUF) | رقع الكمّية |
|---|---|---|---|---|---|
| `dolphin3-8b` | Dolphin 3.0 Llama 3.1 8B (Uncensored) | 8B | 32,768 | `cognitivecomputations/dolphin3.0-llama3.1-8B-GGUF` | F16, Q2_K, Q3_K, Q3_K_L, Q3_K_M, Q3_K_S, Q4_0, Q4_1, Q4_K, Q4_K_M, Q4_K_S, Q5_0, Q5_1, Q5_K, Q5_K_M, Q5_K_S, Q6_K, Q8_0 |
| `qwen2.5-coder-7b` | Qwen2.5 Coder 7B Instruct | 7B | 32,768 | `bartowski/Qwen2.5-Coder-7B-Instruct-GGUF` | F16, IQ2_M, IQ3_M, IQ3_XS, IQ4_XS, Q2_K, Q2_K_L, Q3_K_L, Q3_K_M, Q3_K_S, Q3_K_XL, Q4_0, Q4_0_4_4, Q4_0_4_8, Q4_0_8_8, Q4_K_L, Q4_K_M, Q4_K_S, Q5_K_L, Q5_K_M, Q5_K_S, Q6_K, Q6_K_L, Q8_0 |
| `hermes-3-8b` | Nous Hermes 3 Llama 3.1 8B | 8B | 32,768 | `bartowski/Hermes-3-Llama-3.1-8B-GGUF` | IQ2_M, IQ3_M, IQ3_XS, IQ4_XS, Q2_K, Q2_K_L, Q3_K_L, Q3_K_M, Q3_K_S, Q3_K_XL, Q4_K_L, Q4_K_M, Q4_K_S, Q5_K_L, Q5_K_M, Q5_K_S, Q6_K, Q6_K_L, Q8_0 |

## رقع الكمّية المدعومة
`Q2_K`, `Q3_K_*`, `Q4_0`, `Q4_K_M`, `Q5_K_*`, `Q6_K`, `Q8_0`, `F16`, وبعض `IQ*` (حسب المستودع).

## التخزين/الكاش
يمكن لهذا المستودع أن يعمل أيضاً كـ **كاش دائم**: يرفع الـ Notebook ملفات GGUF إلى
`models/<id>/<QUANT>/` لتسريع الجلسات اللاحقة (`mirror_to_hf` في الـ Notebook).

> ⚠️ الموديلات مملوكة لمُنشئيها على Hugging Face؛ هذا المستودع فهرس/كاش فقط.
