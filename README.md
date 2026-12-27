# kaggle-api-server — VPS Control Edition

وكيل LLM احترافي يعمل داخل **Kaggle Notebook** ويوفّر **واجهة متوافقة مع OpenAI** عبر **رابط ثابت واحد** يديره خادم تحكم على VPS. الـ Notebooks تتصل بالخادم خارجياً (WebSocket)، لذلك لا يوجد ngrok داخل Kaggle ولا روابط عشوائية، ولا تتأثر الجلسة بإغلاق متصفحك أو انقطاع الإنترنت.

An OpenAI-compatible LLM API on Kaggle (GPU T4 x 2, Ollama) behind **one fixed URL** managed by a VPS control server, with two-account failover.

## كيف تحل المشكلة؟

```
برامجك (Cursor / OpenCode / MCP / أي عميل)
        │   https://armful-spew-poking.ngrok-free.dev/v1   ← نفس الرابط ونفس المفتاح دائماً
        ▼
VPS:  ngrok (نطاق ثابت)  →  Kaggle Control
        │                      ├─ /v1/*     توجيه الطلبات + تحويل تلقائي
        │                      ├─ /         لوحة التحكم
        │                      ├─ /api/*    حالة الحسابات والتحكم
        │                      └─ /agent/ws استقبال الوكلاء
        ▲  WebSocket خارجي (بدون منافذ أو روابط عامة داخل Kaggle)
        ├── Kaggle Notebook 1  (hishamkassim)  — نشط / جاهز
        └── Kaggle Notebook 2  (hishamqasemm)  — احتياطي جاهز
```

- **لا تعارض على النطاق الثابت:** ngrok الثابت يعمل على VPS فقط (نسخة واحدة). الـ Notebooks لا تشغّل ngrok.
- **تبديل تلقائي:** إذا انقطع الحساب النشط، الطلب التالي يذهب فوراً للحساب الآخر الجاهز — **بنفس الرابط وبنفس المفتاح**، دون إعادة ربط البرامج.
- **تشغيل الـ Notebook عن بُعد:** زر «تشغيل الكل» في بطاقة الحساب يشغّل الـ Notebook كاملاً (Save & Run All) عبر Kaggle API مباشرة (بدون متصفح). إغلاق متصفحك أو انقطاع الإنترنت عندك لا يؤثر.
- **جلسة واحدة فقط لكل حساب:** زر «إيقاف» يرسل أمر إيقاف للوكيل فينهي حلقة البقاء ويُنهي جلسة Kaggle. وعند الضغط على «تشغيل الكل» مع وجود جلسة سابقة تعمل، تُوقف الجلسة القديمة أولاً ثم يُشغَّل إصدار واحد جديد؛ وإذا كانت هناك جلسة في طابور Kaggle فلن يُنشأ تشغيل إضافي.
- **حسابان في وقت واحد:** شغّل الـ Notebook في الحسابين. الخادم يوجّه الطلبات للحساب النشط فقط، والآخر يبقى جاهزاً كاحتياطي (Standby) ويستلم الحركة لحظة انقطاع الأول.

> ملاحظة: اقتراح «تشغيل الحساب الثاني حتى الخلية [4] فقط ثم إكمال الباقي عند الانقطاع» لم يعد مطلوباً. شغّل الـ Notebook كاملاً في الحسابين؛ الخادم يمنع إرسال أي طلب للحساب الاحتياطي ويحوّل إليه تلقائياً عند الحاجة، وهذا أسرع وأنظف من الضغط على خلايا محددة من المتصفح.

## أفضل VPS مجاني (ديسمبر 2026)

| الخيار | المواصفات المجانية | الملاحظات |
|---|---|---|
| **Oracle Cloud Always Free — Ampere A1 (ARM)** ⭐ الموصى به | 2 OCPU + 12 GB RAM (حتى نسختين)، 200 GB تخزين، 10 TB خروج شهرياً، بدون تاريخ انتهاء | يحتاج بطاقة للتحقق. Oracle قد تستعيد النسخة الخاملة بعد 7 أيام بلا استخدام. اختر Ubuntu 24.04 (aarch64). |
| Google Cloud Free Tier | e2-micro (1 GB RAM)، 30 GB قرص، مجاني دائماً | في 3 مناطق أمريكية فقط. 1 GB يكفي لخادم التحكم. |
| **Render Free** — النفق + اللوحة | 0.1 CPU / 512 MB RAM، يتوقف بعد 15 دقيقة بلا طلبات، قرص مؤقت | مناسب للنفق الثابت واللوحة والتحويل التلقائي. لا يحتاج بطاقة. |
| AWS / Azure | رصيد تجريبي فقط (6–12 شهراً) | ليس مجانياً دائماً. |

