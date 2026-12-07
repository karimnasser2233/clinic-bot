"""AI agent (Groq free tier) + a small intent router.

Deliberately NOT one agent with 16 tools. The router classifies the
message first; only a booking intent gets the booking tools. A
complaint / angry patient, or 2 failed attempts, hands off to a human:
the conversation is flagged needs_human and the owner is notified.
All replies are in Egyptian Arabic.
"""
import json
from datetime import datetime

from groq import Groq

from . import booking, config, http
from .db import SessionLocal
from .models import Appointment, Conversation, Doctor, Message, Patient, Service

SYSTEM_PROMPT = """أنت مساعد عيادة أسنان على واتساب. كلم المريض بالمصري وبأدب،
بجمل قصيرة وواضحة. مهمتك: حجز المواعيد وتعديلها وإلغاؤها، والرد على
الأسئلة عن الخدمات والأسعار والمواعيد.

قواعد البيع (مهمة):
- لو المريض اعترض على السعر، متدافعش ومتخفضش السعر من نفسك. اسأله
  الأول بيقارن بإيه، وبعدين بيع القيمة: خبرة الدكتور، الخامات،
  التعقيم، الضمان، وإن الكشف بيشمل إيه. وبعدين اعرض عليه الحجز.
- متخترعش أسعار ولا مواعيد — استخدم الأدوات بس.
- لو مش عارف تجاوب، أو المريض غضبان، أو فشلت مرتين في تنفيذ طلبه،
  قوله إنك هتحوله لحد من العيادة يرد عليه، وحط علامة تحويل لبشري.

قواعد الحجز:
- قبل أي حجز اسأل عن: الخدمة، اليوم، والوقت. ولو المريض مقالش اسم
  الدكتور، اقترح أقرب ميعاد متاح عند أي دكتور.
- بعد الحجز أكد: اسم الدكتور، الخدمة، اليوم والتاريخ، والساعة، والسعر.
- الإلغاء أو التعديل لازم يسجل السبب اللي المريض قاله.
"""

ROUTER_PROMPT = """صنف رسالة المريض دي لواحدة بس من:
booking (عايز يحجز / يعدل / يلغي ميعاد)، question (سؤال عن سعر/خدمة/عنوان/مواعيد)،
complaint (شكوى أو غضب أو مشكلة)، greeting (سلام أو كلام عام).
رد بكلمة واحدة بس من غير أي شرح.

الرسالة: {text}
"""

# --- Tools exposed to the model (5 only) ---
TOOLS = [
    {"type": "function", "function": {
        "name": "check_availability",
        "description": "List free start times for a doctor + service on a day (YYYY-MM-DD).",
        "parameters": {"type": "object", "properties": {
            "doctor_id": {"type": "integer"},
            "service_id": {"type": "integer"},
            "day": {"type": "string", "description": "YYYY-MM-DD"}},
            "required": ["doctor_id", "service_id", "day"]}}},
    {"type": "function", "function": {
        "name": "book_appointment",
        "description": "Book a slot. Use only a time returned by check_availability.",
        "parameters": {"type": "object", "properties": {
            "doctor_id": {"type": "integer"},
            "service_id": {"type": "integer"},
            "starts_at": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}},
            "required": ["doctor_id", "service_id", "starts_at"]}}},
    {"type": "function", "function": {
        "name": "reschedule_appointment",
        "description": "Move an existing appointment to a new start time.",
        "parameters": {"type": "object", "properties": {
            "appointment_id": {"type": "integer"},
            "new_start": {"type": "string", "description": "YYYY-MM-DDTHH:MM"},
            "reason": {"type": "string"}},
            "required": ["appointment_id", "new_start"]}}},
    {"type": "function", "function": {
        "name": "cancel_appointment",
        "description": "Cancel an appointment and record the reason.",
        "parameters": {"type": "object", "properties": {
            "appointment_id": {"type": "integer"},
            "reason": {"type": "string"}},
            "required": ["appointment_id"]}}},
    {"type": "function", "function": {
        "name": "get_patient_history",
        "description": "Past appointments of this patient (for memory/personalization).",
        "parameters": {"type": "object", "properties": {},
                       "required": []}}},
]


