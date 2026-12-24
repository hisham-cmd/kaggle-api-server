# kaggle-api-server — VPS Control Edition

وكيل LLM احترافي يعمل داخل **Kaggle Notebook** ويوفّر **واجهة متوافقة مع OpenAI** عبر **رابط ثابت واحد** يديره خادم تحكم على VPS. الـ Notebooks تتصل بالخادم خارجياً (WebSocket)، لذلك لا يوجد ngrok داخل Kaggle ولا روابط عشوائية، ولا تتأثر الجلسة بإغلاق متصفحك أو انقطاع الإنترنت.

An OpenAI-compatible LLM API on Kaggle (GPU T4 x 2, Ollama) behind **one fixed URL** managed by a VPS control server, with two-account failover and a Playwright session keeper.

## كيف تحل المشكلة؟

```
برامجك (Cursor / OpenCode / MCP / أي عميل)
        │   https://armful-spew-poking.ngrok-free.dev/v1   ← نفس الرابط ونفس المفتاح دائماً
        ▼
VPS:  ngrok (نطاق ثابت)  →  Kaggle Control
        │                      ├─ /v1/*     توجيه الطلبات + تحويل تلقائي
        │                      ├─ /         لوحة التحكم
        │                      ├─ /api/*    حالة الحسابات والطابور
        │                      └─ /agent/ws استقبال الوكلاء
        ▲  WebSocket خارجي (بدون منافذ أو روابط عامة داخل Kaggle)
        ├── Kaggle Notebook 1  (hishamkassim)  — نشط / جاهز
        └── Kaggle Notebook 2  (hishamqasemm)  — احتياطي جاهز
```

- **لا تعارض على النطاق الثابت:** ngrok الثابت يعمل على VPS فقط (نسخة واحدة). الـ Notebooks لا تشغّل ngrok.
- **تبديل تلقائي:** إذا انقطع الحساب النشط، الطلب التالي يذهب فوراً للحساب الآخر الجاهز — **بنفس الرابط وبنفس المفتاح**، دون إعادة ربط البرامج.
- **لا فقدان للطابور:** متصفح Chromium يعمل داخل VPS ويفتح صفحة الـ Notebook ويضغط Run All ويُبقيها حية. إغلاق متصفحك أو انقطاع الإنترنت عندك لا يؤثر.
- **حسابان في وقت واحد:** شغّل الـ Notebook في الحسابين. الخادم يوجّه الطلبات للحساب النشط فقط، والآخر يبقى جاهزاً كاحتياطي (Standby) ويستلم الحركة لحظة انقطاع الأول.

> ملاحظة: اقتراح «تشغيل الحساب الثاني حتى الخلية [4] فقط ثم إكمال الباقي عند الانقطاع» لم يعد مطلوباً. شغّل الـ Notebook كاملاً في الحسابين؛ الخادم يمنع إرسال أي طلب للحساب الاحتياطي ويحوّل إليه تلقائياً عند الحاجة، وهذا أسرع وأنظف من الضغط على خلايا محددة من المتصفح.

## أفضل VPS مجاني (ديسمبر 2026)

| الخيار | المواصفات المجانية | الملاحظات |
|---|---|---|
| **Oracle Cloud Always Free — Ampere A1 (ARM)** ⭐ الموصى به | 2 OCPU + 12 GB RAM (حتى نسختين)، 200 GB تخزين، 10 TB خروج شهرياً، بدون تاريخ انتهاء | يحتاج بطاقة للتحقق. Oracle قد تستعيد النسخة الخاملة 7 أيام — المراقب الذي يعمل 24/7 يمنع ذلك. اختر Ubuntu 24.04 (aarch64). Playwright يدعم Chromium على Linux ARM64. |
| Google Cloud Free Tier | e2-micro (1 GB RAM)، 30 GB قرص، مجاني دائماً | في 3 مناطق أمريكية فقط. 1 GB ضيق لمتصفحين؛ يكفي حساب واحد مع Swap. |
| **Render Free** — النفق + اللوحة | 0.1 CPU / 512 MB RAM، يتوقف بعد 15 دقيقة بلا طلبات، قرص مؤقت | مناسب للنفق الثابت واللوحة والتحويل التلقائي فقط. لا يكفي لمراقب Chromium. لا يحتاج بطاقة. |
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
| `KEEPER_AUTOSTART` | `1` لتشغيل مراقب الجلسة تلقائياً لكل حساب عند إقلاع الخدمة. |

