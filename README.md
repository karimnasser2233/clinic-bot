# ClinicBot — عيادة أسنان AI على واتساب والموقع (MVP)

وكيل ذكاء اصطناعي واحد لعيادات الأسنان: بيحجز وبيعدّل وبيلغي المواعيد،
بيبعت تذكير، بيطلب تقييم بعد الزيارة، وبيبيع القيمة لما المريض يعترض
على السعر — كله على واتساب **وعلى موقع العيادة**، وشغال 24 ساعة.

**البديل الأقوى والأرخص لسيستم الـ 178 نودة على n8n — بنفس المميزات،
من غير n8n، ومن غير ولا جنيه تكلفة تشغيل.**

---

## لماذا هو أقوى من نسخة الـ n8n؟

| نسخة n8n (178 نودة) | ClinicBot (كود) |
|---|---|
| فحص التوفر + الحجز خطوتين منفصلتين — مريضين ممكن يحجزوا نفس الميعاد في نفس اللحظة (race condition) | فحص + حجز في **ترانزاكشن واحدة** (BEGIN IMMEDIATE على SQLite / `FOR UPDATE` على Postgres) + unique index في قاعدة البيانات — الحجز المزدوج **مستحيل**، ومثبت باختبار تزامن |
| 178 نودة متشابكة — أي تعديل صغير بيكسر 3 حاجات | ~1,800 سطر بايثون في 13 ملف، كل ملف مسؤول عن حاجة واحدة (+ قوالب الموقع) |
| وكيل واحد معاه 16 أداة (بيتلخبط وبيغلط) | **راوتر صغير** (حجز / سؤال / شكوى) + وكيل بـ 5 أدوات بس وقت الحجز |
| عيادة واحدة لكل workflow | **Multi-tenant**: عيادات كتير على نفس السيرفر، والتوجيه برقم واتساب كل عيادة |
| n8n Cloud بفلوس (أو سيرفر لازم تدفع له) | **تكلفة التشغيل 0$** — شوف "حدود المجاني" تحت |

## المعمارية

```
واتساب (Cloud API) ── webhook ──► FastAPI (app/main.py) ◄── موقع العيادة
                                        │                    (app/web.py +
                                        │                     templates/static)
                     ┌──────────────────┼──────────────────┐
                     ▼                  ▼                  ▼
              agent.py (Groq)    booking.py (ترانزاكشن)  scheduler.py
              5 أدوات فقط        فحص/حجز/تعديل/إلغاء    تذكير 24س/2س، تقييم،
              راوتر: حجز/سؤال/     SQLite (WAL) أو       متابعة عدم الرد،
              شكوى → تحويل لبشري   Postgres عبر            تفريغ Outbox
                                  DATABASE_URL
                     │                  │
                     ▼                  ▼
              whatsapp.py (Outbox queue)   emailer.py (ملخص للمالك)
```

نفس محرك الحجز (`booking.py`) ونفس الوكيل (`agent.py`) بيخدموا القناتين:
حجز من الموقع وحجز من واتساب لنفس الميعاد — واحد بس اللي بينجح
(مثبت باختبار `tests/test_website.py`). المريض بيتعرف برقم موبايله
في القناتين، فتاريخه وملاحظاته واحدة.

قاعدة البيانات: `clinics, doctors, services, patients, appointments,
reviews, conversations, messages, outbox`. المحادثات فيها عمود
`channel` ("whatsapp" أو "website")، والحجوزات فيها `source` بنفس
القيمتين.

## التشغيل (5 دقائق)

```bash
cp .env.example .env        # واملأ: GROQ_API_KEY + بيانات واتساب + Gmail
bash run.sh                 # بيبني venv، وينزل المكتبات، ويشغّل السيرفر
# السيرفر على http://localhost:8000
```

1. **Groq** (مجاني): مفتاح من https://console.groq.com/keys
2. **واتساب Cloud API** (رسمي من Meta): من https://developers.facebook.com
   - اعمل App → WhatsApp → خد `WHATSAPP_ACCESS_TOKEN` و `WHATSAPP_PHONE_NUMBER_ID`
   - في Webhook حط رابط سيرفرك `/webhook` و `WHATSAPP_VERIFY_TOKEN` اللي في `.env`
   - جرّب: ابعت رسالة لرقم العيادة من موبايلك
3. **Gmail** (اختياري، لملخص المالك): App Password من إعدادات جوجل
   (من غيره الملخص بيتطبع في اللوج بس، والسيستم شغال عادي).