روابط: <https://www.oracle.com/cloud/free/> · <https://cloud.google.com/free/docs/compute-getting-started>

## التثبيت على VPS

1. أنشئ نسخة Ubuntu 22.04/24.04 (Oracle: Shape `VM.Standard.A1.Flex`، 2 OCPU / 12 GB).
2. لا تحتاج فتح أي منفذ عام (Inbound) — كل الاتصالات خارجة (ngrok + Kaggle).
3. على الخادم:

```bash
sudo apt update && sudo apt install -y git
git clone https://github.com/hisham-cmd/kaggle-api-server.git
cd kaggle-api-server
cp .env.example .env
nano .env          # املأ القيم (انظر الجدول أدناه)
sudo bash vps/setup.sh
```

4. افتح لوحة التحكم: `https://<NGROK_STATIC_DOMAIN>/` وسجّل الدخول بـ `DASHBOARD_TOKEN`.

### متغيرات `.env` المهمة

| المتغير | المعنى |
|---|---|
| `KAGGLE_ACC1_USERNAME` / `KAGGLE_ACC2_USERNAME` | اسم المستخدم في Kaggle لكل حساب. |
| `KAGGLE_ACC1_TOKEN` / `KAGGLE_ACC2_TOKEN` | مفتاح API من نوع `KGAT_...` (Kaggle → Settings → API). يُرسل كـ `Authorization: Bearer`. |
| `KAGGLE_ACCx_SLUG` | اسم الـ notebook (افتراضياً `kaggle-api-server-kaggle`). |
| `KAGGLE_ACC1_AGENT_TOKEN` / `KAGGLE_ACC2_AGENT_TOKEN` | توكن خاص بكل حساب يتصل به الـ Notebook بخادم التحكم. أنشئه بـ `python3 -c "import secrets;print('agt_'+secrets.token_urlsafe(24))"`. |
| `NGROK_AUTH_TOKEN` + `NGROK_STATIC_DOMAIN` + `PUBLIC_URL` | نفق ngrok الثابت الوحيد (على VPS). `PUBLIC_URL=https://<domain>`. |
| `API_KEY` | مفتاح العملاء أمام `/v1/*` — أبقِه نفس المفتاح القديم حتى لا تتغير إعدادات البرامج. |
| `DASHBOARD_TOKEN` | رمز الدخول للوحة التحكم (اقترح `dsh_` + قيمة عشوائية طويلة). |
| `CONTROL_PORT` | منفذ الخادم المحلي (افتراضي `8787`). |

`vps/setup.sh` يقوم بـ: تثبيت `uv`، إنشاء venv وتثبيت المتطلبات، تثبيت ngrok agent، ونسخ الخدمتين إلى systemd:
- `kaggle-control.service` — خادم التحكم (FastAPI + اللوحة).
- `kaggle-ngrok.service` — نفق النطاق الثابت إلى المنفذ `8787` محلياً.

متابعة السجلات: `journalctl -u kaggle-control -f` و `journalctl -u kaggle-ngrok -f`.

## النشر على Render (نفق + لوحة + تحويل تلقائي)

الخدمة منشورة على Render باسم `kaggle-control` (Docker، خطة `free`، منطقة فرانكفورت) من هذا المستودع، وجذر البناء `control/`. مفتاح `RENDER_API_KEY` محفوظ في LLM Hub ضمن المفاتيح المشتركة وفي `.env` (كتلة `llmhub-shared`).

- **الرابط الثابت للعملاء لا يتغير:** `https://armful-spew-poking.ngrok-free.dev/v1` — نفق ngrok بالنطاق الثابت يعمل داخل حاوية Render نفسها مع خادم التحكم (`EMBED_NGROK=1`).
- **لوحة التحكم:** `https://kaggle-control.onrender.com/` — سجّل الدخول بـ `DASHBOARD_TOKEN`.
- **الأسرار:** قيم `kaggle-control` من `.env` (الحسابان، مفاتيح `KGAT`، توكنات الوكلاء، ngrok، `API_KEY`، `DASHBOARD_TOKEN`) موضوعة في متغيرات بيئة خدمة Render. ملف [`render.yaml`](./render.yaml) يوثّق الخدمة.
- **التحديث:** أي دفع إلى `main` يعيد نشر الخدمة تلقائياً (`autoDeploy`).