`vps/setup.sh` يقوم بـ: تثبيت `uv`، إنشاء venv وتثبيت المتطلبات، تثبيت Playwright Chromium (مع مكتبات النظام)، تثبيت ngrok agent، ونسخ الخدمتين إلى systemd:
- `kaggle-control.service` — خادم التحكم (FastAPI + Playwright + اللوحة).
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
- القرص مؤقت: تُفقد ملفات `control/data` (الكوكيز واللقطات) عند التوقف أو إعادة النشر.
- لذلك `KEEPER_AUTOSTART=0` على Render: **النفق واللوحة والتحويل التلقائي تعمل، لكن مراقب المتصفح (Playwright) لا يُنصح به على الخطة المجانية** لأن الذاكرة لا تكفي. لمراقب يعمل 24/7 استخدم VPS المجاني (Oracle) أو خطة Render مدفوعة (`1c-2g` + قرص دائم على `/var/data` مع `DATA_DIR=/var/data` و `KEEPER_AUTOSTART=1`).
- **إبقاء الخدمة مستيقظة:** ما دام أي Notebook وكيل متصلاً، نبضاته تُبقي Render نشطة. إذا نامت الخدمة، افتح لوحة `onrender.com` لإيقاظها ثم يتصل الوكلاء تلقائياً. (اختياري) أضف Secret باسم `CONTROL_WS_URL` قيمته `wss://kaggle-control.onrender.com/agent/ws` في Kaggle ليوقظ الوكلاء الخدمة مباشرة عند إعادة المحاولة.

## إعداد الـ Notebook على Kaggle (لكل حساب)

1. حدّث `kaggle-api-server.ipynb` في حساب Kaggle من هذا المستودع (أو ألصق الخلايا الجديدة). الإعدادات: **GPU T4 x 2** و **Internet: On**.
2. أضف Secret باسم `AGENT_TOKEN` يحمل توكن الوكيل الخاص بهذا الحساب:
   - في اللوحة: بطاقة الحساب → **إعداد الـ Notebook** → انسخ قيمة `AGENT_TOKEN`.
   - في Kaggle: **Add-ons → Secrets → Add secret** → Label: `AGENT_TOKEN` → الصق القيمة → **Attach to notebook**.
3. شغّل الخلايا بالترتيب (أو Run All). الخلايا:
   - `[1]` GPU والبيئة وإعدادات خادم التحكم.
   - `[2]` تثبيت Ollama — بدون ngrok/cloudflared.
   - `[3]` تشغيل Ollama وتحسينات GPU.
   - `[4]` سجل الموديلات من HuggingFace Dataset + إدارة الإصدارات.
   - `[5]` سحب الموديل + alias + اختبار الأدوات.
   - `[5b]` بروكسي المصادقة Bearer المحلي.
   - `[6]` **وكيل VPS** — يتصل بخادم التحكم عبر WebSocket (`wss://<domain>/agent/ws`) في خيط خلفي.
   - `[7]` اختبار الرابط الثابت (نفس رابط العملاء).
   - `[8]` حلقة البقاء — اتركها تعمل.

نفس الكود يعمل في الحسابين؛ الفرق الوحيد هو قيمة السر `AGENT_TOKEN`.

## استخدام لوحة التحكم

