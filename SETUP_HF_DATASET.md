# 🚀 إعداد Hugging Face Dataset للموديل

## الخطوة 1: إنشاء حساب على Hugging Face

1. اذهب إلى https://huggingface.co/join
2. أنشئ حساباً جديداً (مجاني)
3. اذهب إلى https://huggingface.co/settings/tokens وأنشئ توكن جديد (نوع: Write)

## الخطوة 2: إنشاء Dataset جديد

1. اذهب إلى https://huggingface.co/new
2. اختر **Datasets** (وليس Models)
3. الاسم: `qwen3-uncensored-dataset` (أو أي اسم تريده)
4. اجعله **Public**
5. اضغط Create

## الخطوة 3: تحميل الموديل ورفعه

### الطريقة السهلة: عبر الـ Web Interface

1. حمّل الموديل على جهازك أولاً:
   ```bash
   ollama pull qwen3:32k
   ```

2. ابحث عن ملفات الموديل في:
   - Windows: `%USERPROFILE%\.ollama\models`
   - Linux/Mac: `~/.ollama/models`

3. اذهب إلى Dataset على Hugging Face واضغط "Upload files"

### الطريقة المتقدمة: عبر الكود

```python
from huggingface_hub import HfApi, login

# تسجيل الدخول
login("hf_xxxxxxx")  # استبدل بتوكنك

api = HfApi()

# رفع مجلد الموديلات
api.upload_folder(
    folder_path=r"C:\Users\YourUser\.ollama\models",
    repo_id="your-username/qwen3-uncensored-dataset",
    repo_type="dataset",
    ignore_patterns=["*.txt"],
)
```

## الخطوة 4: إضافة المتغيرات البيئية في Kaggle

في Kaggle Notebook، اذهب إلى:
1. **Settings** (أيقونة الترس على اليمين)
2. أضف متغيرين جديدين:
   - `HF_TOKEN` = `hf_xxxxxxx` (توكنك)
   - `HF_DATASET_REPO` = `your-username/qwen3-uncensored-dataset`

## الخطوة 5: اختبار الـ Notebook

شغّل الخلايا بالترتيب من [1] إلى [7]. الخلية [4] الجديدة ستقوم تلقائياً بـ:

1. الاتصال بـ Hugging Face Dataset
2. تحميل الموديل بسرعة (أسرع من Ollama Hub)
3. إنشاء alias في Ollama
4. التحقق من نجاح التحميل

## ⚠️ ملاحظات مهمة

- إذا كان الـ Dataset **Public**، لا تحتاج `HF_TOKEN`
- إذا كان **Private**، يجب إضافة `HF_TOKEN` كمتغير بيئي
- الموديل يُحمّل مرة واحدة فقط ثم يُخزّن في cache
- يمكنك تحديث الـ Dataset بأي وقت بنسخ ملفات جديدة

## 📊 مقارنة الأداء

| الطريقة | الوقت المتوقع | الاعتمادية |
|---------|--------------|-----------|
| Hugging Face Dataset (جديد) | 2-5 دقائق ⚡ | عالية جداً ✅ |
| Ollama Hub (قديم) | 10-30 دقيقة 🐌 | متوسطة ⚠️ |