def _client() -> Groq:
    if not config.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY is not set")
    # Shared httpx client: explicit proxy + CA bundle (see app/http.py).
    return Groq(api_key=config.GROQ_API_KEY, http_client=http.client())


def route_intent(text: str) -> str:
    """booking | question | complaint | greeting. Keyword fast-path,
    LLM fallback. Never crashes the flow — defaults to question."""
    t = text.strip().lower()
    if any(w in t for w in ("مساء الخير", "صباح الخير", "السلام عليكم", "سلام",
                           "هاي", "اهلا", "أهلا", "مرحبا", "ازيك", "إزيك")):
        return "greeting"
    if any(w in t for w in ("مش عاجبني", "زعلان", "شكوى", "اشتكي", "وحش", "سيئ", "نصاب", "اتأخر")):
        return "complaint"
    if any(w in t for w in ("احجز", "حجز", "ميعاد", "موعد", "عايز اجي", "الغي", "ألغي", "اجل", "أجل")):
        return "booking"
    try:
        resp = _client().chat.completions.create(
            model=config.GROQ_MODEL,
            messages=[{"role": "user", "content": ROUTER_PROMPT.format(text=text)}],
            temperature=0, max_tokens=10,
        )
        intent = resp.choices[0].message.content.strip().lower()
        return intent if intent in ("booking", "question", "complaint", "greeting") else "question"
    except Exception:
        return "question"


def _run_tool(session, *, clinic_id: int, patient: Patient, name: str,
              args: dict, source: str = "whatsapp") -> str:
    """Execute one tool call and return a short Arabic result string.

    source is the channel the patient is on ("whatsapp" | "website") —
    it is stored on the appointment, so a booking made in web chat
    is source="website" exactly like a /api/book booking.

    NOTE: book/reschedule/cancel open their OWN serialized session
    (booking.book_atomic etc.). This session must not hold an open
    transaction when they run — on SQLite every transaction is
    BEGIN IMMEDIATE (see db.py), so a lingering read transaction
    would hold the write lock and deadlock the atomic call. Commit
    first; attribute access still works (expire_on_commit=False).
    """
    session.commit()
    try:
        if name == "check_availability":
            day = datetime.fromisoformat(args["day"])
            slots = booking.free_slots(session, clinic_id, args["doctor_id"],
                                       args["service_id"], day)
            times = [s.strftime("%H:%M") for s in slots] or ["لا يوجد"]
            return "المواعيد المتاحة: " + ", ".join(times)
        if name == "book_appointment":
            appt = booking.book_atomic(
                clinic_id=clinic_id, doctor_id=args["doctor_id"],
                service_id=args["service_id"], patient_id=patient.id,
                starts_at=datetime.fromisoformat(args["starts_at"]),
                source=source)
            doc = session.get(Doctor, appt.doctor_id)
            svc = session.get(Service, appt.service_id)
            return (f"تم الحجز: {svc.name} مع {doc.name} يوم "
                    f"{appt.starts_at:%Y-%m-%d %H:%M} — {svc.price_egp} جنيه "
                    f"(حجز رقم {appt.id})")
        if name == "reschedule_appointment":
            appt = booking.reschedule_atomic(
                appointment_id=args["appointment_id"],
                new_start=datetime.fromisoformat(args["new_start"]),
                reason=args.get("reason", ""))
            return f"تم تعديل الميعاد إلى {appt.starts_at:%Y-%m-%d %H:%M} (حجز رقم {appt.id})"
        if name == "cancel_appointment":
            appt = booking.cancel_atomic(
                appointment_id=args["appointment_id"],
                reason=args.get("reason", ""))
            return f"تم إلغاء الحجز رقم {appt.id}."
        if name == "get_patient_history":
            appts = booking.upcoming_for_patient(session, patient.id)
            if not appts:
                return "لا توجد حجوزات قادمة."
            lines = []
            for a in appts:
                svc = session.get(Service, a.service_id)
                doc = session.get(Doctor, a.doctor_id)
                lines.append(f"حجز {a.id}: {svc.name} مع {doc.name} يوم {a.starts_at:%Y-%m-%d %H:%M}")
            return "\n".join(lines)
    except booking.SlotTaken:
        return "للأسف الميعاد ده اتحجز — اختر ميعاد تاني من المتاح."
    except booking.OutsideHours:
        return "الوقت ده بره مواعيد العيادة."
    except booking.NotFound:
        return "مش لاقي البيانات دي — اتأكد من الاسم أو التاريخ."
    except Exception:  # noqa: BLE001 - tool failure must not kill the turn
        session.rollback()
        return "حصل خطأ — جرب تاني."
    return "حصل خطأ — جرب تاني."