- **الرابط الثابت وسياسة التوجيه:** «تلقائي» يثبّت الحساب الجاهز، وينقل الحركة فوراً للآخر عند الانقطاع. يمكنك تفضيل حساب معيّن يدوياً.
- **حالة Kaggle (API):** تُقرأ دورياً لكل حساب عبر مفتاح `KGAT` (آخر تشغيل مسجّل).
- **مراقب الجلسة (VPS):**
  1. **كوكيز الدخول:** افتح kaggle.com في متصفحك وسجّل الدخول، ثم `F12 → Network → أي طلب على kaggle.com → Request Headers → انسخ قيمة cookie` والصقها في اللوحة. تُحفظ على خادمك فقط وتُطبَّق فوراً.
  2. **تشغيل المراقب:** يفتح Chromium صفحة الـ Notebook داخل VPS (بدون شاشة) ويعرض لقطة شاشة دورية.
  3. **تشغيل الكل (Run All):** يضغط زر Run All داخل الصفحة. راقب حالة الطابور (مثلاً «الترتيب: 1045») من اللوحة. أبقِ المراقب يعمل — إغلاق جهازك لا يؤثر.
  4. شغّل المراقب في الحسابين. ابدأ التشغيل في الحساب الذي طابوره أقصر/فارغ، والآخر يبقى جاهزاً للتبديل التلقائي.
- **سجل الطلبات والأحداث:** يوضح الحساب الذي خدم كل طلب، وحالات التحويل التلقائي.

## الملفات

| الملف | الوصف |
|---|---|
| [`kaggle-api-server.ipynb`](./kaggle-api-server.ipynb) | الدفتر (يُشغَّل على Kaggle). |
| [`build_notebook.py`](./build_notebook.py) | مولّد الدفتر: `python build_notebook.py`. |
| [`control/`](./control) | خادم التحكم: `app/main.py` (API والتوجيه)، `app/hub.py` (بروتوكول الوكلاء والتحويل التلقائي)، `app/browser.py` (مراقب Playwright)، `app/accounts.py` (Kaggle API)، `app/static/` (اللوحة). |
| [`vps/setup.sh`](./vps/setup.sh) | تجهيز VPS Ubuntu وتثبيت الخدمات. |
| [`vps/kaggle-control.service`](./vps/kaggle-control.service) · [`vps/kaggle-ngrok.service`](./vps/kaggle-ngrok.service) | خدمتا systemd. |
| [`control/Dockerfile`](./control/Dockerfile) · [`control/docker-entrypoint.sh`](./control/docker-entrypoint.sh) | صورة Render: Python + Playwright Chromium + ngrok داخل الحاوية. |
| [`render.yaml`](./render.yaml) | تعريف خدمة Render (Docker، خطة free، فرانكفورت). |
| [`control/tools/mock_agent.py`](./control/tools/mock_agent.py) | وكيل وهمي لاختبار التوجيه والتحويل التلقائي محلياً بدون Kaggle. |
| [`.env.example`](./.env.example) | نموذج الإعدادات. |
| [`hf_setup.py`](./hf_setup.py) · [`_models.json`](./_models.json) | تهيئة سجل الموديلات. |

## إعدادات العميل (بدون تغيير)

```
apiBase : https://<NGROK_STATIC_DOMAIN>/v1
apiKey  : <API_KEY نفسه>
model   : <MODEL_NAME من الخلية [5]، مثل uncensored:32k>
```

## تشغيل واختبار محلي

```bash
cd control
uv sync
uv run playwright install chromium      # أو --only-shell chromium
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

- `.env` و `control/data/` و `cookies.json` مستثناة من Git. على VPS تُحفظ الإعدادات في `/etc/kaggle-control.env` بصلاحيات `600`.
- كوكيز Kaggle تعادل تسجيل الدخول لحسابك؛ لا تشاركها. لوحة التحكم محمية بـ `DASHBOARD_TOKEN`.
- هذا المستودع العام يحتوي مسبقاً على مفاتيح (ngrok / HF / API) داخل `build_notebook.py` القديم. بدّلها بمفاتيح جديدة إن كان المستودع عاماً، ولا ترفع `.env` أبداً.