قيود الخطة المجانية على Render:
- 0.1 CPU و 512 MB RAM. الخدمة تتوقف بعد 15 دقيقة بلا أي طلبات (بما فيها رسائل WebSocket)، وتعود عند أول طلب على `onrender.com` خلال دقيقة تقريباً.
- القرص مؤقت: يُفقد ملف `control/data/ui_state.json` (سياسة التوجيه المفضّلة) عند التوقف أو إعادة النشر.
- **إبقاء الخدمة مستيقظة:** ما دام أي Notebook وكيل متصلاً، نبضاته تُبقي Render نشطة. إذا نامت الخدمة، افتح لوحة `onrender.com` لإيقاظها ثم يتصل الوكلاء تلقائياً. (اختياري) أضف Secret باسم `CONTROL_WS_URL` قيمته `wss://kaggle-control.onrender.com/agent/ws` في Kaggle ليوقظ الوكلاء الخدمة مباشرة عند إعادة المحاولة.

## إعداد الـ Notebook على Kaggle (لكل حساب)

1. زامن الدفتر مع Kaggle (يضبط **GPU T4 x 2** و **Internet: On** و **private** تلقائياً):
   ```bash
   uv run --project control python sync_notebook.py all QUICK_SAVE
   # للتشغيل فوراً: uv run --project control python sync_notebook.py acc1 SAVE_AND_RUN_ALL
   ```
   السكربت يحقن توكن الوكيل (`AGENT_TOKEN`) ومفاتيح `HF_TOKEN` و`API_KEY` في نسخة كل حساب على Kaggle فقط — لا تُكتب هذه القيم في أي ملف داخل المستودع.
2. (اختياري) أضف Kaggle Secrets بـ `AGENT_TOKEN` أو `HF_TOKEN` أو `API_KEY` لتجاوز القيم المحقونة، و`CONTROL_WS_URL` لتغيير عنوان خادم التحكم.
   - يتصل الوكيل افتراضياً مباشرة بخادم التحكم (`wss://kaggle-control.onrender.com/agent/ws`) ليوقظ Render المجاني عند نومه، ثم يعود تلقائياً إلى الرابط الثابت عند تعذّر ذلك.
3. شغّل الخلايا بالترتيب (أو Run All). الخلايا:
   - `[1]` GPU والبيئة وإعدادات خادم التحكم.
   - `[2]` تثبيت Ollama — بدون ngrok/cloudflared.
   - `[3]` تشغيل Ollama وتحسينات GPU.
   - `[4]` سجل الموديلات من HuggingFace Dataset + إدارة الإصدارات، و`[5]` يسحب الموديل النشط (أو البديل) ثم يرفع نسخة حقيقية كاملة من ملفات الموديل (blobs + manifest + metadata) إلى `models/<owner>/<model>/<tag>/v<n>/` لكل إصدار جديد، ويستعيده منها تلقائياً إذا حُذف من المزوّد.
   - `[5]` سحب الموديل + alias + اختبار الأدوات.
   - `[5b]` بروكسي المصادقة Bearer المحلي.
   - `[6]` **وكيل VPS** — يتصل بخادم التحكم عبر WebSocket (`wss://<domain>/agent/ws`) في خيط خلفي.
   - `[7]` اختبار الرابط الثابت (نفس رابط العملاء).
   - `[8]` حلقة البقاء — اتركها تعمل.

نفس الكود يعمل في الحسابين؛ الفرق الوحيد هو قيمة السر `AGENT_TOKEN`.

## استخدام لوحة التحكم

- **الرابط الثابت وسياسة التوجيه:** «تلقائي» يثبّت الحساب الجاهز، وينقل الحركة فوراً للآخر عند الانقطاع. يمكنك تفضيل حساب معيّن يدوياً.
- **حالة Kaggle (API):** تُقرأ دورياً لكل حساب عبر مفتاح `KGAT` (آخر تشغيل مسجّل).
- **وقت الانتظار في الطابور:** عند وجود الحساب في حالة «في الانتظار» تعرض البطاقة مؤقتاً حياً لزمن الانتظار + رقماً تقديرياً للوقت المتبقي حتى بدء الجلسة، محسوباً من متوسط أوقات الانتظار الفعلية للجلسات السابقة لنفس الحساب (تقدير أولي 45 دقيقة حتى تتوفر قياسات). وعند بدء التشغيل يظهر زمن التشغيل والوقت المتبقي من حد الجلسة (12 ساعة).
- **حصة Kaggle المجانية (GPU):** تعرض البطاقة الوقت المستخدم والمتبقي من حصة GPU الأسبوعية (30 ساعة، عبر `GET /api/v1/kernels/quota`) مع شريط تقدم وتاريخ تجدد الحصة.
- **تشغيل الكل (Run All):** زر داخل بطاقة الحساب يشغّل الـ Notebook المحفوظ على Kaggle من أوله إلى آخره (Save & Run All) عبر Kaggle API باستخدام مفتاح الحساب، ويظهر أي خطأ في البطاقة مع سجل التشغيل. لا يُسمح بأكثر من جلسة واحدة لكل حساب: إن كانت هناك جلسة تعمل يُرسل لها أمر إيقاف أولاً، وإن كانت في الطابور يُرفض التشغيل الجديد.
- **إيقاف (Stop):** زر داخل بطاقة الحساب يرسل أمر إيقاف عبر WebSocket إلى الوكيل؛ فينهي الدفتر حلقة البقاء ويُغلق Ollama وتنتهي جلسة Kaggle. إن كانت الجلسة في الطابور يُسجَّل طلب الإيقاف ويُطبَّق فور بدء الجلسة.
- **سجل الطلبات والأحداث:** يوضح الحساب الذي خدم كل طلب، وحالات التحويل التلقائي.