## الموقع — نفس السيستم على الويب

المريض يحجز ويتكلم مع نفس البوت من موقع العيادة، من غير واتساب:

| المسار | إيه ده |
|---|---|
| `GET /` | صفحة العيادة: الخدمات بالأسعار والمدد + الدكاترة + مواعيد العمل (كلها من قاعدة البيانات، مش مكتوبة في الكود) |
| `GET /book` | الحجز: خدمة ← دكتور (أو "أي دكتور") ← اليوم ← مواعيد متاحة لحظيًا ← الاسم والموبايل ← تأكيد. ومن نفس الصفحة: "حجوزاتي" — تعديل أو إلغاء بالموبايل + السبب |
| `GET /dashboard?token=...` | لوحة المالك: حجوزات النهاردة، واللي جاي، والملغي، والمحادثات اللي محتاجة تدخل بشري، وآخر التقييمات |
| `GET /health` | فحص صحة JSON |
| `GET /api/services` · `GET /api/doctors` | كتالوج العيادة الحي |
| `GET /api/availability?service_id=&date=&doctor_id=` | مواعيد متاحة — `doctor_id` اختياري (من غيره بيرجع مواعيد كل الدكاترة + تقسيمتها) |
| `POST /api/book` · `POST /api/reschedule` · `POST /api/cancel` | حجز / تعديل / إلغاء — التعديل والإلغاء بيطلبوا رقم الموبايل والسبب، والموبايل لازم يطابق صاحب الحجز |
| `POST /api/chat` | محادثة الموقع — نفس الوكيل (بالعامية المصرية، نفس الأدوات والتحويل للبشري)، والمحادثة بتتسجل `channel="website"` |
| `GET /api/dashboard?token=...` | بيانات اللوحة JSON |

فقاعة المحادثة 💬 ظاهرة على كل صفحات الموقع. المريض بيتعرف برقم
موبايله، فلو حجز من الموقع وبعدين كلم البوت على واتساب (أو العكس)،
البوت بيفتكره.

**تضمين في موقع عيادة موجود:** أسهل طريقة iframe لصفحة الحجز:
```html
<iframe src="https://clinic.example.com/book" width="100%" height="900"
        style="border:0" title="احجز ميعاد"></iframe>
```
أو لينك مباشر لصفحة الحجز + فقاعة المحادثة بتيجي مع أي صفحة من
صفحات السيستم.

