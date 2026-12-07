"""Owner email summary (Gmail SMTP, free).

After a conversation ends, the owner gets a short email: who the
patient is, what happened, and the booking state. If SMTP is not
configured, the summary is printed to the log instead of crashing.
"""
import smtplib
from email.message import EmailMessage

from groq import Groq

from . import config, http
from .db import SessionLocal
from .models import Appointment, Clinic, Conversation, Message, Patient


def summarize_conversation(conv_id: int) -> str:
    session = SessionLocal()
    try:
        conv = session.get(Conversation, conv_id)
        patient = session.get(Patient, conv.patient_id) if conv.patient_id else None
        clinic = session.get(Clinic, conv.clinic_id)
        msgs = (session.query(Message).filter_by(conversation_id=conv.id)
                .order_by(Message.id).all())
        transcript = "\n".join(f"{m.role}: {m.text}" for m in msgs)
        appts = (session.query(Appointment)
                 .filter_by(patient_id=patient.id, clinic_id=clinic.id)
                 .order_by(Appointment.id.desc()).limit(3).all()) if patient else []
        appt_lines = "; ".join(
            f"#{a.id} {a.starts_at:%Y-%m-%d %H:%M} ({a.status})" for a in appts) or "لا يوجد"
        if not config.GROQ_API_KEY:
            return (f"المريض: {patient.name if patient else conv.wa_id}\n"
                    f"الحجوزات: {appt_lines}\nالملخص: (لا يوجد مفتاح Groq)\n{transcript}")
        client = Groq(api_key=config.GROQ_API_KEY, http_client=http.client())
        resp = client.chat.completions.create(
            model=config.GROQ_MODEL,
            messages=[{"role": "user", "content":
                       "لخص المحادثة دي بين مريض وعيادة أسنان في 3 سطور بالمصري: "
                       "المريض عايز إيه، وإيه اللي حصل، وهل في حجز ولا لأ.\n\n" + transcript}],
            temperature=0.2, max_tokens=300,
        )
        return (f"المريض: {patient.name if patient else conv.wa_id}\n"
                f"الحجوزات: {appt_lines}\n"
                f"الملخص:\n{resp.choices[0].message.content}")
    finally:
        session.close()


def send_owner_summary(conv_id: int) -> bool:
    """Returns True if an email was sent, False if only logged.
    Sessions are short-lived (see main.py note): the clinic lookup
    session is closed before summarize_conversation() opens its own."""
    session = SessionLocal()
    try:
        conv = session.get(Conversation, conv_id)
        clinic = session.get(Clinic, conv.clinic_id)
        to = clinic.owner_email
        clinic_name = clinic.name
    finally:
        session.close()
    summary = summarize_conversation(conv_id)
    if not to or not config.SMTP_USER or not config.SMTP_PASSWORD:
        print(f"[owner-summary for {clinic_name} — no SMTP configured]\n{summary}")
        return False
    msg = EmailMessage()
    msg["Subject"] = f"ملخص محادثة — {clinic_name}"
    msg["From"] = config.SMTP_USER
    msg["To"] = to
    msg.set_content(summary)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT) as smtp:
        smtp.starttls()
        smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(msg)
    return True