def handle_message(*, clinic_id: int, wa_id: str, text: str,
                   patient_name: str = "", patient_phone: str = "",
                   channel: str = "whatsapp") -> str:
    """Full turn: route -> (human handoff | agent with tools) -> reply text.
    The reply is returned; the caller queues it on WhatsApp (or sends it
    straight back on the website).

    channel="website": the patient is chatting on the clinic website.
    The agent then knows it can book via its tools or point the patient
    to the booking form at /book — it never asks for a WhatsApp message.
    Conversations are stored with channel="website".
    """
    session = SessionLocal()
    try:
        patient = (session.query(Patient)
                   .filter_by(clinic_id=clinic_id, wa_id=wa_id).first())
        if not patient:
            patient = Patient(clinic_id=clinic_id, wa_id=wa_id,
                              name=patient_name, phone=patient_phone or wa_id)
            session.add(patient)
            session.commit()
        elif patient_name and not patient.name:
            patient.name = patient_name
            session.commit()
        if patient_phone and patient.phone != patient_phone:
            patient.phone = patient_phone
            session.commit()
        conv = (session.query(Conversation)
                .filter_by(clinic_id=clinic_id, wa_id=wa_id, status="open")
                .order_by(Conversation.id.desc()).first())
        if not conv:
            conv = Conversation(clinic_id=clinic_id, patient_id=patient.id,
                                wa_id=wa_id, channel=channel)
            session.add(conv)
            session.commit()
        session.add(Message(conversation_id=conv.id, role="user", text=text))
        session.commit()

        intent = route_intent(text)
        if intent == "complaint":
            conv.needs_human = True
            conv.status = "human"
            session.commit()
            return ("أنا آسف جدًا على اللي حصل. حوّلت رسالتك لحد من العيادة "
                    "وهيرد عليك بنفسه في أقرب وقت.")

        try:
            client = _client()
        except RuntimeError:
            # No LLM key: never 500 the webhook — hand off to a human.
            conv.needs_human = True
            conv.status = "human"
            session.commit()
            return ("أهلًا بيك في العيادة 🙂 حد من فريقنا هيرد عليك بنفسه "
                    "في أقرب وقت.")
        history = (session.query(Message)
                   .filter_by(conversation_id=conv.id)
                   .order_by(Message.id.desc()).limit(10).all())
        history = list(reversed(history))
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        if channel == "website":
            messages[0] = {"role": "system", "content": SYSTEM_PROMPT.replace(
                "أنت مساعد عيادة أسنان على واتساب.",
                "أنت مساعد عيادة أسنان على موقع العيادة على الإنترنت.")}
            messages.append({"role": "system", "content":
                             "المريض بيكلمك من موقع العيادة (مش واتساب). "
                             "لو عايز يحجز، احجز له بنفسك بالأدوات، أو وجهه "
                             "لنموذج الحجز في صفحة /book على الموقع. "
                             "متطلبش منه يبعت رسالة واتساب."})
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("Africa/Cairo"))
        messages.append({"role": "system", "content":
                         f"تاريخ النهاردة: {today:%Y-%m-%d} ({today:%A}). "
                         "لما المريض يقول 'بكرة' أو اسم يوم، حوّله للتاريخ الصح."})
        # Give the model the clinic's live catalogue so it never invents prices.
        doctors = session.query(Doctor).filter_by(clinic_id=clinic_id).all()
        services = session.query(Service).filter_by(clinic_id=clinic_id).all()
        catalogue = ("بيانات العيادة (استخدمها فقط، ومتخترعش غيرها):\n"
                     + "\n".join(f"دكتور {d.id}: {d.name} ({d.specialty})" for d in doctors)
                     + "\n" + "\n".join(
                         f"خدمة {s.id}: {s.name} — {s.duration_min} دقيقة — {s.price_egp} جنيه"
                         for s in services))
        messages.append({"role": "system", "content": catalogue})
        messages += [{"role": m.role, "content": m.text} for m in history]
        # Patient memory: the bot remembers this patient.
        memory_bits = [b for b in (patient.notes, patient.personality, patient.memory) if b]
        if memory_bits:
            messages.append({"role": "system",
                             "content": "معلومات عن هذا المريض (استخدمها لتخصيص الرد):\n" + "\n".join(memory_bits)})

        # End the read transaction: the LLM call below takes seconds,
        # and the tool calls after it open their own serialized
        # sessions — holding this session's write lock across them
        # would deadlock (see _run_tool note).
        session.commit()

        failures = 0
        for _ in range(4):  # max 4 tool rounds per turn
            # NOTE: when the intent is not booking, omit tools AND
            # tool_choice entirely. Passing tool_choice="none" makes
            # Groq reject the turn if gpt-oss emits its internal
            # channel markup that looks like a tool call.
            call_kwargs = {"model": config.GROQ_MODEL, "messages": messages,
                           "temperature": 0.3, "max_tokens": 600}
            if intent == "booking":
                call_kwargs["tools"] = TOOLS
                call_kwargs["tool_choice"] = "auto"
            try:
                resp = client.chat.completions.create(**call_kwargs)
            except Exception as exc:  # noqa: BLE001 - model glitch: retry once, no tools
                if "tool" in str(exc).lower() or "400" in str(exc):
                    messages.append({"role": "user",
                                     "content": "رد بنص عادي من غير أي أدوات."})
                    retry_kwargs = {"model": config.GROQ_MODEL, "messages": messages,
                                    "temperature": 0.3, "max_tokens": 600}
                    try:
                        resp = client.chat.completions.create(**retry_kwargs)
                    except Exception:
                        reply = ("حصلت مشكلة مؤقتة — ممكن تعيد رسالتك؟ "
                                 "ولو مستعجل، حد من العيادة هيرد عليك.")
                        break
                else:
                    raise
            msg = resp.choices[0].message
            if not msg.tool_calls:
                reply = msg.content or ""
                break
            messages.append({"role": "assistant", "content": msg.content or "",
                             "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = _run_tool(session, clinic_id=clinic_id, patient=patient,
                                   name=tc.function.name, args=args,
                                   source=channel)
                if result.startswith("حصل خطأ"):
                    failures += 1
                messages.append({"role": "tool", "tool_call_id": tc.id,
                                 "content": result})
            else:
                continue
            break
        else:
            reply = "ممكن توضح طلبك أكتر؟"

        if failures >= 2:
            conv.needs_human = True
            conv.status = "human"
            session.commit()
            return ("حاولت أساعدك بس مقدرتش أكمل — حوّلتك لحد من العيادة "
                    "وهيرد عليك بنفسه.")
        session.add(Message(conversation_id=conv.id, role="assistant", text=reply))
        session.commit()
        return reply
    finally:
        session.close()