## الملفات

| الملف | الوصف |
|---|---|
| [`kaggle-api-server.ipynb`](./kaggle-api-server.ipynb) | الدفتر (يُشغَّل على Kaggle). |
| [`build_notebook.py`](./build_notebook.py) | مولّد الدفتر: `python build_notebook.py`. |
| [`sync_notebook.py`](./sync_notebook.py) | مزامنة الدفتر مع حساب Kaggle (حقن مفاتيح الحساب في نسخة Kaggle + SaveKernel). |
| [`control/`](./control) | خادم التحكم: `app/main.py` (API والتوجيه)، `app/hub.py` (بروتوكول الوكلاء والتحويل التلقائي)، `app/accounts.py` (Kaggle API)، `app/static/` (اللوحة). |
| [`vps/setup.sh`](./vps/setup.sh) | تجهيز VPS Ubuntu وتثبيت الخدمات. |
| [`vps/kaggle-control.service`](./vps/kaggle-control.service) · [`vps/kaggle-ngrok.service`](./vps/kaggle-ngrok.service) | خدمتا systemd. |
| [`control/Dockerfile`](./control/Dockerfile) · [`control/docker-entrypoint.sh`](./control/docker-entrypoint.sh) | صورة Render: Python + ngrok داخل الحاوية. |
| [`render.yaml`](./render.yaml) | تعريف خدمة Render (Docker، خطة free، فرانكفورت). |
| [`control/tools/mock_agent.py`](./control/tools/mock_agent.py) | وكيل وهمي لاختبار التوجيه والتحويل التلقائي محلياً بدون Kaggle. |
| [`.env.example`](./.env.example) | نموذج الإعدادات. |
| [`hf_setup.py`](./hf_setup.py) · [`_models.json`](./_models.json) · [`_README.md`](./_README.md) | سجل الموديلات (نشط: `fredrezones55/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4`، بديل: `byczech/glm-4.7-flash-uncensored-16G-AU-IQ3_M:30b`) وتخطيط مجلدات النسخ الحقيقية. |

## إعدادات العميل (بدون تغيير)

```
apiBase : https://<NGROK_STATIC_DOMAIN>/v1
apiKey  : <API_KEY نفسه>
model   : kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4  (يظهر في قائمة OpenCode Desktop عبر /v1/models)
```

## تشغيل واختبار محلي

```bash
cd control
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8787
```

لمحاكاة الحسابين بدون Kaggle (نافذتان أخريان):

```bash
# من مجلد control، بعد تحميل متغيرات .env
uv run python tools/mock_agent.py "$KAGGLE_ACC1_AGENT_TOKEN" --name hishamkassim
uv run python tools/mock_agent.py "$KAGGLE_ACC2_AGENT_TOKEN" --name hishamqasemm
```

أوقف الوكيل الأول ثم أرسل طلباً إلى `/v1/chat/completions` — سيُخدم عبر الحساب الثاني تلقائياً.

## الأمان

- `.env` و `control/data/` مستثناة من Git. على VPS تُحفظ الإعدادات في `/etc/kaggle-control.env` بصلاحيات `600`.
- مفاتيح `KGAT` تعادل الدخول لحسابك؛ لا تشاركها. لوحة التحكم محمية بـ `DASHBOARD_TOKEN`.
- أُزيلت المفاتيح المضمّنة سابقاً (HF / API) من `build_notebook.py` والدفتر؛ تبقى في تاريخ Git القديم، لذا بدّلها إن كان المستودع عاماً، ولا ترفع `.env` أبداً.