**التشغيل على النت:** نفس السيرفر — على Oracle Always Free VM
(مجاني على طول): شغّل `bash run.sh`، وافتح بورت 8000 من الـ firewall،
وحط دومين + شهادة HTTPS مجانية (Caddy أو nginx + Let's Encrypt).
تفعيل Meta بيأثر على واتساب بس — الموقع شغال من غيره تمامًا.

## إضافة عيادة تانية (Multi-tenant)

```sql
INSERT INTO clinics (name, whatsapp_number, wa_phone_number_id,
  working_hours_json, google_review_link, owner_email)
VALUES ('عيادة النور', '+20100...', '<phone_number_id من Meta>', '{...}', '...', 'owner@...');
-- وبعدين أطباء + خدمات بنفس clinic_id
```

الويبهوك بيوجّه كل رسالة للعيادة حسب `phone_number_id` اللي جاي من Meta.
العيادة التجريبية بتتزرع بـ `python -m app.seed`.

## حدود المجاني — لازم تراقبها

| الخدمة | المجاني | اللي يحصل لو خلص |
|---|---|---|
| Groq free tier | حدود RPM/TPD لكل موديل (ظاهرة في console.groq.com) | رد 429 — البوت بيرد "جرّب تاني" (مفيش فلوس بتتسحب) |
| WhatsApp Cloud API | 1,000 محادثة خدمة مجانية / شهر لكل Business | محادثات الـ utility (التذكير) بتتحاسب بعدها — راجع أسعار Meta |
| Gmail SMTP | ~500 إيميل / يوم | الإيميل بيتأجل (الملخص بيتسجل في اللوج) |
| Oracle Cloud Always Free | 2 ميكرو VM (1 OCPU / 1GB) أو ARM لحد 4 OCPU / 24GB، 200GB تخزين، 10TB خروج / شهر | مفيش فاتورة — الـ VM بيفضل مجاني على طول |

## الاختبارات

```bash
# إثبات استحالة الحجز المزدوج (10 متسابقين على نفس الميعاد):
python -m tests.test_double_booking
# الموقع: الصفحات + API + حجز/تعديل/إلغاء + سباق موقع ضد واتساب:
python -m tests.test_website
# محادثة واتساب كاملة محاكاة (حجز حقيقي عبر أدوات الوكيل):
GROQ_API_KEY=... python demo_conversation.py
# محادثة موقع كاملة محاكاة (نفس الوكيل، channel=website):
GROQ_API_KEY=... python demo_web_chat.py
```

## اللي لسه stub (محتاج خطوة بشرية)

- **تفعيل Meta الحقيقي**: رقم واتساب بيزنس + توثيق الـ App (البوت نفسه جاهز).
  بيأثر على واتساب بس — الموقع شغال من غيره.
- **قوالب واتساب للتذكير**: رسائل التذكير لازم تتبعت كـ template messages معتمدة من Meta (الكود بيبعت text — بدّل نص القالب لما تعتمده).
- **الدفع**: مفيش دفع أونلاين في الـ MVP — الدفع في العيادة.
- **الدومين و HTTPS**: على سيرفر الإنتاج حط دومين + شهادة مجانية
  (Caddy أو nginx + Let's Encrypt) — محليًا الموقع شغال على
  `http://localhost:8000` على طول.
- **لوحة المالك**: محمية بتوكن بسيط (`ADMIN_TOKEN` في `.env`) — مش نظام
  دخول كامل؛ لو هتبيع لعيادات كتير، اعمل حساب لكل عيادة بعدين.

---

# ClinicBot — Dental Clinic AI on WhatsApp and the Website (MVP)

One AI agent for dental clinics: books, reschedules and cancels
appointments, sends reminders, asks for a review after the visit, and
sells value when a patient objects to the price — all on WhatsApp **and
on the clinic website**, 24/7.

**A stronger, free replacement for the 178-node n8n system — same
features, no n8n, $0 running cost.**

## Why it beats the n8n version

| n8n version (178 nodes) | ClinicBot (code) |
|---|---|
| Availability check + booking are separate steps — two patients can grab the same slot at the same moment (race condition) | Check + book in **one transaction** (BEGIN IMMEDIATE on SQLite / `FOR UPDATE` on Postgres) + a DB unique index — double-booking is **impossible**, proven by a concurrency test |
| 178 tangled nodes — one small change breaks three things | ~1,800 lines of Python in 13 focused files (+ website templates) |
| One agent with 16 tools (gets confused, makes mistakes) | A **tiny router** (booking / question / complaint) + an agent with only 5 tools during booking |
| One clinic per workflow | **Multi-tenant**: many clinics on one server, routed by each clinic's WhatsApp number |
| n8n Cloud costs money (or a server you pay for) | **$0 running cost** — see "Free-tier limits" below |

## Architecture

```
WhatsApp (Cloud API) ── webhook ──► FastAPI (app/main.py) ◄── clinic website
                                        │                    (app/web.py +
                                        │                     templates/static)
                     ┌──────────────────┼──────────────────┐
                     ▼                  ▼                  ▼
              agent.py (Groq)    booking.py (transaction) scheduler.py
              5 tools only        check/book/reschedule/  24h/2h reminders,
              router: booking/    cancel — SQLite (WAL)   review asks,
              question/complaint  or Postgres via         no-reply follow-up,
              → human handoff     DATABASE_URL            outbox flush
                     │                  │
                     ▼                  ▼
              whatsapp.py (Outbox queue)   emailer.py (owner summary)
```

The same booking engine (`booking.py`) and the same agent (`agent.py`)
serve both channels: a website booking and a WhatsApp booking racing
for one slot have exactly one winner (proven in
`tests/test_website.py`). Patients are keyed by phone on both channels,
so history and notes carry over.

Tables: `clinics, doctors, services, patients, appointments, reviews,
conversations, messages, outbox`. Conversations carry a `channel`
("whatsapp" or "website"); appointments carry `source` with the same
values.

## Run it (5 minutes)

```bash
cp .env.example .env        # fill in GROQ_API_KEY + WhatsApp + Gmail
bash run.sh                 # builds venv, installs deps, starts the server
# Server at http://localhost:8000
```

1. **Groq** (free): key at https://console.groq.com/keys
2. **WhatsApp Cloud API** (official Meta): https://developers.facebook.com
   - Create App → WhatsApp → take `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`
   - Set the webhook to your server `/webhook` with the `WHATSAPP_VERIFY_TOKEN` from `.env`
3. **Gmail** (optional, owner summary): App Password from Google settings
   (without it the summary is logged, everything else still works).

## Website — the same system on the web

Patients book and chat with the same bot from the clinic website,
no WhatsApp needed:

| Route | What it is |
|---|---|
| `GET /` | Clinic landing: services with prices/durations + doctors + working hours (all live from the DB, never hardcoded) |
| `GET /book` | Booking: service → doctor (or "any doctor") → day → live slots → name + phone → confirm. Same page: "My appointments" — reschedule or cancel by phone + reason |
| `GET /dashboard?token=...` | Owner dashboard: today's appointments, upcoming, cancelled, conversations needing a human, latest reviews |
| `GET /health` | JSON health check |
| `GET /api/services` · `GET /api/doctors` | Live clinic catalogue |
| `GET /api/availability?service_id=&date=&doctor_id=` | Free slots — `doctor_id` optional (without it, merged slots for all doctors + per-doctor breakdown) |
| `POST /api/book` · `POST /api/reschedule` · `POST /api/cancel` | Book / reschedule / cancel — reschedule and cancel require the phone number and a reason, and the phone must match the appointment's owner |
| `POST /api/chat` | Website chat — the same agent (Egyptian Arabic, same tools and human handoff), stored with `channel="website"` |
| `GET /api/dashboard?token=...` | Dashboard data as JSON |

A floating chat bubble 💬 appears on every page. A patient is
identified by phone, so if they book on the website and later message
on WhatsApp (or vice versa), the bot remembers them.

**Embed in an existing clinic site:** easiest is an iframe of the
booking page:
```html
<iframe src="https://clinic.example.com/book" width="100%" height="900"
        style="border:0" title="Book an appointment"></iframe>
```
or just link to the booking page — the chat bubble comes with every
page of the system.

**Going live:** same server — on an Oracle Always Free VM (free
forever): run `bash run.sh`, open port 8000 in the firewall, and put
a domain + free HTTPS certificate in front (Caddy or nginx +
Let's Encrypt). Meta activation only affects WhatsApp — the website
works without it.

## Onboard a second clinic (multi-tenant)

```sql
INSERT INTO clinics (name, whatsapp_number, wa_phone_number_id,
  working_hours_json, google_review_link, owner_email)
VALUES ('Noor Clinic', '+20100...', '<Meta phone_number_id>', '{...}', '...', 'owner@...');
-- then doctors + services with the same clinic_id
```

The webhook routes each message by the `phone_number_id` Meta sends.
Demo clinic: `python -m app.seed`.

## Free-tier limits to watch

| Service | Free allowance | If exhausted |
|---|---|---|
| Groq free tier | Per-model RPM/TPD limits (shown in console.groq.com) | 429 — the bot replies "try again" (no charge) |
| WhatsApp Cloud API | 1,000 free service conversations / month per Business | Utility (reminder) conversations are billed after that — check Meta pricing |
| Gmail SMTP | ~500 emails / day | Email deferred (summary stays in the log) |
| Oracle Cloud Always Free | 2 micro VMs (1 OCPU / 1 GB) or ARM up to 4 OCPU / 24 GB, 200 GB storage, 10 TB egress / month | No bill — the VM stays free forever |

## Tests

```bash
python -m tests.test_double_booking   # 10 racers, same slot -> 1 winner
python -m tests.test_website          # pages + API + book/reschedule/cancel + website-vs-WhatsApp race
GROQ_API_KEY=... python demo_conversation.py   # full simulated booking
GROQ_API_KEY=... python demo_web_chat.py       # full simulated website chat booking
```

## Still stubbed (needs a human step)

- **Real Meta activation**: a WhatsApp Business number + App verification (the bot itself is ready).
  Affects WhatsApp only — the website works without it.
- **Reminder templates**: reminders must go out as Meta-approved template messages (the code sends text — swap in the template once approved).
- **Online payment**: none in the MVP — pay at the clinic.
- **Domain + HTTPS**: on a production server, put a domain + free
  certificate in front (Caddy or nginx + Let's Encrypt) — locally the
  site runs on `http://localhost:8000` as-is.
- **Owner dashboard**: protected by a simple token (`ADMIN_TOKEN` in
  `.env`), not a full login system — add per-clinic accounts later
  if selling to many clinics.
